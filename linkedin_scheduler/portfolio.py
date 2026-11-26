"""Mirror chosen published posts into a static portfolio site (a git repo) and push it.

Optional: enabled by setting PORTFOLIO_DIR. Only posts you tick, only public
ones, and only after they are live on LinkedIn. This module owns three paths
inside the portfolio repo and never touches anything else:

    data/linkedin-updates.json   the list of updates (source of truth, newest first)
    data/linkedin-updates.js     the same data as `window.LINKEDIN_UPDATES = {...}` for the page
    assets/updates/              copies of the posts' images

Commits name those paths explicitly, so unrelated work in the repo is never
swept into an automatic commit.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Config
from .storage import Post, Store

ENTRIES_JSON = "data/linkedin-updates.json"
ENTRIES_JS = "data/linkedin-updates.js"
IMAGES_DIR = "assets/updates"
OWNED_PATHS = (ENTRIES_JSON, ENTRIES_JS, IMAGES_DIR)

_lock = threading.Lock()  # one portfolio write at a time (publisher thread vs. web requests)


class PortfolioError(Exception):
    """The portfolio couldn't be updated; the reason is meant for the user."""


@dataclass
class SyncResult:
    added: list[int] = field(default_factory=list)
    removed: list[int] = field(default_factory=list)
    skipped: list[int] = field(default_factory=list)
    committed: bool = False
    pushed: bool = False
    unpushed: int = 0


def entry_id(post_urn: str) -> str:
    tail = post_urn.rsplit(":", 1)[-1]
    return "".join(ch for ch in tail if ch.isalnum() or ch in "-_") or "post"


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


