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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
import json

from flask import Flask, Response, abort, g, jsonify, render_template, request, send_file, send_from_directory
from werkzeug.datastructures import FileStorage

from . import auth, portfolio
from .api import APIError, LinkedInClient, LinkedInError
from dataclasses import replace as dc_replace

from .config import MAX_ATTEMPTS, MAX_IMAGES, MAX_POST_CHARS, Config, ConfigError
from .little_text import linkedin_length, validate_post_text
from .storage import Post, PostImage, Snippet, Store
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
PREVIEW_TTL = timedelta(hours=1)
PREVIEW_IMAGE_PATH = "__ps__/preview-image"

# Injected into the portfolio's index.html only when it is served as a preview:
# marks not-yet-live cards and scrolls to the updates section. Never written to disk.
_SITE_PREVIEW_HELPER = """
<!-- added by linkedin-scheduler's preview; not part of your site -->
<style>
.ps-preview-card{outline:3px dashed #e8590c!important;outline-offset:8px}
.ps-preview-tag{position:absolute;top:-13px;right:14px;z-index:5;padding:5px 10px;border-radius:999px;
background:#e8590c;color:#fff;font:600 12px/1 system-ui,-apple-system,"Segoe UI",sans-serif;letter-spacing:.02em}
</style>
<script>
(function () {
  var data = window.LINKEDIN_UPDATES || {};
  var items = (data.updates || []).filter(function (u) { return u && u.text && u.url; });
  function mark() {
    var cards = document.querySelectorAll('#updates-list > article');
    for (var i = 0; i < cards.length; i++) {
      var u = items[i];
      if (!u || !u.preview || cards[i].classList.contains('ps-preview-card')) continue;
      cards[i].classList.add('ps-preview-card');
      var tag = document.createElement('span');
      tag.className = 'ps-preview-tag';
      tag.textContent = u.preview === 'scheduled' ? 'scheduled \\u00b7 not live yet' : 'preview \\u00b7 not posted';
      cards[i].appendChild(tag);
    }
  }
  mark();
  var list = document.getElementById('updates-list');
  if (list && window.MutationObserver) new MutationObserver(mark).observe(list, { childList: true });
  var section = document.getElementById('updates');
  var visible = !!(section && !section.hidden);
  window.addEventListener('load', function () {
    if (visible && location.hash === '#updates') setTimeout(function () { section.scrollIntoView(); }, 60);
    try { parent.postMessage({ type: 'ps-site', updatesVisible: visible, count: items.length }, '*'); } catch (e) {}
  });
})();
</script>
"""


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
        "image_url": f"/api/posts/{p.id}/images/0?v={int(p.updated_at.timestamp())}" if p.images else None,
        "image_missing": bool(p.images) and not Path(p.images[0].path).is_file(),
        "images": _images_json_for(f"/api/posts/{p.id}/images", p.images, p.updated_at),
        "portfolio": p.portfolio,
        "portfolio_error": p.portfolio_error,
    }


def _images_json_for(base_url: str, images: tuple[PostImage, ...], updated_at: datetime) -> list[dict[str, Any]]:
    version = int(updated_at.timestamp())
    return [
        {"url": f"{base_url}/{i}?v={version}", "alt": img.alt, "missing": not Path(img.path).is_file()}
        for i, img in enumerate(images)
    ]


def snippet_json(s: Snippet) -> dict[str, Any]:
    return {
        "id": s.id,
        "kind": s.kind,
        "title": s.title,
        "text": s.text,
        "chars": linkedin_length(s.text),
        "visibility": s.visibility,
        "alt_text": s.alt_text,
        "created_at": _iso(s.created_at),
        "updated_at": _iso(s.updated_at),
        "image_url": f"/api/drafts/{s.id}/images/0?v={int(s.updated_at.timestamp())}" if s.images else None,
        "image_missing": bool(s.images) and not Path(s.images[0].path).is_file(),
        "images": _images_json_for(f"/api/drafts/{s.id}/images", s.images, s.updated_at),
        "portfolio": s.portfolio,
    }


