"""SQLite state: the post queue and the OAuth token.

Post lifecycle:

    queued --claim--> publishing --> published
       ^                  |  \\--> failed     (4xx, network error, or 5 attempts used)
       |                  |
       +---- retry -------+                  (429/5xx with attempts left; waits for next_attempt_at)
    queued --cancel--> cancelled

`claim` is a single conditional UPDATE, so a `worker` and a `run` started at
the same time can't both publish the same post.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Sequence

from .timeutil import from_db, to_db, utc_now

STATUSES = ("queued", "publishing", "published", "failed", "cancelled")


@dataclass(frozen=True)
class PostImage:
    """One attached image. `urn` caches LinkedIn's image id after upload so retries reuse it."""
    path: str
    alt: str | None = None
    urn: str | None = None


def _images_json(images: Sequence[PostImage]) -> str | None:
    if not images:
        return None
    return json.dumps([{"path": i.path, "alt": i.alt, "urn": i.urn} for i in images], ensure_ascii=False)


def _images_from_row(row: sqlite3.Row) -> tuple[PostImage, ...]:
    """Ordered images; rows written before multi-image support fall back to the single columns."""
    raw = row["images"] if "images" in row.keys() else None
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = []
        return tuple(PostImage(d["path"], d.get("alt"), d.get("urn"))
                     for d in data if isinstance(d, dict) and d.get("path"))
    if row["image_path"]:
        urn = row["image_urn"] if "image_urn" in row.keys() else None
        return (PostImage(row["image_path"], row["alt_text"], urn),)
    return ()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    text             TEXT    NOT NULL,
    publish_at       TEXT    NOT NULL,             -- UTC, YYYY-MM-DDTHH:MM:SSZ
    visibility       TEXT    NOT NULL CHECK (visibility IN ('PUBLIC', 'CONNECTIONS')),
    image_path       TEXT,
    alt_text         TEXT,
    image_urn        TEXT,                         -- cached so retries don't re-upload
    status           TEXT    NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued', 'publishing', 'published', 'failed', 'cancelled')),
    attempts         INTEGER NOT NULL DEFAULT 0,
    next_attempt_at  TEXT,
    last_error       TEXT,
    post_urn         TEXT,
    created_at       TEXT    NOT NULL,
    updated_at       TEXT    NOT NULL,
    published_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_posts_status_publish_at ON posts (status, publish_at);

