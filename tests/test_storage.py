import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from linkedin_scheduler.storage import Store, TokenRecord
from linkedin_scheduler.timeutil import to_db, utc_now


class StoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self._tmp.name) / "s.db")
        self.now = utc_now().replace(microsecond=0)

    def tearDown(self):
        self.store.close()
        self._tmp.cleanup()

    def test_add_and_get_roundtrip(self):
        pid = self.store.add_post("hi", self.now, "CONNECTIONS", "/x.png", "alt")
        post = self.store.get_post(pid)
        self.assertEqual((post.text, post.visibility, post.status), ("hi", "CONNECTIONS", "queued"))
        self.assertEqual((post.image_path, post.alt_text, post.attempts), ("/x.png", "alt", 0))
        self.assertEqual(post.publish_at, self.now)

    def test_due_posts_respects_publish_at_and_next_attempt(self):
        past = self.store.add_post("past", self.now - timedelta(minutes=1), "PUBLIC")
        future = self.store.add_post("future", self.now + timedelta(minutes=1), "PUBLIC")
        backing_off = self.store.add_post("backoff", self.now - timedelta(minutes=5), "PUBLIC")
        self.store.claim(backing_off)
        self.store.mark_retry(backing_off, 1, self.now + timedelta(minutes=1), "HTTP 503")

        self.assertEqual([p.id for p in self.store.due_posts(self.now)], [past])
        later = self.now + timedelta(minutes=2)
        self.assertEqual([p.id for p in self.store.due_posts(later)], [backing_off, past, future])

    def test_claim_is_exclusive(self):
        pid = self.store.add_post("x", self.now, "PUBLIC")
        self.assertTrue(self.store.claim(pid))
        self.assertFalse(self.store.claim(pid))
        self.assertEqual(self.store.due_posts(self.now), [])

    def test_cancel_only_queued(self):
        pid = self.store.add_post("x", self.now, "PUBLIC")
        self.assertTrue(self.store.cancel(pid))
        self.assertEqual(self.store.get_post(pid).status, "cancelled")
        self.assertFalse(self.store.cancel(pid))

        pid2 = self.store.add_post("y", self.now, "PUBLIC")
        self.store.claim(pid2)
        self.store.mark_published(pid2, 1, "urn:li:share:1")
        self.assertFalse(self.store.cancel(pid2))

    def test_status_filter(self):
        a = self.store.add_post("a", self.now, "PUBLIC")
        self.store.add_post("b", self.now, "PUBLIC")
        self.store.cancel(a)
        self.assertEqual([p.text for p in self.store.list_posts("queued")], ["b"])
        self.assertEqual([p.text for p in self.store.list_posts("cancelled")], ["a"])

    def test_stale_publishing_is_failed_not_retried(self):
        pid = self.store.add_post("x", self.now, "PUBLIC")
        self.store.claim(pid)
        self.store.conn.execute(
            "UPDATE posts SET updated_at = ? WHERE id = ?", (to_db(self.now - timedelta(hours=1)), pid)
        )
        self.assertEqual(self.store.fail_stale_publishing(self.now - timedelta(minutes=15)), [pid])
        post = self.store.get_post(pid)
        self.assertEqual(post.status, "failed")
        self.assertIn("Check your LinkedIn feed", post.last_error)

    def test_token_roundtrip_and_replace(self):
        self.assertIsNone(self.store.load_token())
        rec = TokenRecord("tok", self.now, None, None, "openid profile w_member_social", "urn:li:person:abc", "Ada")
        self.store.save_token(rec)
        self.assertEqual(self.store.load_token(), rec)
        rec2 = TokenRecord("tok2", self.now + timedelta(days=60), "r", self.now + timedelta(days=365))
        self.store.save_token(rec2)
        self.assertEqual(self.store.load_token(), rec2)


if __name__ == "__main__":
    unittest.main()
