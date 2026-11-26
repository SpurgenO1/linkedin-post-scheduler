"""Local web app: write, schedule and manage posts in the browser.

Only listens on 127.0.0.1. While it runs, a background thread publishes posts as
they come due, so no separate `worker` is needed.

Because any website you visit can send requests to localhost, every request
that changes something must carry a per-launch CSRF token, and requests whose
Host isn't localhost/127.0.0.1 are refused (DNS-rebinding guard).
"""

from __future__ import annotations

import logging
import secrets
import threading
import uuid
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from flask import Flask, abort, g, jsonify, render_template, request, send_file
from werkzeug.datastructures import FileStorage

from . import auth
from .api import APIError, LinkedInClient, LinkedInError
from .config import MAX_ATTEMPTS, MAX_POST_CHARS, Config, ConfigError
from .little_text import linkedin_length, validate_post_text
from .storage import Post, Store
from .timeutil import parse_when, utc_now
from .worker import run_due

log = logging.getLogger("linkedin_scheduler.web")

DEFAULT_PORT = 8765
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
)
_ALLOWED_HOSTS = ("127.0.0.1", "localhost")
AUTH_BACKOFF_SECONDS = 300


class WebError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def post_json(p: Post) -> dict[str, Any]:
    return {
        "id": p.id,
        "text": p.text,
        "chars": linkedin_length(p.text),
        "status": p.status,
        "visibility": p.visibility,
        "publish_at": _iso(p.publish_at),
        "created_at": _iso(p.created_at),
        "published_at": _iso(p.published_at),
        "next_attempt_at": _iso(p.next_attempt_at),
        "attempts": p.attempts,
        "last_error": p.last_error,
        "post_urn": p.post_urn,
        "post_url": f"https://www.linkedin.com/feed/update/{p.post_urn}/" if p.post_urn else None,
        "alt_text": p.alt_text,
        "image_url": f"/api/posts/{p.id}/image?v={int(p.updated_at.timestamp())}" if p.image_path else None,
        "image_missing": bool(p.image_path) and not Path(p.image_path).is_file(),
    }


# --- uploads ----------------------------------------------------------------

def save_upload(file: FileStorage | None, uploads_dir: Path) -> str | None:
    """Validate by content (not filename) and store under uploads/ with a random name."""
    if file is None or not file.filename:
        return None
    data = file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise WebError("Image is larger than 10 MB.")
    if not data:
        raise WebError("The image file is empty.")
    ext = next((e for sig, e in _IMAGE_SIGNATURES if data.startswith(sig)), None)
    if ext is None:
        raise WebError(
            "Image must be a PNG, JPG or GIF. Certificate as a PDF? Screenshot it "
            "(Win + Shift + S) and paste it in."
        )
    uploads_dir.mkdir(parents=True, exist_ok=True)
    path = uploads_dir / f"{uuid.uuid4().hex}{ext}"
    path.write_bytes(data)
    return str(path)


def discard_upload(path_str: str | None, uploads_dir: Path) -> None:
    """Delete a file only if this app created it (lives directly in uploads/)."""
    if not path_str:
        return
    path = Path(path_str)
    try:
        if path.resolve().parent == uploads_dir.resolve():
            path.unlink(missing_ok=True)
    except OSError:
        log.warning("Couldn't delete %s", path)


# --- background work --------------------------------------------------------

class BackgroundPublisher:
    """Runs run_due() every `interval` seconds on its own thread and SQLite connection."""

    def __init__(self, cfg: Config, interval: float = 30.0):
        self.cfg = cfg
        self.interval = interval
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.last_run: datetime | None = None
        self.last_error: str | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="publisher", daemon=True)
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def run_once(self, store: Store) -> None:
        try:
            run_due(self.cfg, store)
            error = None
        except (auth.AuthError, ConfigError) as exc:
            error = str(exc)
        except Exception as exc:  # keep the thread alive no matter what
            log.exception("Publisher pass failed")
            error = f"Unexpected error: {exc!r}"
        with self._lock:
            self.last_run = utc_now()
            self.last_error = error

    def _loop(self) -> None:
        store = Store(self.cfg.db_path)
        try:
            while not self._stop.is_set():
                self.run_once(store)
                # Don't hammer LinkedIn while blocked on login/config; a login wakes us early.
                wait = AUTH_BACKOFF_SECONDS if self.last_error else self.interval
                self._wake.wait(wait)
                self._wake.clear()
        finally:
            store.close()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": bool(self._thread and self._thread.is_alive()),
                "last_run": _iso(self.last_run),
                "last_error": self.last_error,
                "interval": self.interval,
            }