# --- uploads ----------------------------------------------------------------

_IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif"}


def read_image_upload(file: FileStorage | None) -> tuple[bytes, str] | None:
    """Return (bytes, extension) for a valid PNG/JPG/GIF upload, checked by content."""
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
    return data, ext


def save_upload(file: FileStorage | None, uploads_dir: Path) -> str | None:
    """Validate by content (not filename) and store under uploads/ with a random name."""
    upload = read_image_upload(file)
    if upload is None:
        return None
    data, ext = upload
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
        self.portfolio_error: str | None = None
        self.portfolio_unpushed: int | None = None
        self.portfolio_last_sync: datetime | None = None
        self._portfolio_next = utc_now()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="publisher", daemon=True)
        self._thread.start()

    def wake(self) -> None:
        self._portfolio_next = utc_now()  # a user action retries the portfolio right away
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
        self.sync_portfolio(store)

    def sync_portfolio(self, store: Store) -> None:
        """Portfolio problems are reported, never allowed to stop publishing."""
        if self.cfg.portfolio_dir is None or utc_now() < self._portfolio_next:
            return
        try:
            result = portfolio.sync(self.cfg, store)
            p_error, unpushed = None, (result.unpushed if result else None)
            if result and (result.added or result.removed or result.pushed):
                log.info("Portfolio: +%d / -%d update(s)%s", len(result.added), len(result.removed),
                         ", pushed" if result.pushed else "")
        except portfolio.PortfolioError as exc:
            p_error, unpushed = str(exc), self.portfolio_unpushed
            self._portfolio_next = utc_now() + timedelta(seconds=AUTH_BACKOFF_SECONDS)
        except Exception as exc:
            log.exception("Portfolio sync failed")
            p_error, unpushed = f"Unexpected error: {exc!r}", self.portfolio_unpushed
            self._portfolio_next = utc_now() + timedelta(seconds=AUTH_BACKOFF_SECONDS)
        with self._lock:
            self.portfolio_error = p_error
            self.portfolio_unpushed = unpushed
            self.portfolio_last_sync = utc_now()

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

    def portfolio_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "last_error": self.portfolio_error,
                "unpushed": self.portfolio_unpushed,
                "last_sync": _iso(self.portfolio_last_sync),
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
    app.config["MAX_CONTENT_LENGTH"] = MAX_IMAGES * MAX_UPLOAD_BYTES + 1024 * 1024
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
        return jsonify(error="Upload is too large (10 MB per image)."), 413

    def get_post_or_404(post_id: int) -> Post:
        post = store().get_post(post_id)
        if post is None:
            raise WebError(f"Post #{post_id} not found.", 404)
        return post

    def read_slots() -> list[dict[str, Any]] | None:
        raw = request.form.get("image_slots")
        if raw is None:
            return None
        try:
            slots = json.loads(raw)
        except ValueError:
            slots = None
        if not isinstance(slots, list) or not all(isinstance(s, dict) for s in slots):
            raise WebError("The image list was malformed. Reload the page and try again.")
        if len(slots) > MAX_IMAGES:
            raise WebError(f"At most {MAX_IMAGES} images per post.")
        return slots

    def slot_alt(slot: dict[str, Any]) -> str | None:
        return str(slot.get("alt") or "").strip()[:1000] or None

    def slot_index(slot: dict[str, Any], key: str, size: int) -> int:
        try:
            index = int(slot[key])
        except (TypeError, ValueError):
            index = -1
        if not 0 <= index < size:
            raise WebError("One of the images is no longer available. Reload the page and try again.")
        return index

    def collect_images(base: tuple[PostImage, ...]) -> tuple[list[PostImage], list[str]]:
        """Final ordered images from the form, plus paths of files saved by this request.

        New form: `image_slots` JSON, each {"keep": i, "alt": ...} (image i of `base`)
        or {"new": i, "alt": ...} (file i of `image_files`). Old form: one `image`
        file plus `alt_text` / `remove_image`.
        """
        saved: list[str] = []
        try:
            slots = read_slots()
            if slots is None:
                alt = request.form.get("alt_text", "").strip() or None
                new = save_upload(request.files.get("image"), uploads_dir)
                if new:
                    saved.append(new)
                    return [PostImage(new, alt)], saved
                if request.form.get("remove_image") == "1" or not base:
                    return [], saved
                return [dc_replace(base[0], alt=alt), *base[1:]], saved
            files = request.files.getlist("image_files")
            images: list[PostImage] = []
            for slot in slots:
                if "keep" in slot:
                    images.append(dc_replace(base[slot_index(slot, "keep", len(base))], alt=slot_alt(slot)))
                elif "new" in slot:
                    path = save_upload(files[slot_index(slot, "new", len(files))], uploads_dir)
                    if path is None:
                        raise WebError("An image file was empty.")
                    saved.append(path)
                    images.append(PostImage(path, slot_alt(slot)))
                else:
                    raise WebError("The image list was malformed. Reload the page and try again.")
            return images, saved
        except Exception:
            for path in saved:
                discard_upload(path, uploads_dir)
            raise

    def discard_unused(old: tuple[PostImage, ...] | list[PostImage], new: tuple[PostImage, ...] | list[PostImage]) -> None:
        keep = {img.path for img in new}
        for img in old:
            if img.path not in keep:
                discard_upload(img.path, uploads_dir)

    def send_image(images: tuple[PostImage, ...], index: int):
        if not 0 <= index < len(images) or not Path(images[index].path).is_file():
            abort(404)
        return send_file(images[index].path, max_age=0)

    def portfolio_flag(visibility: str) -> bool:
        if request.form.get("portfolio") != "1":
            return False
        if cfg.portfolio_dir is None:
            raise WebError("Portfolio isn't set up. Add PORTFOLIO_DIR to .env and restart the app.")
        if visibility != "PUBLIC":
            raise WebError("Only posts visible to Anyone can go on your portfolio.")
        return True

    def sync_portfolio_soon() -> str | None:
        """Hand portfolio work to the publisher, or do it now if there isn't one."""
        if cfg.portfolio_dir is None:
            return None
        if publisher:
            publisher.wake()
            return None
        try:
            portfolio.sync(cfg, store())
        except portfolio.PortfolioError as exc:
            return str(exc)
        return None

    def parse_form() -> tuple[str, datetime, str, str | None, bool]:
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
        return text, publish_at, visibility, alt, portfolio_flag(visibility)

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
        portfolio_info = {"enabled": cfg.portfolio_dir is not None}
        if cfg.portfolio_dir is not None:
            portfolio_info.update(
                folder=cfg.portfolio_dir.name,
                auto_push=cfg.portfolio_auto_push,
                **(publisher.portfolio_snapshot() if publisher else {"last_error": None, "unpushed": None, "last_sync": None}),
            )
        return jsonify(
            account=account,
            publisher=publisher.snapshot() if publisher else None,
            login=login_mgr.snapshot(),
            portfolio=portfolio_info,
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
        text, publish_at, visibility, _alt, show_on_portfolio = parse_form()
        draft_id = request.form.get("draft_id", "").strip()
        draft = store().get_snippet(int(draft_id), "draft") if draft_id.isdigit() else None
        # Scheduling a draft can keep the draft's images ("keep" slots refer to them).
        images, saved = collect_images(draft.images if draft else ())
        try:
            post_id = store().add_post(text, publish_at, visibility, images=images, portfolio=show_on_portfolio)
        except Exception:
            for path in saved:
                discard_upload(path, uploads_dir)
            raise
        if draft:
            store().delete_snippet(draft.id)
            discard_unused(draft.images, images)
        wake_publisher()
        return jsonify(post=post_json(store().get_post(post_id))), 201

    @app.put("/api/posts/<int:post_id>")
    def update_post(post_id: int):
        post = get_post_or_404(post_id)
        if post.status != "queued":
            raise WebError(f"This post is {post.status}; only scheduled posts can be edited.", 409)
        text, publish_at, visibility, _alt, show_on_portfolio = parse_form()
        images, saved = collect_images(post.images)
        updated = store().update_post(post_id, text, publish_at, visibility, images, portfolio=show_on_portfolio)
        if not updated:
            for path in saved:
                discard_upload(path, uploads_dir)
            raise WebError("This post just started publishing, so it can't be edited now.", 409)
        discard_unused(post.images, images)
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
        discard_unused(post.images, ())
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
        warning = None
        if post.portfolio in ("added", "remove") and cfg.portfolio_dir is not None:
            try:  # the link would be dead, so take it off the portfolio too
                if portfolio.remove_now(cfg, post.post_urn):
                    warning = sync_portfolio_soon()
            except portfolio.PortfolioError as exc:
                warning = f"Deleted from LinkedIn, but your portfolio wasn't updated: {exc}"
        store().remove_post(post_id)
        discard_unused(post.images, ())
        return jsonify(ok=True, warning=warning)

    @app.post("/api/posts/<int:post_id>/portfolio")
    def set_post_portfolio(post_id: int):
        post = get_post_or_404(post_id)
        if cfg.portfolio_dir is None:
            raise WebError("Portfolio isn't set up. Add PORTFOLIO_DIR to .env and restart the app.", 409)
        show = bool((request.get_json(silent=True) or {}).get("show"))
        if show and post.visibility != "PUBLIC":
            raise WebError("Only posts visible to Anyone can go on your portfolio.", 409)
        if post.status not in ("queued", "publishing", "published"):
            raise WebError(f"This post is {post.status}, so it can't go on your portfolio.", 409)
        if show:
            state = "added" if post.portfolio == "added" else "want"
        elif post.portfolio in ("added", "remove"):
            state = "remove"
        else:
            state = None
        store().set_portfolio(post_id, state)
        warning = sync_portfolio_soon() if post.status == "published" else None
        return jsonify(post=post_json(store().get_post(post_id)), warning=warning)

    @app.get("/api/posts/<int:post_id>/image")
    @app.get("/api/posts/<int:post_id>/images/<int:index>")
    def post_image(post_id: int, index: int = 0):
        return send_image(get_post_or_404(post_id).images, index)

    # --- drafts ---

    def get_snippet_or_404(snippet_id: int, kind: str) -> Snippet:
        snippet = store().get_snippet(snippet_id, kind)
        if snippet is None:
            raise WebError(f"{kind.title()} #{snippet_id} not found.", 404)
        return snippet

    def parse_draft_form() -> tuple[str, str, str | None, bool]:
        text = request.form.get("text", "").replace("\r\n", "\n").strip()
        visibility = request.form.get("visibility", "PUBLIC")
        if visibility not in ("PUBLIC", "CONNECTIONS"):
            raise WebError("Audience must be Public or Connections only.")
        if linkedin_length(text) > MAX_POST_CHARS:
            raise WebError(f"Draft is over LinkedIn's {MAX_POST_CHARS}-character limit.")
        return (text, visibility, request.form.get("alt_text", "").strip() or None,
                portfolio_flag(visibility))

    @app.get("/api/drafts")
    def list_drafts():
        return jsonify(drafts=[snippet_json(s) for s in store().list_snippets("draft")])

    @app.post("/api/drafts")
    def create_draft():
        text, visibility, _alt, show_on_portfolio = parse_draft_form()
        images, saved = collect_images(())
        if not text and not images:
            raise WebError("Nothing to save yet. Write something or add an image.")
        draft_id = store().add_snippet("draft", text, visibility=visibility, images=images,
                                       portfolio=show_on_portfolio)
        return jsonify(draft=snippet_json(store().get_snippet(draft_id))), 201

    @app.put("/api/drafts/<int:draft_id>")
    def update_draft(draft_id: int):
        draft = get_snippet_or_404(draft_id, "draft")
        text, visibility, _alt, show_on_portfolio = parse_draft_form()
        images, saved = collect_images(draft.images)
        if not text and not images:
            for path in saved:
                discard_upload(path, uploads_dir)
            raise WebError("Nothing to save. Write something or add an image.")
        store().update_snippet(draft_id, text, visibility, images, portfolio=show_on_portfolio)
        discard_unused(draft.images, images)
        return jsonify(draft=snippet_json(store().get_snippet(draft_id)))

    @app.delete("/api/drafts/<int:draft_id>")
    def delete_draft(draft_id: int):
        draft = get_snippet_or_404(draft_id, "draft")
        store().delete_snippet(draft_id)
        discard_unused(draft.images, ())
        return jsonify(ok=True)

    @app.get("/api/drafts/<int:draft_id>/image")
    @app.get("/api/drafts/<int:draft_id>/images/<int:index>")
    def draft_image(draft_id: int, index: int = 0):
        return send_image(get_snippet_or_404(draft_id, "draft").images, index)

    # --- templates (text only) ---

    @app.get("/api/templates")
    def list_templates():
        return jsonify(templates=[snippet_json(s) for s in store().list_snippets("template")])

    @app.post("/api/templates")
    def create_template():
        data = request.get_json(silent=True) or {}
        title = str(data.get("title", "")).strip()
        text = str(data.get("text", "")).replace("\r\n", "\n").strip()
        if not title or len(title) > 80:
            raise WebError("Give the template a name (up to 80 characters).")
        if not text:
            raise WebError("The template is empty.")
        if linkedin_length(text) > MAX_POST_CHARS:
            raise WebError(f"Template is over LinkedIn's {MAX_POST_CHARS}-character limit.")
        template_id = store().add_snippet("template", text, title=title)
        return jsonify(template=snippet_json(store().get_snippet(template_id))), 201

    @app.delete("/api/templates/<int:template_id>")
    def delete_template(template_id: int):
        get_snippet_or_404(template_id, "template")
        store().delete_snippet(template_id)
        return jsonify(ok=True)

    # --- portfolio website preview ---
    # The real site is served from PORTFOLIO_DIR under /site/<mode>/, with its
    # data/linkedin-updates.js swapped for a generated one per mode:
    #   live       exactly what's in the repo
    #   scheduled  + scheduled posts ticked for the portfolio
    #   <token>    + one draft from the editor (kept in memory for an hour)

    previews: dict[str, dict[str, Any]] = {}
    previews_lock = threading.Lock()

    def require_portfolio_dir() -> Path:
        if cfg.portfolio_dir is None or not cfg.portfolio_dir.is_dir():
            raise WebError("Portfolio isn't set up. Add PORTFOLIO_DIR to .env and restart the app.", 404)
        return cfg.portfolio_dir

    def remember_preview(entry: dict[str, Any], images: list[tuple[bytes, str]]) -> str:
        token = secrets.token_urlsafe(12)
        now = utc_now()
        with previews_lock:
            for old in [t for t, v in previews.items() if now - v["created"] > PREVIEW_TTL]:
                del previews[old]
            while len(previews) >= 10:
                del previews[min(previews, key=lambda t: previews[t]["created"])]
            previews[token] = {"entry": entry, "images": images, "created": now}
        return token

    def preview_uploads() -> list[tuple[bytes, str, str | None]]:
        """Images for a preview, kept in memory only: (bytes, extension, alt)."""
        slots = read_slots()
        if slots is None:
            single = read_image_upload(request.files.get("image"))
            return [(*single, request.form.get("alt_text", "").strip() or None)] if single else []
        files = request.files.getlist("image_files")
        result = []
        for slot in slots:
            upload = read_image_upload(files[slot_index(slot, "new", len(files))])
            if upload:
                result.append((*upload, slot_alt(slot)))
        return result

    @app.post("/api/portfolio/preview")
    def create_site_preview():
        require_portfolio_dir()
        text = request.form.get("text", "").replace("\r\n", "\n").strip()
        try:
            validate_post_text(text)
        except ValueError as exc:
            raise WebError(str(exc)) from None
        when = request.form.get("when", "").strip()
        try:
            publish_at = parse_when(when) if when and when != "now" else utc_now()
        except ValueError:
            publish_at = utc_now()
        uploads = preview_uploads()
        images = [{"src": f"{PREVIEW_IMAGE_PATH}/{n}", "alt": alt} for n, (_, _, alt) in enumerate(uploads)]
        entry = {
            "id": "preview", "urn": "preview", "url": "https://www.linkedin.com/feed/",
            "date": _iso(publish_at), "text": text,
            "image": images[0]["src"] if images else None, "alt": images[0]["alt"] if images else None,
            "images": images, "preview": "draft",
        }
        token = remember_preview(entry, [(data, ext) for data, ext, _ in uploads])
        return jsonify(token=token, path=f"/site/{token}/"), 201

    def site_updates_js(mode: str, preview: dict[str, Any] | None) -> Response:
        try:
            entries = portfolio.Portfolio(cfg.portfolio_dir).load()
        except portfolio.PortfolioError:
            entries = []
        if mode == "scheduled":
            for p in store().list_posts():
                if p.portfolio == "want" and p.status in ("queued", "publishing") and p.visibility == "PUBLIC":
                    images = [{"src": f"__ps__/post/{p.id}/{n}", "alt": img.alt} for n, img in enumerate(p.images)]
                    entries.append({
                        "id": f"scheduled-{p.id}", "urn": f"scheduled-{p.id}",
                        "url": "https://www.linkedin.com/feed/", "date": _iso(p.publish_at), "text": p.text,
                        "image": images[0]["src"] if images else None,
                        "alt": images[0]["alt"] if images else None,
                        "images": images, "preview": "scheduled",
                    })
        if preview:
            entries.append(dict(preview["entry"]))
        entries.sort(key=lambda e: e.get("date") or "", reverse=True)
        payload = {"generated_by": "linkedin-scheduler preview", "updates": entries}
        body = f"window.LINKEDIN_UPDATES = {json.dumps(payload, ensure_ascii=False)};\n"
        return Response(body, mimetype="text/javascript", headers={"Cache-Control": "no-store"})

    def site_index(root: Path) -> Response:
        index = root / "index.html"
        if not index.is_file():
            abort(404)
        html = index.read_text(encoding="utf-8", errors="replace")
        at = html.lower().rfind("</body>")
        html = html[:at] + _SITE_PREVIEW_HELPER + html[at:] if at != -1 else html + _SITE_PREVIEW_HELPER
        return Response(html, mimetype="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/site/<mode>/")
    @app.get("/site/<mode>/<path:subpath>")
    def portfolio_site(mode: str, subpath: str = ""):
        root = require_portfolio_dir()
        preview = None
        if mode not in ("live", "scheduled"):
            with previews_lock:
                preview = previews.get(mode)
            if preview is None:
                abort(404)
        if not subpath or subpath.endswith("/"):
            subpath += "index.html"
        if any(part.startswith(".") for part in subpath.replace("\\", "/").split("/")):
            abort(404)  # never serve .git, .env and friends
        if subpath == "data/linkedin-updates.js":
            return site_updates_js(mode, preview)
        if subpath == PREVIEW_IMAGE_PATH or subpath.startswith(PREVIEW_IMAGE_PATH + "/"):
            tail = subpath[len(PREVIEW_IMAGE_PATH):].strip("/") or "0"
            images = preview["images"] if preview else []
            if not tail.isdigit() or int(tail) >= len(images):
                abort(404)
            data, ext = images[int(tail)]
            return Response(data, mimetype=_IMAGE_MIME[ext], headers={"Cache-Control": "no-store"})
        if subpath.startswith("__ps__/post/"):
            parts = subpath[len("__ps__/post/"):].split("/")
            if not all(part.isdigit() for part in parts) or len(parts) > 2:
                abort(404)
            post = store().get_post(int(parts[0]))
            return send_image(post.images if post else (), int(parts[1]) if len(parts) == 2 else 0)
        if subpath == "index.html":
            return site_index(root)
        return send_from_directory(root, subpath, max_age=0)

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