CREATE TABLE IF NOT EXISTS snippets (               -- drafts and user templates; never published
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL CHECK (kind IN ('draft', 'template')),
    title       TEXT,
    text        TEXT NOT NULL DEFAULT '',
    visibility  TEXT NOT NULL DEFAULT 'PUBLIC' CHECK (visibility IN ('PUBLIC', 'CONNECTIONS')),
    image_path  TEXT,
    alt_text    TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auth (
    id                        INTEGER PRIMARY KEY CHECK (id = 1),
    access_token              TEXT NOT NULL,
    expires_at                TEXT NOT NULL,
    refresh_token             TEXT,
    refresh_token_expires_at  TEXT,
    scope                     TEXT,
    author_urn                TEXT,
    name                      TEXT,
    updated_at                TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Post:
    id: int
    text: str
    publish_at: datetime
    visibility: str
    image_path: str | None
    alt_text: str | None
    image_urn: str | None
    status: str
    attempts: int
    next_attempt_at: datetime | None
    last_error: str | None
    post_urn: str | None
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None
    # Portfolio mirroring: None (off) | 'want' (add once published) | 'added' | 'remove'
    portfolio: str | None = None
    portfolio_error: str | None = None
    # All attached images in order. image_path/alt_text/image_urn mirror the first one.
    images: tuple[PostImage, ...] = ()

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Post":
        images = _images_from_row(row)
        first = images[0] if images else None
        return cls(
            id=row["id"],
            text=row["text"],
            publish_at=from_db(row["publish_at"]),
            visibility=row["visibility"],
            image_path=first.path if first else None,
            alt_text=first.alt if first else None,
            image_urn=first.urn if first else None,
            images=images,
            status=row["status"],
            attempts=row["attempts"],
            next_attempt_at=from_db(row["next_attempt_at"]),
            last_error=row["last_error"],
            post_urn=row["post_urn"],
            created_at=from_db(row["created_at"]),
            updated_at=from_db(row["updated_at"]),
            published_at=from_db(row["published_at"]),
            portfolio=row["portfolio"],
            portfolio_error=row["portfolio_error"],
        )


@dataclass(frozen=True)
class Snippet:
    id: int
    kind: str
    title: str | None
    text: str
    visibility: str
    image_path: str | None
    alt_text: str | None
    created_at: datetime
    updated_at: datetime
    portfolio: bool = False
    images: tuple[PostImage, ...] = ()

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Snippet":
        images = _images_from_row(row)
        first = images[0] if images else None
        return cls(
            id=row["id"], kind=row["kind"], title=row["title"], text=row["text"],
            visibility=row["visibility"],
            image_path=first.path if first else None, alt_text=first.alt if first else None,
            created_at=from_db(row["created_at"]), updated_at=from_db(row["updated_at"]),
            portfolio=bool(row["portfolio"]), images=images,
        )


@dataclass(frozen=True)
class TokenRecord:
    access_token: str
    expires_at: datetime
    refresh_token: str | None = None
    refresh_token_expires_at: datetime | None = None
    scope: str | None = None
    author_urn: str | None = None
    name: str | None = None


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        # Autocommit mode: every statement is its own transaction, which is all
        # the atomicity the conditional UPDATEs below need.
        self.conn = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(_SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Add columns introduced after the first release to existing databases."""
        wanted = {
            "posts": [("portfolio", "TEXT"), ("portfolio_error", "TEXT"), ("images", "TEXT")],
            "snippets": [("portfolio", "INTEGER NOT NULL DEFAULT 0"), ("images", "TEXT")],
        }
        for table, cols in wanted.items():
            have = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for name, decl in cols:
                if name in have:
                    continue
                try:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                except sqlite3.OperationalError as exc:  # another process just added it
                    if "duplicate column" not in str(exc).lower():
                        raise

    def close(self) -> None:
        self.conn.close()

    # --- posts --------------------------------------------------------------

    def add_post(
        self,
        text: str,
        publish_at: datetime,
        visibility: str,
        image_path: str | None = None,
        alt_text: str | None = None,
        portfolio: bool = False,
        images: Sequence[PostImage] | None = None,
    ) -> int:
        if images is None:
            images = (PostImage(image_path, alt_text),) if image_path else ()
        first = images[0] if images else None
        now = to_db(utc_now())
        cur = self.conn.execute(
            """INSERT INTO posts (text, publish_at, visibility, image_path, alt_text, images,
                                  status, created_at, updated_at, portfolio)
               VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)""",
            (text, to_db(publish_at), visibility, first.path if first else None, first.alt if first else None,
             _images_json(images), now, now, "want" if portfolio else None),
        )
        return int(cur.lastrowid)

    def set_images(self, post_id: int, images: Sequence[PostImage]) -> None:
        first = images[0] if images else None
        self.conn.execute(
            """UPDATE posts SET images = ?, image_path = ?, alt_text = ?, image_urn = ?, updated_at = ?
               WHERE id = ?""",
            (_images_json(images), first.path if first else None, first.alt if first else None,
             first.urn if first else None, to_db(utc_now()), post_id),
        )

    def set_portfolio(self, post_id: int, state: str | None, error: str | None = None) -> None:
        self.conn.execute(
            "UPDATE posts SET portfolio = ?, portfolio_error = ?, updated_at = ? WHERE id = ?",
            (state, error, to_db(utc_now()), post_id),
        )

    def portfolio_work(self) -> list[Post]:
        """Published posts waiting to be added to the portfolio, and posts to take off it."""
        rows = self.conn.execute(
            """SELECT * FROM posts
               WHERE (portfolio = 'want' AND status = 'published') OR portfolio = 'remove'
               ORDER BY published_at, id"""
        )
        return [Post.from_row(r) for r in rows]

    def get_post(self, post_id: int) -> Post | None:
        row = self.conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
        return Post.from_row(row) if row else None

    def list_posts(self, status: str | None = None) -> list[Post]:
        if status:
            rows = self.conn.execute(
                "SELECT * FROM posts WHERE status = ? ORDER BY publish_at, id", (status,)
            )
        else:
            rows = self.conn.execute("SELECT * FROM posts ORDER BY publish_at, id")
        return [Post.from_row(r) for r in rows]

    def due_posts(self, now: datetime) -> list[Post]:
        ts = to_db(now)
        rows = self.conn.execute(
            """SELECT * FROM posts
               WHERE status = 'queued'
                 AND publish_at <= ?
                 AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
               ORDER BY publish_at, id""",
            (ts, ts),
        )
        return [Post.from_row(r) for r in rows]

    def claim(self, post_id: int) -> bool:
        """Atomically move queued -> publishing. False if someone else got it first."""
        cur = self.conn.execute(
            "UPDATE posts SET status = 'publishing', updated_at = ? WHERE id = ? AND status = 'queued'",
            (to_db(utc_now()), post_id),
        )
        return cur.rowcount == 1

    def release(self, post_id: int) -> None:
        """Return a claimed post to the queue without spending an attempt (auth problems)."""
        self.conn.execute(
            "UPDATE posts SET status = 'queued', updated_at = ? WHERE id = ? AND status = 'publishing'",
            (to_db(utc_now()), post_id),
        )

    def set_image_urn(self, post_id: int, image_urn: str, index: int = 0) -> None:
        """Cache the LinkedIn URN of one uploaded image so a retry doesn't upload it again."""
        post = self.get_post(post_id)
        if post is None or index >= len(post.images):
            return
        images = list(post.images)
        images[index] = replace(images[index], urn=image_urn)
        self.set_images(post_id, images)

    def mark_published(self, post_id: int, attempts: int, post_urn: str) -> None:
        now = to_db(utc_now())
        self.conn.execute(
            """UPDATE posts SET status = 'published', attempts = ?, post_urn = ?,
                                next_attempt_at = NULL, published_at = ?, updated_at = ?
               WHERE id = ?""",
            (attempts, post_urn, now, now, post_id),
        )

    def mark_retry(self, post_id: int, attempts: int, next_attempt_at: datetime, error: str) -> None:
        self.conn.execute(
            """UPDATE posts SET status = 'queued', attempts = ?, next_attempt_at = ?,
                                last_error = ?, updated_at = ?
               WHERE id = ?""",
            (attempts, to_db(next_attempt_at), error, to_db(utc_now()), post_id),
        )

    def mark_failed(self, post_id: int, attempts: int, error: str) -> None:
        self.conn.execute(
            """UPDATE posts SET status = 'failed', attempts = ?, next_attempt_at = NULL,
                                last_error = ?, updated_at = ?
               WHERE id = ?""",
            (attempts, error, to_db(utc_now()), post_id),
        )

    def update_post(
        self,
        post_id: int,
        text: str,
        publish_at: datetime,
        visibility: str,
        images: Sequence[PostImage],
        portfolio: bool = False,
    ) -> bool:
        """Edit a queued post. An edited post starts fresh (attempts reset); kept images keep
        their cached upload. False if it is no longer queued (the publisher just claimed it)."""
        first = images[0] if images else None
        cur = self.conn.execute(
            """UPDATE posts SET text = ?, publish_at = ?, visibility = ?, images = ?,
                                image_path = ?, alt_text = ?, image_urn = ?,
                                portfolio = ?, portfolio_error = NULL,
                                attempts = 0, next_attempt_at = NULL, last_error = NULL, updated_at = ?
               WHERE id = ? AND status = 'queued'""",
            (text, to_db(publish_at), visibility, _images_json(images),
             first.path if first else None, first.alt if first else None, first.urn if first else None,
             "want" if portfolio else None, to_db(utc_now()), post_id),
        )
        return cur.rowcount == 1

    def requeue_failed(self, post_id: int, now: datetime) -> bool:
        """Put a failed post back in the queue; if its time has passed it goes out right away."""
        ts = to_db(now)
        cur = self.conn.execute(
            """UPDATE posts SET status = 'queued', attempts = 0, next_attempt_at = NULL, last_error = NULL,
                                publish_at = CASE WHEN publish_at < ? THEN ? ELSE publish_at END,
                                updated_at = ?
               WHERE id = ? AND status = 'failed'""",
            (ts, ts, ts, post_id),
        )
        return cur.rowcount == 1

    def remove_post(self, post_id: int) -> bool:
        """Forget a post locally. Never removes one that is queued or mid-publish."""
        cur = self.conn.execute(
            "DELETE FROM posts WHERE id = ? AND status NOT IN ('queued', 'publishing')", (post_id,)
        )
        return cur.rowcount == 1

    def cancel(self, post_id: int) -> bool:
        cur = self.conn.execute(
            "UPDATE posts SET status = 'cancelled', next_attempt_at = NULL, updated_at = ? "
            "WHERE id = ? AND status = 'queued'",
            (to_db(utc_now()), post_id),
        )
        return cur.rowcount == 1

    def fail_stale_publishing(self, older_than: datetime) -> list[int]:
        """Posts stuck in 'publishing' (process killed mid-call) can't be safely retried:
        LinkedIn may already have created them. Fail them so a human checks the feed."""
        ids = [
            r["id"]
            for r in self.conn.execute(
                "SELECT id FROM posts WHERE status = 'publishing' AND updated_at < ?",
                (to_db(older_than),),
            )
        ]
        for post_id in ids:
            self.conn.execute(
                """UPDATE posts SET status = 'failed', attempts = attempts + 1, last_error = ?,
                                    updated_at = ?
                   WHERE id = ? AND status = 'publishing'""",
                (
                    "Interrupted while publishing; it may or may not be live. "
                    "Check your LinkedIn feed before re-adding it.",
                    to_db(utc_now()),
                    post_id,
                ),
            )
        return ids

    # --- drafts & templates -------------------------------------------------

    def add_snippet(
        self,
        kind: str,
        text: str,
        title: str | None = None,
        visibility: str = "PUBLIC",
        image_path: str | None = None,
        alt_text: str | None = None,
        portfolio: bool = False,
        images: Sequence[PostImage] | None = None,
    ) -> int:
        if images is None:
            images = (PostImage(image_path, alt_text),) if image_path else ()
        first = images[0] if images else None
        now = to_db(utc_now())
        cur = self.conn.execute(
            """INSERT INTO snippets (kind, title, text, visibility, image_path, alt_text, images,
                                     created_at, updated_at, portfolio)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (kind, title, text, visibility, first.path if first else None, first.alt if first else None,
             _images_json(images), now, now, 1 if portfolio else 0),
        )
        return int(cur.lastrowid)

    def update_snippet(
        self,
        snippet_id: int,
        text: str,
        visibility: str,
        images: Sequence[PostImage] = (),
        title: str | None = None,
        portfolio: bool = False,
    ) -> bool:
        first = images[0] if images else None
        cur = self.conn.execute(
            """UPDATE snippets SET text = ?, visibility = ?, image_path = ?, alt_text = ?, images = ?,
                                   title = COALESCE(?, title), portfolio = ?, updated_at = ?
               WHERE id = ?""",
            (text, visibility, first.path if first else None, first.alt if first else None, _images_json(images),
             title, 1 if portfolio else 0, to_db(utc_now()), snippet_id),
        )
        return cur.rowcount == 1

    def get_snippet(self, snippet_id: int, kind: str | None = None) -> Snippet | None:
        row = self.conn.execute("SELECT * FROM snippets WHERE id = ?", (snippet_id,)).fetchone()
        if not row or (kind and row["kind"] != kind):
            return None
        return Snippet.from_row(row)

    def list_snippets(self, kind: str) -> list[Snippet]:
        rows = self.conn.execute(
            "SELECT * FROM snippets WHERE kind = ? ORDER BY updated_at DESC, id DESC", (kind,)
        )
        return [Snippet.from_row(r) for r in rows]

    def delete_snippet(self, snippet_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM snippets WHERE id = ?", (snippet_id,))
        return cur.rowcount == 1

    # --- auth ---------------------------------------------------------------

    def save_token(self, rec: TokenRecord) -> None:
        self.conn.execute(
            """INSERT OR REPLACE INTO auth (id, access_token, expires_at, refresh_token,
                   refresh_token_expires_at, scope, author_urn, name, updated_at)
               VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                rec.access_token,
                to_db(rec.expires_at),
                rec.refresh_token,
                to_db(rec.refresh_token_expires_at) if rec.refresh_token_expires_at else None,
                rec.scope,
                rec.author_urn,
                rec.name,
                to_db(utc_now()),
            ),
        )

    def load_token(self) -> TokenRecord | None:
        row = self.conn.execute("SELECT * FROM auth WHERE id = 1").fetchone()
        if not row:
            return None
        return TokenRecord(
            access_token=row["access_token"],
            expires_at=from_db(row["expires_at"]),
            refresh_token=row["refresh_token"],
            refresh_token_expires_at=from_db(row["refresh_token_expires_at"]),
            scope=row["scope"],
            author_urn=row["author_urn"],
            name=row["name"],
        )