class LoginManager:
    """Runs the OAuth login (localhost:8000 catcher) on a thread so the page stays responsive."""

    def __init__(self, cfg: Config, on_success: Callable[[], None] | None = None):
        self.cfg = cfg
        self.on_success = on_success
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.url: str | None = None
        self.error: str | None = None

    @property
    def in_progress(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> str:
        with self._lock:
            if self.in_progress and self.url:
                return self.url
            self.url, self.error = None, None
            url_ready = threading.Event()

            def on_url(url: str) -> None:
                self.url = url
                url_ready.set()

            def run() -> None:
                store = Store(self.cfg.db_path)
                try:
                    auth.login(self.cfg, store, on_url=on_url, open_browser=True)
                    if self.on_success:
                        self.on_success()
                except Exception as exc:
                    self.error = str(exc)
                finally:
                    url_ready.set()
                    store.close()

            self._thread = threading.Thread(target=run, name="login", daemon=True)
            self._thread.start()
        url_ready.wait(10)
        if self.error:
            raise WebError(self.error)
        if not self.url:
            raise WebError("Login didn't start in time. Try again.", 500)
        return self.url

    def snapshot(self) -> dict[str, Any]:
        return {"in_progress": self.in_progress, "url": self.url if self.in_progress else None,
                "error": self.error}


# --- app --------------------------------------------------------------------

def create_app(cfg: Config, publisher: BackgroundPublisher | None = None) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES + 256 * 1024
    app.config["CSRF_TOKEN"] = csrf_token = secrets.token_urlsafe(32)
    uploads_dir = cfg.db_path.parent / "uploads"
    login_mgr = LoginManager(cfg, on_success=publisher.wake if publisher else None)

    def wake_publisher() -> None:
        if publisher:
            publisher.wake()

    def store() -> Store:
        if "store" not in g:
            g.store = Store(cfg.db_path)
        return g.store

    @app.teardown_appcontext
    def _close_store(_exc: BaseException | None) -> None:
        s = g.pop("store", None)
        if s is not None:
            s.close()

    @app.before_request
    def _guard():
        host = (request.host or "").rsplit(":", 1)[0]
        if host not in _ALLOWED_HOSTS:
            abort(403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            sent = request.headers.get("X-CSRF-Token", "")
            if not secrets.compare_digest(sent.encode(), csrf_token.encode()):
                return jsonify(error="Security check failed. Reload the page and try again."), 403
        return None

    @app.errorhandler(WebError)
    def _web_error(exc: WebError):
        return jsonify(error=str(exc)), exc.status

    @app.errorhandler(auth.AuthError)
    def _auth_error(exc: auth.AuthError):
        return jsonify(error=str(exc), needs_login=True), 401

    @app.errorhandler(ConfigError)
    def _config_error(exc: ConfigError):
        return jsonify(error=str(exc)), 500

    @app.errorhandler(LinkedInError)
    def _linkedin_error(exc: LinkedInError):
        return jsonify(error=f"LinkedIn: {exc}"), 502

    @app.errorhandler(413)
    def _too_large(_exc):
        return jsonify(error="Upload is larger than 10 MB."), 413

    def get_post_or_404(post_id: int) -> Post:
        post = store().get_post(post_id)
        if post is None:
            raise WebError(f"Post #{post_id} not found.", 404)
        return post

    def parse_form() -> tuple[str, datetime, str, str | None]:
        text = request.form.get("text", "").replace("\r\n", "\n").strip()
        when = request.form.get("when", "").strip()
        visibility = request.form.get("visibility", "PUBLIC")
        alt = request.form.get("alt_text", "").strip() or None
        try:
            validate_post_text(text)
            if not when:
                raise ValueError("Pick when the post should go out.")
            publish_at = utc_now() if when == "now" else parse_when(when)
        except ValueError as exc:
            raise WebError(str(exc)) from None
        if visibility not in ("PUBLIC", "CONNECTIONS"):
            raise WebError("Audience must be Public or Connections only.")
        return text, publish_at, visibility, alt

    # --- pages & status ---

    @app.get("/")
    def index():
        return render_template("index.html", csrf_token=csrf_token, max_chars=MAX_POST_CHARS)

    @app.get("/api/status")
    def status():
        rec = store().load_token()
        now = utc_now()
        account = None
        if rec:
            account = {
                "name": rec.name,
                "author_urn": rec.author_urn,
                "expires_at": _iso(rec.expires_at),
                "expired": rec.expires_at - auth.EXPIRY_MARGIN <= now,
                "days_left": max(0, (rec.expires_at - now).days),
                "refreshable": bool(rec.refresh_token),
            }
        return jsonify(
            account=account,
            publisher=publisher.snapshot() if publisher else None,
            login=login_mgr.snapshot(),
            api_version=cfg.api_version,
            max_chars=MAX_POST_CHARS,
            max_attempts=MAX_ATTEMPTS,
        )

    @app.post("/api/login")
    def login():
        return jsonify(url=login_mgr.start())

    # --- posts ---

    @app.get("/api/posts")
    def list_posts():
        return jsonify(posts=[post_json(p) for p in store().list_posts()])

    @app.post("/api/posts")
    def create_post():
        text, publish_at, visibility, alt = parse_form()
        image_path = save_upload(request.files.get("image"), uploads_dir)
        post_id = store().add_post(text, publish_at, visibility, image_path, alt if image_path else None)
        wake_publisher()
        return jsonify(post=post_json(store().get_post(post_id))), 201

    @app.put("/api/posts/<int:post_id>")
    def update_post(post_id: int):
        post = get_post_or_404(post_id)
        if post.status != "queued":
            raise WebError(f"This post is {post.status}; only scheduled posts can be edited.", 409)
        text, publish_at, visibility, alt = parse_form()
        new_image = save_upload(request.files.get("image"), uploads_dir)
        if new_image:
            image_path, image_changed = new_image, True
        elif request.form.get("remove_image") == "1":
            image_path, image_changed = None, post.image_path is not None
        else:
            image_path, image_changed = post.image_path, False
        updated = store().update_post(
            post_id, text, publish_at, visibility, image_path, alt if image_path else None, image_changed
        )
        if not updated:
            discard_upload(new_image, uploads_dir)
            raise WebError("This post just started publishing, so it can't be edited now.", 409)
        if image_changed:
            discard_upload(post.image_path, uploads_dir)
        wake_publisher()
        return jsonify(post=post_json(store().get_post(post_id)))

    @app.post("/api/posts/<int:post_id>/cancel")
    def cancel_post(post_id: int):
        get_post_or_404(post_id)
        if not store().cancel(post_id):
            raise WebError("Only scheduled posts can be cancelled.", 409)
        return jsonify(post=post_json(store().get_post(post_id)))

    @app.post("/api/posts/<int:post_id>/retry")
    def retry_post(post_id: int):
        get_post_or_404(post_id)
        if not store().requeue_failed(post_id, utc_now()):
            raise WebError("Only failed posts can be retried.", 409)
        wake_publisher()
        return jsonify(post=post_json(store().get_post(post_id)))

    @app.delete("/api/posts/<int:post_id>")
    def remove_post(post_id: int):
        post = get_post_or_404(post_id)
        if not store().remove_post(post_id):
            raise WebError("Cancel the post before removing it.", 409)
        discard_upload(post.image_path, uploads_dir)
        return jsonify(ok=True)

    @app.post("/api/posts/<int:post_id>/delete-on-linkedin")
    def delete_on_linkedin(post_id: int):
        post = get_post_or_404(post_id)
        if post.status != "published" or not post.post_urn:
            raise WebError("Only published posts can be deleted from LinkedIn.", 409)
        rec = auth.get_valid_token(cfg, store())
        try:
            LinkedInClient(rec.access_token, cfg.api_version).delete_post(post.post_urn)
        except APIError as exc:
            if exc.status != 404:  # 404: already deleted on LinkedIn, just tidy up
                raise
        store().remove_post(post_id)
        discard_upload(post.image_path, uploads_dir)
        return jsonify(ok=True)

    @app.get("/api/posts/<int:post_id>/image")
    def post_image(post_id: int):
        post = get_post_or_404(post_id)
        if not post.image_path or not Path(post.image_path).is_file():
            abort(404)
        return send_file(post.image_path, max_age=0)

    return app


def serve(
    cfg: Config,
    port: int = DEFAULT_PORT,
    open_browser: bool = True,
    start_publisher: bool = True,
    interval: float = 30.0,
) -> None:
    publisher = BackgroundPublisher(cfg, interval) if start_publisher else None
    app = create_app(cfg, publisher)
    if publisher:
        publisher.start()
    logging.getLogger("werkzeug").setLevel(logging.WARNING)  # no per-request log spam
    url = f"http://127.0.0.1:{port}/"
    print(f"\n  Post Scheduler is running at {url}")
    print("  Keep this window open; posts are published while it runs. Ctrl+C to stop.\n")
    if open_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    try:
        app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False, threaded=True)
    finally:
        if publisher:
            publisher.stop()
