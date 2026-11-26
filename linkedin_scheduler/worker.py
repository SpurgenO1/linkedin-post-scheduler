"""Publishes due posts. LinkedIn has no scheduled-publish field, so this queue is the scheduler.

Policy per post (one "attempt" = one full upload-image + create-post try):
  * 429 / 5xx         -> back to the queue with backoff, until MAX_ATTEMPTS, then failed
  * 401               -> post untouched (attempt not spent), AuthError raised: re-login needed
  * 426               -> post untouched, ConfigError raised: LinkedIn-Version retired, update .env
  * other 4xx         -> failed immediately (a bug in what we sent)
  * network error     -> failed (not on the retry list; it may have reached LinkedIn)
  * local problem     -> failed (e.g. image file gone)
last_error is recorded on every failure.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Protocol

from .api import APIError, LinkedInClient, NetworkError
from .auth import RELOGIN_HINT, AuthError, get_valid_token
from .config import MAX_ATTEMPTS, Config, ConfigError
from .storage import Post, Store, TokenRecord
from .timeutil import format_local, utc_now

log = logging.getLogger("linkedin_scheduler.worker")

BASE_BACKOFF_SECONDS = 60
MAX_BACKOFF_SECONDS = 3600
STALE_PUBLISHING_AFTER = timedelta(minutes=15)


class Publisher(Protocol):
    def upload_image(self, owner_urn: str, path: Path | str) -> str: ...
    def create_post(
        self, author_urn: str, text: str, visibility: str,
        image_urn: str | None = None, alt_text: str | None = None,
        images: list[tuple[str, str | None]] | None = None,
    ) -> str: ...


class LocalPostError(Exception):
    """Problem on our side that retrying won't fix."""


@dataclass
class RunSummary:
    published: list[tuple[int, str]] = field(default_factory=list)
    retrying: list[tuple[int, int, datetime, str]] = field(default_factory=list)
    failed: list[tuple[int, str]] = field(default_factory=list)
    interrupted: list[int] = field(default_factory=list)

    @property
    def nothing_happened(self) -> bool:
        return not (self.published or self.retrying or self.failed or self.interrupted)


def retry_delay(attempt: int, retry_after: int | None) -> timedelta:
    if retry_after is not None:
        return timedelta(seconds=min(max(retry_after, 1), MAX_BACKOFF_SECONDS))
    return timedelta(seconds=min(BASE_BACKOFF_SECONDS * 2 ** (attempt - 1), MAX_BACKOFF_SECONDS))


def _publish(client: Publisher, store: Store, post: Post, author_urn: str) -> str:
    for image in post.images:  # fail before uploading anything if a file is gone
        if not image.urn and not Path(image.path).is_file():
            raise LocalPostError(f"Image file not found: {image.path}")
    uploaded: list[tuple[str, str | None]] = []
    for index, image in enumerate(post.images):
        urn = image.urn
        if not urn:
            urn = client.upload_image(author_urn, image.path)
            store.set_image_urn(post.id, urn, index)  # a retry reuses it instead of re-uploading
        uploaded.append((urn, image.alt))
    return client.create_post(author_urn, post.text, post.visibility, images=uploaded)