class Portfolio:
    def __init__(self, root: Path | str, commit_name: str | None = None,
                 commit_email: str | None = None, timeout: float = 120.0):
        self.root = Path(root)
        self.commit_name = commit_name
        self.commit_email = commit_email
        self.timeout = timeout

    @classmethod
    def from_config(cls, cfg: Config) -> "Portfolio":
        if cfg.portfolio_dir is None:
            raise PortfolioError("Portfolio isn't set up. Add PORTFOLIO_DIR to .env.")
        return cls(cfg.portfolio_dir, cfg.portfolio_commit_name, cfg.portfolio_commit_email)

    # --- git -----------------------------------------------------------------

    def _git(self, *args: str, check: bool = True, env_extra: dict[str, str] | None = None):
        # Never block on a credential prompt from a background thread.
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
        if env_extra:
            env.update(env_extra)
        try:
            result = subprocess.run(
                ["git", "-C", str(self.root), *args], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=self.timeout, env=env,
            )
        except FileNotFoundError:
            raise PortfolioError("git isn't installed or isn't on PATH.") from None
        except subprocess.TimeoutExpired:
            raise PortfolioError(f"git {args[0]} timed out after {int(self.timeout)}s.") from None
        if check and result.returncode != 0:
            lines = (result.stderr or result.stdout).strip().splitlines()
            detail = " ".join(lines[-3:])[:400] or f"exit code {result.returncode}"
            raise PortfolioError(f"git {args[0]} failed in the portfolio repo: {detail}")
        return result

    def check(self) -> None:
        if not self.root.is_dir():
            raise PortfolioError(f"Portfolio folder not found: {self.root}")
        r = self._git("rev-parse", "--is-inside-work-tree", check=False)
        if r.returncode != 0 or r.stdout.strip() != "true":
            raise PortfolioError(f"{self.root} isn't a git repository.")

    def commit(self, message: str) -> bool:
        """Commit only the paths this module owns. False if nothing changed."""
        images = self.root / IMAGES_DIR
        images.mkdir(parents=True, exist_ok=True)
        keep = images / ".gitkeep"
        if not keep.exists():
            keep.write_text("", encoding="utf-8")
        self._git("add", "-A", "--", *OWNED_PATHS)
        if self._git("diff", "--cached", "--quiet", "--", *OWNED_PATHS, check=False).returncode == 0:
            return False
        env: dict[str, str] = {}
        if self.commit_name:
            env.update(GIT_AUTHOR_NAME=self.commit_name, GIT_COMMITTER_NAME=self.commit_name)
        if self.commit_email:
            env.update(GIT_AUTHOR_EMAIL=self.commit_email, GIT_COMMITTER_EMAIL=self.commit_email)
        self._git("commit", "-m", message, "--", *OWNED_PATHS, env_extra=env)
        return True

    def unpushed(self) -> int:
        r = self._git("rev-list", "--count", "@{u}..HEAD", check=False)
        if r.returncode != 0:
            raise PortfolioError(
                "The portfolio's current branch has no upstream on GitHub. "
                "Push it once yourself (git push -u origin <branch>), then it will push automatically."
            )
        return int(r.stdout.strip() or 0)

    def push(self) -> None:
        try:
            self._git("push")
        except PortfolioError as exc:
            text = str(exc)
            if "rejected" in text or "fetch first" in text or "non-fast-forward" in text:
                raise PortfolioError(
                    "GitHub has portfolio changes this computer doesn't have yet. Run `git pull` in "
                    "the portfolio folder; the update will be pushed on the next try."
                ) from None
            if "Authentication" in text or "could not read Username" in text or "terminal prompts disabled" in text:
                raise PortfolioError(
                    "GitHub asked for a login. Push the portfolio once from a terminal "
                    "(git push) so your credentials are saved, then it will push automatically."
                ) from None
            raise

    # --- data files ----------------------------------------------------------

    def load(self) -> list[dict[str, Any]]:
        path = self.root / ENTRIES_JSON
        if not path.is_file():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            raise PortfolioError(f"{ENTRIES_JSON} isn't valid JSON ({exc}). Fix or delete it.") from None
        items = data.get("updates", []) if isinstance(data, dict) else []
        return [e for e in items if isinstance(e, dict) and e.get("urn")]

    def save(self, entries: list[dict[str, Any]]) -> None:
        entries = sorted(entries, key=lambda e: e.get("date") or "", reverse=True)
        payload = {"generated_by": "linkedin-scheduler", "updates": entries}
        (self.root / "data").mkdir(parents=True, exist_ok=True)
        (self.root / ENTRIES_JSON).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        (self.root / ENTRIES_JS).write_text(
            "// Generated by linkedin-scheduler from linkedin-updates.json. Don't edit by hand.\n"
            f"window.LINKEDIN_UPDATES = {json.dumps(payload, ensure_ascii=False)};\n",
            encoding="utf-8", newline="\n")

    def build_entry(self, post: Post) -> dict[str, Any]:
        """Copy every image (in order) and describe the post. `image`/`alt` repeat the
        first image so pages written for single images keep working."""
        eid = entry_id(post.post_urn or f"post-{post.id}")
        dest_dir = self.root / IMAGES_DIR
        self.remove_images(eid)
        images: list[dict[str, Any]] = []
        for image in post.images:
            src = Path(image.path)
            if not src.is_file():
                continue
            dest_dir.mkdir(parents=True, exist_ok=True)
            n = len(images) + 1
            dest = dest_dir / (f"{eid}{src.suffix.lower() or '.png'}" if n == 1
                               else f"{eid}-{n}{src.suffix.lower() or '.png'}")
            shutil.copyfile(src, dest)
            images.append({"src": f"{IMAGES_DIR}/{dest.name}", "alt": image.alt or None})
        return {
            "id": eid,
            "urn": post.post_urn,
            "url": f"https://www.linkedin.com/feed/update/{post.post_urn}/",
            "date": _iso(post.published_at or post.publish_at),
            "text": post.text,
            "image": images[0]["src"] if images else None,
            "alt": images[0]["alt"] if images else None,
            "images": images,
        }

    def remove_images(self, eid: str) -> None:
        folder = self.root / IMAGES_DIR
        if folder.is_dir():
            for pattern in (f"{eid}.*", f"{eid}-*.*"):
                for f in folder.glob(pattern):
                    f.unlink(missing_ok=True)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def sync(cfg: Config, store: Store, *, push: bool | None = None) -> SyncResult | None:
    """Apply pending portfolio additions/removals, commit, and push if enabled.

    Database state only changes after the commit succeeds, so a failed run is
    simply retried next time. Returns None when the portfolio isn't configured.
    """
    if cfg.portfolio_dir is None:
        return None
    with _lock:
        pf = Portfolio.from_config(cfg)
        pf.check()
        result = SyncResult()
        work = store.portfolio_work()
        if work:
            by_urn = {e["urn"]: e for e in pf.load()}
            decisions: list[tuple[int, str | None, str | None]] = []
            for post in work:
                if post.portfolio == "remove":
                    if post.post_urn and by_urn.pop(post.post_urn, None) is not None:
                        pf.remove_images(entry_id(post.post_urn))
                    decisions.append((post.id, None, None))
                    result.removed.append(post.id)
                elif post.visibility != "PUBLIC" or not post.post_urn:
                    decisions.append((post.id, None, "Only posts visible to Anyone can be shown on your portfolio."))
                    result.skipped.append(post.id)
                else:
                    by_urn[post.post_urn] = pf.build_entry(post)
                    decisions.append((post.id, "added", None))
                    result.added.append(post.id)
            if result.added or result.removed:
                pf.save(list(by_urn.values()))
                parts = []
                if result.added:
                    parts.append(f"add {_plural(len(result.added), 'LinkedIn update')}")
                if result.removed:
                    parts.append(f"remove {_plural(len(result.removed), 'LinkedIn update')}")
                result.committed = pf.commit(f"Portfolio: {' and '.join(parts)}")
            for post_id, state, error in decisions:
                store.set_portfolio(post_id, state, error)

        do_push = cfg.portfolio_auto_push if push is None else push
        result.unpushed = pf.unpushed()
        if do_push and result.unpushed:
            pf.push()
            result.pushed = True
            result.unpushed = 0
        return result


def remove_now(cfg: Config, post_urn: str) -> bool:
    """Take one update off the portfolio immediately (used when a post is deleted from
    LinkedIn and its database row goes away). Commits; the next sync pushes."""
    if cfg.portfolio_dir is None:
        return False
    with _lock:
        pf = Portfolio.from_config(cfg)
        pf.check()
        entries = pf.load()
        kept = [e for e in entries if e.get("urn") != post_urn]
        if len(kept) == len(entries):
            return False
        pf.remove_images(entry_id(post_urn))
        pf.save(kept)
        return pf.commit("Portfolio: remove a deleted LinkedIn update")
