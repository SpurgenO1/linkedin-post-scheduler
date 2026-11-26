import tempfile
import unittest
from datetime import timedelta
from unittest import mock
from pathlib import Path

from linkedin_scheduler.api import APIError, NetworkError
from linkedin_scheduler.auth import AuthError
from linkedin_scheduler.config import MAX_ATTEMPTS, ConfigError
from linkedin_scheduler.storage import Store, TokenRecord
from linkedin_scheduler.timeutil import utc_now
from linkedin_scheduler.worker import BASE_BACKOFF_SECONDS, retry_delay, run_due

from .helpers import RecordingSession, make_config, make_response

AUTHOR = "urn:li:person:abc"


class FakeClient:
    """Scripted publisher: each create_post call pops the next outcome (URN string or exception)."""

    def __init__(self, outcomes, image_urn="urn:li:image:IMG"):
        self.outcomes = list(outcomes)
        self.image_urn = image_urn
        self.create_calls = []
        self.upload_calls = []

    def upload_image(self, owner_urn, path):
        self.upload_calls.append((owner_urn, Path(path)))
        if len(self.upload_calls) == 1:
            return self.image_urn
        return f"{self.image_urn}-{len(self.upload_calls)}"

    def create_post(self, author_urn, text, visibility, image_urn=None, alt_text=None, images=None):
        images = images if images is not None else ([(image_urn, alt_text)] if image_urn else [])
        self.create_calls.append(dict(author=author_urn, text=text, visibility=visibility, images=images,
                                      image_urn=images[0][0] if images else None,
                                      alt_text=images[0][1] if images else None))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class Clock:
    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now


class RunDueTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = make_config(self.tmp)
        self.store = Store(self.cfg.db_path)
        self.clock = Clock(utc_now().replace(microsecond=0))
        self.token = TokenRecord("TOKEN", self.clock.now + timedelta(days=30), author_urn=AUTHOR)
        self.token_calls = 0

    def tearDown(self):
        self.store.close()
        self._tmp.cleanup()

    def provide_token(self):
        self.token_calls += 1
        return self.token

    def run_once(self, client, token_provider=None):
        return run_due(self.cfg, self.store, token_provider=token_provider or self.provide_token,
                       client_factory=lambda tok: client, clock=self.clock)

    def add_due(self, text="hello", **kw):
        return self.store.add_post(text, self.clock.now - timedelta(seconds=1), kw.pop("visibility", "PUBLIC"), **kw)

    # --- happy path --------------------------------------------------------

    def test_publishes_due_post_and_records_urn(self):
        pid = self.add_due("hello (world)", visibility="CONNECTIONS")
        client = FakeClient(["urn:li:share:1"])
        summary = self.run_once(client)

        post = self.store.get_post(pid)
        self.assertEqual((post.status, post.post_urn, post.attempts), ("published", "urn:li:share:1", 1))
        self.assertEqual(summary.published, [(pid, "urn:li:share:1")])
        self.assertEqual(client.create_calls[0]["author"], AUTHOR)
        self.assertEqual(client.create_calls[0]["visibility"], "CONNECTIONS")
        self.assertEqual(client.create_calls[0]["text"], "hello (world)")  # escaping happens in the client

    def test_future_posts_untouched_and_no_token_needed(self):
        pid = self.store.add_post("later", self.clock.now + timedelta(hours=1), "PUBLIC")
        client = FakeClient([])
        self.assertTrue(self.run_once(client).nothing_happened)
        self.assertEqual(self.store.get_post(pid).status, "queued")
        self.assertEqual(self.token_calls, 0)

    def test_cancelled_posts_are_not_published(self):
        pid = self.add_due()
        self.store.cancel(pid)
        client = FakeClient([])
        self.run_once(client)
        self.assertEqual(client.create_calls, [])

    # --- retries -----------------------------------------------------------

    def test_429_requeues_with_retry_after_and_records_error(self):
        pid = self.add_due()
        summary = self.run_once(FakeClient([APIError(429, "throttled", retry_after=120)]))

        post = self.store.get_post(pid)
        self.assertEqual((post.status, post.attempts), ("queued", 1))
        self.assertEqual(post.next_attempt_at, self.clock.now + timedelta(seconds=120))
        self.assertIn("429", post.last_error)
        self.assertEqual(len(summary.retrying), 1)

    def test_not_retried_before_backoff_expires(self):
        pid = self.add_due()
        self.run_once(FakeClient([APIError(503, "down")]))
        client = FakeClient(["urn:li:share:2"])
        self.run_once(client)  # same instant: still backing off
        self.assertEqual(client.create_calls, [])

        self.clock.now += timedelta(seconds=BASE_BACKOFF_SECONDS)
        self.run_once(client)
        self.assertEqual(self.store.get_post(pid).status, "published")
        self.assertEqual(self.store.get_post(pid).attempts, 2)

    def test_gives_up_after_max_attempts(self):
        pid = self.add_due()
        client = FakeClient([APIError(500, f"boom {i}") for i in range(MAX_ATTEMPTS + 2)])
        for _ in range(MAX_ATTEMPTS + 2):
            self.run_once(client)
            self.clock.now += timedelta(hours=2)

        post = self.store.get_post(pid)
        self.assertEqual(len(client.create_calls), MAX_ATTEMPTS)
        self.assertEqual((post.status, post.attempts), ("failed", MAX_ATTEMPTS))
        self.assertIn(f"boom {MAX_ATTEMPTS - 1}", post.last_error)
        self.assertIn("gave up", post.last_error)

    def test_backoff_doubles_and_caps(self):
        self.assertEqual(retry_delay(1, None), timedelta(seconds=60))
        self.assertEqual(retry_delay(2, None), timedelta(seconds=120))
        self.assertEqual(retry_delay(4, None), timedelta(seconds=480))
        self.assertEqual(retry_delay(20, None), timedelta(seconds=3600))
        self.assertEqual(retry_delay(1, 999999), timedelta(seconds=3600))

    # --- permanent failures ------------------------------------------------

    def test_4xx_fails_immediately(self):
        pid = self.add_due()
        client = FakeClient([APIError(422, "commentary invalid")])
        summary = self.run_once(client)
        post = self.store.get_post(pid)
        self.assertEqual((post.status, post.attempts), ("failed", 1))
        self.assertIn("422", post.last_error)
        self.assertEqual(summary.failed[0][0], pid)
        self.clock.now += timedelta(days=1)
        self.run_once(client)
        self.assertEqual(len(client.create_calls), 1)

    def test_network_error_fails_without_retry(self):
        pid = self.add_due()
        self.run_once(FakeClient([NetworkError("reset")]))
        post = self.store.get_post(pid)
        self.assertEqual(post.status, "failed")
        self.assertIn("check your feed", post.last_error)

    def test_missing_image_file_fails(self):
        pid = self.add_due(image_path=str(self.tmp / "gone.png"))
        client = FakeClient([])
        self.run_once(client)
        self.assertEqual(self.store.get_post(pid).status, "failed")
        self.assertIn("not found", self.store.get_post(pid).last_error)
        self.assertEqual(client.create_calls, [])

    # --- auth --------------------------------------------------------------

    def test_401_keeps_post_queued_without_spending_attempt(self):
        pid = self.add_due()
        with self.assertRaisesRegex(AuthError, "login"):
            self.run_once(FakeClient([APIError(401, "revoked")]))
        post = self.store.get_post(pid)
        self.assertEqual((post.status, post.attempts), ("queued", 0))

    def test_426_retired_version_stops_run_and_keeps_queue(self):
        first = self.add_due("a")
        second = self.add_due("b")
        client = FakeClient([APIError(426, '{"code":"NONEXISTENT_VERSION"}'), "urn:never"])
        with self.assertRaisesRegex(ConfigError, "LINKEDIN_API_VERSION"):
            self.run_once(client)
        self.assertEqual(len(client.create_calls), 1)  # stopped; didn't burn the next post
        for pid in (first, second):
            post = self.store.get_post(pid)
            self.assertEqual((post.status, post.attempts), ("queued", 0))

    def test_expired_token_means_no_api_call(self):
        pid = self.add_due()
        client = FakeClient(["urn:li:share:should-not-happen"])

        def expired():
            raise AuthError("Access token expired. Re-run: linkedin-scheduler login")

        with self.assertRaises(AuthError):
            self.run_once(client, token_provider=expired)
        self.assertEqual(client.create_calls, [])
        self.assertEqual(self.store.get_post(pid).status, "queued")

    def test_token_checked_before_every_post(self):
        self.add_due("a")
        self.add_due("b")
        self.run_once(FakeClient(["urn:1", "urn:2"]))
        self.assertEqual(self.token_calls, 2)

    # --- images ------------------------------------------------------------

    def test_image_uploaded_once_and_reused_on_retry(self):
        img = self.tmp / "pic.png"
        img.write_bytes(b"png")
        pid = self.add_due(image_path=str(img), alt_text="a picture")
        client = FakeClient([APIError(502, "bad gateway"), "urn:li:share:3"])

        self.run_once(client)
        self.clock.now += timedelta(hours=1)
        self.run_once(client)

        self.assertEqual(len(client.upload_calls), 1)
        self.assertEqual(client.upload_calls[0], (AUTHOR, img))
        for call in client.create_calls:
            self.assertEqual((call["image_urn"], call["alt_text"]), ("urn:li:image:IMG", "a picture"))
        self.assertEqual(self.store.get_post(pid).status, "published")


