"""3-legged OAuth: browser login, localhost redirect catcher, token refresh/expiry."""

from __future__ import annotations

import os
import secrets
import time
import webbrowser
from datetime import datetime, timedelta
from html import escape as html_escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, quote, urlencode, urlparse

import requests

from .api import LinkedInClient, LinkedInError
from .config import AUTHORIZATION_URL, SCOPES, TOKEN_URL, Config, ConfigError
from .storage import Store, TokenRecord
from .timeutil import format_local, utc_now

# Treat a token this close to expiry as already expired: never start a post
# with a token that could lapse mid-request.
EXPIRY_MARGIN = timedelta(minutes=5)
EXPIRY_WARNING = timedelta(days=7)
LOGIN_TIMEOUT_SECONDS = 300


class AuthError(Exception):
    """Something only the user can fix, usually by re-running `login`."""


RELOGIN_HINT = "Re-run:  linkedin-scheduler login"


# --- authorization URL & redirect catcher ----------------------------------

def build_authorization_url(cfg: Config, state: str) -> str:
    params = {
        "response_type": "code",
        "client_id": cfg.client_id,
        "redirect_uri": cfg.redirect_uri,
        "state": state,
        "scope": " ".join(SCOPES),
    }
    return f"{AUTHORIZATION_URL}?{urlencode(params, quote_via=quote)}"


class _LoopbackServer(HTTPServer):
    # On Windows SO_REUSEADDR lets a second process bind a port that is already
    # in use, which could hand our redirect to someone else. Keep it off there.
    allow_reuse_address = os.name != "nt"


class CallbackServer:
    """Throwaway HTTP server that catches exactly one OAuth redirect."""

    def __init__(self, redirect_uri: str, expected_state: str):
        parsed = urlparse(redirect_uri)
        if parsed.scheme != "http" or parsed.hostname not in ("localhost", "127.0.0.1"):
            raise ConfigError(
                f"LINKEDIN_REDIRECT_URI must be http://localhost:<port>/<path>, got {redirect_uri!r}"
            )
        self.path = parsed.path or "/"
        self.code: str | None = None
        self.error: str | None = None
        expected = expected_state.encode()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
                url = urlparse(self.path)
                if url.path != outer.path:
                    self.send_error(404)
                    return
                params = parse_qs(url.query)
                got_state = params.get("state", [""])[0]
                # Verify state before looking at anything else in the redirect.
                if not secrets.compare_digest(got_state.encode(), expected):
                    outer.error = (
                        "OAuth state mismatch: the redirect did not come from the login "
                        "this command started. The code was discarded."
                    )
                    self._reply(400, "State mismatch. The code was not used. Run login again.")
                    return
                if "error" in params:
                    desc = params.get("error_description", [""])[0]
                    outer.error = f"LinkedIn returned error={params['error'][0]}: {desc}"
                    self._reply(400, f"Login failed: {params['error'][0]}. {desc}")
                    return
                code = params.get("code", [""])[0]
                if not code:
                    outer.error = "Redirect had a valid state but no authorization code."
                    self._reply(400, "No authorization code in the redirect.")
                    return
                outer.code = code
                self._reply(200, "Login complete. You can close this tab and go back to the terminal.")

            def _reply(self, status: int, message: str) -> None:
                body = (
                    "<!doctype html><meta charset=utf-8><title>LinkedIn scheduler</title>"
                    f"<p style='font:16px system-ui;margin:2em'>{html_escape(message)}</p>"
                ).encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # silence access log
                pass

        port = parsed.port if parsed.port is not None else 80
        try:
            self._server = _LoopbackServer(("127.0.0.1", port), Handler)
        except OSError as exc:
            raise AuthError(
                f"Couldn't listen on 127.0.0.1:{port} for the OAuth redirect ({exc}). "
                "Is something else using that port?"
            ) from exc
        self._server.timeout = 0.5

    @property
    def port(self) -> int:
        return self._server.server_address[1]

    def wait_for_code(self, timeout: float = LOGIN_TIMEOUT_SECONDS) -> str:
        deadline = time.monotonic() + timeout
        try:
            while self.code is None and self.error is None:
                if time.monotonic() > deadline:
                    raise AuthError(f"Timed out after {int(timeout)}s waiting for the LinkedIn redirect.")
                self._server.handle_request()
        finally:
            self._server.server_close()
        if self.error:
            raise AuthError(self.error)
        assert self.code is not None
        return self.code


# --- token endpoint ---------------------------------------------------------

