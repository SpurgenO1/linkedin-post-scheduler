import dataclasses
import json
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from linkedin_scheduler import portfolio
from linkedin_scheduler.portfolio import ENTRIES_JS, ENTRIES_JSON, IMAGES_DIR, PortfolioError
from linkedin_scheduler.storage import Store
from linkedin_scheduler.timeutil import utc_now

from .helpers import make_config

NOREPLY = "12345+tester@users.noreply.github.com"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class PortfolioSyncTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        # A bare repo stands in for GitHub; "site" is the local portfolio clone.
        self.remote = self.tmp / "remote.git"
        git(self.tmp, "init", "--bare", "-b", "main", str(self.remote))
        self.site = self.tmp / "site"
        git(self.tmp, "clone", "-q", str(self.remote), str(self.site))
        git(self.site, "config", "user.name", "Site Owner")
        git(self.site, "config", "user.email", "owner@example.com")
        git(self.site, "config", "core.autocrlf", "false")
        (self.site / "index.html").write_text("<h1>hi</h1>\n", encoding="utf-8")
        git(self.site, "add", "index.html")
        git(self.site, "commit", "-q", "-m", "init")
        git(self.site, "push", "-q", "-u", "origin", "main")

        self.cfg = dataclasses.replace(
            make_config(self.tmp), portfolio_dir=self.site,
            portfolio_commit_name="tester", portfolio_commit_email=NOREPLY)
        self.store = Store(self.cfg.db_path)

    def tearDown(self):
        self.store.close()
        self._tmp.cleanup()

    def published(self, text="Got certified!", visibility="PUBLIC", image=False, want=True, urn="urn:li:share:111"):
        image_path = None
        if image:
            image_path = self.tmp / f"img-{urn[-3:]}.png"
            image_path.write_bytes(b"\x89PNG fake")
        pid = self.store.add_post(text, utc_now() - timedelta(minutes=1), visibility,
                                  str(image_path) if image_path else None, "alt text" if image else None,
                                  portfolio=want)
        self.store.claim(pid)
        self.store.mark_published(pid, 1, urn)
        return pid

    def entries(self):
        return json.loads((self.site / ENTRIES_JSON).read_text(encoding="utf-8"))["updates"]

    def remote_log(self):
        return git(self.remote, "log", "--format=%an <%ae>|%s", "main").splitlines()

    # --- adding --------------------------------------------------------------

    def test_published_post_is_added_committed_and_pushed(self):
        pid = self.published(image=True)
        result = portfolio.sync(self.cfg, self.store)

        self.assertEqual((result.added, result.committed, result.pushed, result.unpushed), ([pid], True, True, 0))
        [entry] = self.entries()
        self.assertEqual(entry["urn"], "urn:li:share:111")
        self.assertEqual(entry["url"], "https://www.linkedin.com/feed/update/urn:li:share:111/")
        self.assertEqual(entry["text"], "Got certified!")
        self.assertEqual(entry["image"], f"{IMAGES_DIR}/111.png")
        self.assertEqual(entry["alt"], "alt text")
        self.assertEqual((self.site / entry["image"]).read_bytes(), b"\x89PNG fake")
        js = (self.site / ENTRIES_JS).read_text(encoding="utf-8")
        self.assertTrue(js.splitlines()[1].startswith("window.LINKEDIN_UPDATES = "))
        self.assertEqual(json.loads(js.splitlines()[1][len("window.LINKEDIN_UPDATES = "):-1])["updates"][0]["urn"],
                         "urn:li:share:111")
        self.assertEqual(self.store.get_post(pid).portfolio, "added")
        self.assertEqual(self.remote_log()[0], f"tester <{NOREPLY}>|Portfolio: add 1 LinkedIn update")

    def test_all_images_copied_in_order(self):
        from linkedin_scheduler.storage import PostImage
        paths = []
        for i in range(3):
            p = self.tmp / f"m{i}.png"
            p.write_bytes(f"img{i}".encode())
            paths.append(PostImage(str(p), f"alt {i}"))
        pid = self.store.add_post("three pics", utc_now() - timedelta(minutes=1), "PUBLIC", images=paths, portfolio=True)
        self.store.claim(pid)
        self.store.mark_published(pid, 1, "urn:li:share:333")
        portfolio.sync(self.cfg, self.store)

        [entry] = self.entries()
        self.assertEqual([i["src"] for i in entry["images"]],
                         [f"{IMAGES_DIR}/333.png", f"{IMAGES_DIR}/333-2.png", f"{IMAGES_DIR}/333-3.png"])
        self.assertEqual([i["alt"] for i in entry["images"]], ["alt 0", "alt 1", "alt 2"])
        self.assertEqual(entry["image"], f"{IMAGES_DIR}/333.png")  # first image kept for older pages
        self.assertEqual((self.site / IMAGES_DIR / "333-3.png").read_bytes(), b"img2")

        self.store.set_portfolio(pid, "remove")
        portfolio.sync(self.cfg, self.store)
        self.assertEqual(sorted(p.name for p in (self.site / IMAGES_DIR).iterdir()), [".gitkeep"])

    def test_only_owned_paths_are_committed(self):
        (self.site / "index.html").write_text("<h1>work in progress</h1>\n", encoding="utf-8")
        git(self.site, "add", "index.html")  # the owner's own staged change
        (self.site / "notes.txt").write_text("untracked", encoding="utf-8")
        self.published()
        portfolio.sync(self.cfg, self.store)

        changed = git(self.site, "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertTrue(all(p.startswith(("data/", "assets/")) for p in changed), changed)
        status = git(self.site, "status", "--porcelain")
        self.assertIn("M  index.html", status)  # still staged, untouched
        self.assertIn("?? notes.txt", status)

    def test_queued_post_waits_until_published(self):
        self.store.add_post("later", utc_now() + timedelta(hours=1), "PUBLIC", portfolio=True)
        result = portfolio.sync(self.cfg, self.store)
        self.assertEqual((result.added, result.committed), ([], False))
        self.assertFalse((self.site / ENTRIES_JSON).exists())

    def test_unticked_post_is_ignored(self):
        self.published(want=False)
        self.assertEqual(portfolio.sync(self.cfg, self.store).added, [])

    def test_connections_only_post_is_never_shown(self):
        pid = self.published(visibility="CONNECTIONS")
        result = portfolio.sync(self.cfg, self.store)
        self.assertEqual((result.skipped, result.committed), ([pid], False))
        post = self.store.get_post(pid)
        self.assertIsNone(post.portfolio)
        self.assertIn("Anyone", post.portfolio_error)

    def test_newest_first(self):
        self.published("older", urn="urn:li:share:100")
        portfolio.sync(self.cfg, self.store)
        pid = self.published("newer", urn="urn:li:share:200")
        self.store.conn.execute("UPDATE posts SET published_at = '2099-01-01T00:00:00Z' WHERE id = ?", (pid,))
        portfolio.sync(self.cfg, self.store)
        self.assertEqual([e["text"] for e in self.entries()], ["newer", "older"])

    # --- removing ------------------------------------------------------------

    def test_remove_takes_entry_and_image_off(self):
        pid = self.published(image=True)
        portfolio.sync(self.cfg, self.store)
        self.store.set_portfolio(pid, "remove")
        result = portfolio.sync(self.cfg, self.store)
        self.assertEqual(result.removed, [pid])
        self.assertEqual(self.entries(), [])
        self.assertFalse((self.site / IMAGES_DIR / "111.png").exists())
        self.assertIsNone(self.store.get_post(pid).portfolio)
        self.assertIn("remove 1 LinkedIn update", self.remote_log()[0])

    def test_remove_now(self):
        self.published(image=True)
        portfolio.sync(self.cfg, self.store)
        self.assertTrue(portfolio.remove_now(self.cfg, "urn:li:share:111"))
        self.assertEqual(self.entries(), [])
        self.assertFalse(portfolio.remove_now(self.cfg, "urn:li:share:111"))

    # --- pushing & errors ----------------------------------------------------

    def test_auto_push_off_commits_only(self):
        cfg = dataclasses.replace(self.cfg, portfolio_auto_push=False)
        self.published()
        result = portfolio.sync(cfg, self.store)
        self.assertEqual((result.committed, result.pushed, result.unpushed), (True, False, 1))
        self.assertEqual(len(self.remote_log()), 1)  # only the initial commit on "GitHub"

    def test_failed_push_is_retried_next_time(self):
        self.published()
        git(self.site, "remote", "set-url", "origin", str(self.tmp / "missing.git"))
        with self.assertRaises(PortfolioError):
            portfolio.sync(self.cfg, self.store)
        git(self.site, "remote", "set-url", "origin", str(self.remote))
        result = portfolio.sync(self.cfg, self.store)
        self.assertEqual((result.added, result.pushed), ([], True))  # already committed, now pushed
        self.assertEqual(len(self.remote_log()), 2)

    def test_not_a_git_repo(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        cfg = dataclasses.replace(self.cfg, portfolio_dir=plain)
        self.published()
        with self.assertRaisesRegex(PortfolioError, "isn't a git repository"):
            portfolio.sync(cfg, self.store)

    def test_not_configured(self):
        cfg = dataclasses.replace(self.cfg, portfolio_dir=None)
        self.assertIsNone(portfolio.sync(cfg, self.store))


if __name__ == "__main__":
    unittest.main()