class MultiImageTests(RunDueTests):
    """Several images: all uploaded in order, each once, then one post referencing them all."""

    def images(self, n):
        from linkedin_scheduler.storage import PostImage
        result = []
        for i in range(n):
            path = self.tmp / f"pic{i}.png"
            path.write_bytes(b"png")
            result.append(PostImage(str(path), f"alt {i}"))
        return result

    def test_three_images_uploaded_in_order_and_posted_together(self):
        pid = self.store.add_post("three", self.clock.now - timedelta(seconds=1), "PUBLIC", images=self.images(3))
        client = FakeClient(["urn:li:share:9"])
        self.run_once(client)

        self.assertEqual([p.name for _, p in client.upload_calls], ["pic0.png", "pic1.png", "pic2.png"])
        self.assertEqual(client.create_calls[0]["images"], [
            ("urn:li:image:IMG", "alt 0"), ("urn:li:image:IMG-2", "alt 1"), ("urn:li:image:IMG-3", "alt 2")])
        self.assertEqual(self.store.get_post(pid).status, "published")

    def test_retry_reuses_every_uploaded_image(self):
        pid = self.store.add_post("two", self.clock.now - timedelta(seconds=1), "PUBLIC", images=self.images(2))
        client = FakeClient([APIError(503, "down"), "urn:li:share:10"])
        self.run_once(client)
        self.clock.now += timedelta(hours=1)
        self.run_once(client)
        self.assertEqual(len(client.upload_calls), 2)  # not 4
        self.assertEqual(client.create_calls[0]["images"], client.create_calls[1]["images"])
        self.assertEqual(self.store.get_post(pid).status, "published")

    def test_missing_second_image_fails_before_any_upload(self):
        imgs = self.images(2)
        Path(imgs[1].path).unlink()
        pid = self.store.add_post("x", self.clock.now - timedelta(seconds=1), "PUBLIC", images=imgs)
        client = FakeClient([])
        self.run_once(client)
        self.assertEqual(client.upload_calls, [])
        self.assertEqual(self.store.get_post(pid).status, "failed")


class EndToEndWiringTests(unittest.TestCase):
    """run_due with the real token check and real LinkedInClient; only HTTP is faked."""

    def test_image_post_full_http_sequence(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cfg = make_config(tmp)
            store = Store(cfg.db_path)
            try:
                now = utc_now()
                store.save_token(TokenRecord("LIVE", now + timedelta(days=59), author_urn=AUTHOR, name="Ada"))
                img = tmp / "pic.jpg"
                img.write_bytes(b"\xff\xd8 jpeg")
                pid = store.add_post("Big news (really) #1", now - timedelta(seconds=1), "PUBLIC",
                                     str(img), "Team photo")
                session = RecordingSession(
                    make_response(200, {"value": {"uploadUrl": "https://up.example/x", "image": "urn:li:image:Z"}}),
                    make_response(201, b""),
                    make_response(201, b"", {"x-restli-id": "urn:li:share:42"}),
                )
                with mock.patch("linkedin_scheduler.api.requests.Session", return_value=session):
                    summary = run_due(cfg, store)

                self.assertEqual(summary.published, [(pid, "urn:li:share:42")])
                self.assertEqual(store.get_post(pid).post_urn, "urn:li:share:42")
                init, put, create = session.calls
                self.assertIn("initializeUpload", init["url"])
                self.assertEqual(put["data"], b"\xff\xd8 jpeg")
                self.assertEqual(create["headers"]["Authorization"], "Bearer LIVE")
                self.assertEqual(create["json"]["author"], AUTHOR)
                self.assertEqual(create["json"]["commentary"], "Big news \\(really\\) \\#1")
                self.assertEqual(create["json"]["content"],
                                 {"media": {"id": "urn:li:image:Z", "altText": "Team photo"}})
            finally:
                store.close()

    def test_expired_token_blocks_all_http(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(Path(tmp))
            store = Store(cfg.db_path)
            try:
                now = utc_now()
                store.save_token(TokenRecord("STALE", now - timedelta(minutes=1), author_urn=AUTHOR))
                pid = store.add_post("x", now - timedelta(seconds=1), "PUBLIC")
                session = RecordingSession()
                with mock.patch("linkedin_scheduler.api.requests.Session", return_value=session), \
                        mock.patch("linkedin_scheduler.auth.requests.post") as token_post:
                    with self.assertRaisesRegex(AuthError, "login"):
                        run_due(cfg, store)
                self.assertEqual(session.calls, [])
                token_post.assert_not_called()
                self.assertEqual(store.get_post(pid).status, "queued")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