def _token_request(data: dict[str, str], session: requests.Session | None) -> dict[str, Any]:
    http = session or requests
    try:
        resp = http.post(
            TOKEN_URL,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=(10, 30),
        )
    except requests.RequestException as exc:
        raise AuthError(f"Couldn't reach LinkedIn's token endpoint: {exc}") from exc
    if resp.status_code != 200:
        raise AuthError(f"Token endpoint returned HTTP {resp.status_code}: {resp.text[:500]}")
    try:
        payload = resp.json()
        valid = bool(payload["access_token"]) and int(payload["expires_in"]) > 0
    except (ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        raise AuthError(f"Unexpected token endpoint response: {resp.text[:500]}")
    return payload


def _record_from_payload(
    payload: dict[str, Any], now: datetime, previous: TokenRecord | None = None
) -> TokenRecord:
    refresh_token = payload.get("refresh_token") or (previous.refresh_token if previous else None)
    if payload.get("refresh_token_expires_in"):
        refresh_expires = now + timedelta(seconds=int(payload["refresh_token_expires_in"]))
    else:
        refresh_expires = previous.refresh_token_expires_at if previous else None
    return TokenRecord(
        access_token=payload["access_token"],
        expires_at=now + timedelta(seconds=int(payload["expires_in"])),
        refresh_token=refresh_token,
        refresh_token_expires_at=refresh_expires if refresh_token else None,
        scope=payload.get("scope") or (previous.scope if previous else None),
        author_urn=previous.author_urn if previous else None,
        name=previous.name if previous else None,
    )


# --- public entry points ----------------------------------------------------

def login(
    cfg: Config,
    store: Store,
    on_url: Callable[[str], None] = print,
    open_browser: bool = True,
    session: requests.Session | None = None,
) -> TokenRecord:
    cfg.require_credentials()
    state = secrets.token_urlsafe(32)
    server = CallbackServer(cfg.redirect_uri, state)  # listen before the browser can redirect
    url = build_authorization_url(cfg, state)
    on_url(url)
    if open_browser:
        webbrowser.open(url)
    code = server.wait_for_code()

    now = utc_now()
    payload = _token_request(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": cfg.redirect_uri,
            "client_id": cfg.client_id,
            "client_secret": cfg.client_secret,
        },
        session,
    )
    rec = _record_from_payload(payload, now)

    try:
        info = LinkedInClient(rec.access_token, cfg.api_version, session=session).userinfo()
    except LinkedInError as exc:
        raise AuthError(f"Got a token but GET /v2/userinfo failed: {exc}") from exc
    sub = info.get("sub")
    if not sub:
        raise AuthError(f"/v2/userinfo returned no 'sub': {info}")

    rec = TokenRecord(
        access_token=rec.access_token,
        expires_at=rec.expires_at,
        refresh_token=rec.refresh_token,
        refresh_token_expires_at=rec.refresh_token_expires_at,
        scope=rec.scope,
        author_urn=f"urn:li:person:{sub}",
        name=info.get("name"),
    )
    store.save_token(rec)
    return rec


def get_valid_token(
    cfg: Config,
    store: Store,
    now: datetime | None = None,
    session: requests.Session | None = None,
) -> TokenRecord:
    """Return a token that is good for at least EXPIRY_MARGIN, refreshing if possible.

    Raises AuthError (never returns an expired token) when the user must log in again.
    """
    now = now or utc_now()
    rec = store.load_token()
    if rec is None or not rec.author_urn:
        raise AuthError("Not logged in. Run:  linkedin-scheduler login")
    if rec.expires_at - EXPIRY_MARGIN > now:
        return rec

    when = format_local(rec.expires_at)
    if not rec.refresh_token:
        raise AuthError(
            f"Access token expired (or expires within {int(EXPIRY_MARGIN.total_seconds() // 60)} min) "
            f"at {when}. LinkedIn issues refresh tokens only to apps with Marketing Developer "
            f"Platform access, so this one can't be renewed automatically. Nothing was posted. "
            f"{RELOGIN_HINT}"
        )
    if rec.refresh_token_expires_at and rec.refresh_token_expires_at <= now:
        raise AuthError(f"Access token and refresh token have both expired. {RELOGIN_HINT}")

    cfg.require_credentials()
    try:
        payload = _token_request(
            {
                "grant_type": "refresh_token",
                "refresh_token": rec.refresh_token,
                "client_id": cfg.client_id,
                "client_secret": cfg.client_secret,
            },
            session,
        )
    except AuthError as exc:
        raise AuthError(f"Token refresh failed: {exc}. {RELOGIN_HINT}") from exc
    new = _record_from_payload(payload, now, previous=rec)
    store.save_token(new)
    return new


def expiry_warning(store: Store, now: datetime | None = None) -> str | None:
    """A heads-up when a non-refreshable token is close to expiry."""
    now = now or utc_now()
    rec = store.load_token()
    if rec is None or rec.refresh_token:
        return None
    remaining = rec.expires_at - now
    if remaining <= timedelta(0):
        return f"Access token expired at {format_local(rec.expires_at)}. {RELOGIN_HINT}"
    if remaining <= EXPIRY_WARNING:
        return (
            f"Access token expires {format_local(rec.expires_at)} (in {remaining.days}d "
            f"{remaining.seconds // 3600}h) and can't be refreshed. {RELOGIN_HINT} before then."
        )
    return None