def run_due(
    cfg: Config,
    store: Store,
    *,
    token_provider: Callable[[], TokenRecord] | None = None,
    client_factory: Callable[[str], Publisher] | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> RunSummary:
    """Publish every post that is due right now, then return. Raises AuthError if a
    valid token can't be obtained; in that case nothing is claimed or posted."""
    token_provider = token_provider or (lambda: get_valid_token(cfg, store))
    client_factory = client_factory or (lambda tok: LinkedInClient(tok, cfg.api_version))
    summary = RunSummary()

    summary.interrupted = store.fail_stale_publishing(clock() - STALE_PUBLISHING_AFTER)
    for post_id in summary.interrupted:
        log.error("Post #%d was interrupted mid-publish; marked failed. Check your feed.", post_id)

    for post in store.due_posts(clock()):
        # Checked before every post: a token is never used once it's expired.
        token = token_provider()
        if not store.claim(post.id):
            continue  # another run/worker took it
        attempt = post.attempts + 1
        try:
            post_urn = _publish(client_factory(token.access_token), store, post, token.author_urn)
        except APIError as exc:
            if exc.status == 401:
                store.release(post.id)
                raise AuthError(
                    f"LinkedIn rejected the access token (HTTP 401) while publishing post "
                    f"#{post.id}; it was revoked or is invalid. The post is still queued. "
                    f"{RELOGIN_HINT}"
                ) from exc
            if exc.status == 426:
                # Not this post's fault: every call will fail until the version is bumped,
                # so stop instead of failing the whole queue one post at a time.
                store.release(post.id)
                raise ConfigError(
                    f"LinkedIn no longer accepts API version {cfg.api_version} (HTTP 426). "
                    f"Post #{post.id} is still queued. Set LINKEDIN_API_VERSION in .env to the "
                    "current YYYYMM version listed in LinkedIn's Posts API docs, then run again."
                ) from exc
            if exc.retryable and attempt < MAX_ATTEMPTS:
                next_at = clock() + retry_delay(attempt, exc.retry_after)
                store.mark_retry(post.id, attempt, next_at, str(exc))
                summary.retrying.append((post.id, attempt, next_at, str(exc)))
                log.warning(
                    "Post #%d attempt %d/%d failed (%s); retrying at %s",
                    post.id, attempt, MAX_ATTEMPTS, exc, format_local(next_at),
                )
            else:
                reason = str(exc)
                if exc.retryable:
                    reason = f"{reason} (gave up after {MAX_ATTEMPTS} attempts)"
                store.mark_failed(post.id, attempt, reason)
                summary.failed.append((post.id, reason))
                log.error("Post #%d failed: %s", post.id, reason)
        except NetworkError as exc:
            reason = (
                f"Network error, not retried: {exc}. The request may have reached LinkedIn; "
                "check your feed before re-adding."
            )
            store.mark_failed(post.id, attempt, reason)
            summary.failed.append((post.id, reason))
            log.error("Post #%d failed: %s", post.id, reason)
        except LocalPostError as exc:
            store.mark_failed(post.id, attempt, str(exc))
            summary.failed.append((post.id, str(exc)))
            log.error("Post #%d failed: %s", post.id, exc)
        except Exception as exc:  # never leave a post stuck in 'publishing'
            reason = f"Unexpected error: {exc!r}. Check your feed before re-adding."
            store.mark_failed(post.id, attempt, reason)
            summary.failed.append((post.id, reason))
            log.exception("Post #%d failed unexpectedly", post.id)
        else:
            store.mark_published(post.id, attempt, post_urn)
            summary.published.append((post.id, post_urn))
            log.info("Post #%d published: %s", post.id, post_urn)

    return summary


PORTFOLIO_RETRY_AFTER = timedelta(minutes=5)


def worker_loop(cfg: Config, store: Store, interval: float, sleep: Callable[[float], None] = time.sleep) -> None:
    """Poll forever. AuthError/ConfigError propagate (the CLI exits loudly); anything else
    is logged and the loop carries on. Portfolio problems never stop publishing."""
    from . import portfolio  # local import keeps the worker usable without a portfolio

    log.info("Worker polling every %ss. Ctrl+C to stop.", interval)
    next_portfolio = utc_now()
    while True:
        try:
            run_due(cfg, store)
        except (AuthError, ConfigError):
            raise
        except Exception:
            log.exception("Worker pass failed; will try again next interval")
        if cfg.portfolio_dir and utc_now() >= next_portfolio:
            try:
                result = portfolio.sync(cfg, store)
                if result and (result.added or result.removed or result.pushed):
                    log.info("Portfolio: +%d / -%d update(s)%s", len(result.added), len(result.removed),
                             ", pushed" if result.pushed else "")
            except portfolio.PortfolioError as exc:
                log.warning("Portfolio not updated: %s (retrying in 5 min)", exc)
                next_portfolio = utc_now() + PORTFOLIO_RETRY_AFTER
        sleep(interval)
