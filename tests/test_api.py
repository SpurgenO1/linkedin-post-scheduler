import tempfile
import unittest
from pathlib import Path

import requests

from linkedin_scheduler.api import APIError, LinkedInClient, NetworkError, build_post_body
from linkedin_scheduler.config import IMAGES_INIT_URL, POSTS_URL, USERINFO_URL

from .helpers import RecordingSession, make_response

AUTHOR = "urn:li:person:abc123"


class BuildPostBodyTests(unittest.TestCase):
    def test_text_post_shape(self):
        self.assertEqual(
            build_post_body(AUTHOR, "Hello (world) #1", "PUBLIC"),
            {
                "author": AUTHOR,
                "commentary": "Hello \\(world\\) \\#1",
                "visibility": "PUBLIC",
                "distribution": {
                    "feedDistribution": "MAIN_FEED",
                    "targetEntities": [],
                    "thirdPartyDistributionChannels": [],
                },
                "lifecycleState": "PUBLISHED",
                "isReshareDisabledByAuthor": False,
            },
        )

    def test_image_post_has_media_with_alt_text(self):
        body = build_post_body(AUTHOR, "pic", "CONNECTIONS", "urn:li:image:C1", "A (cat)")
        self.assertEqual(body["visibility"], "CONNECTIONS")
        # altText is a plain string field, not little text: left unescaped.
        self.assertEqual(body["content"], {"media": {"id": "urn:li:image:C1", "altText": "A (cat)"}})

    def test_two_or_more_images_use_multi_image(self):
        body = build_post_body(AUTHOR, "pics", "PUBLIC",
                               images=[("urn:li:image:A", "first"), ("urn:li:image:B", None), ("urn:li:image:C", "third")])
        self.assertEqual(body["content"], {"multiImage": {"images": [
            {"id": "urn:li:image:A", "altText": "first"},
            {"id": "urn:li:image:B"},
            {"id": "urn:li:image:C", "altText": "third"},
        ]}})

    def test_single_image_in_list_uses_media(self):
        body = build_post_body(AUTHOR, "pic", "PUBLIC", images=[("urn:li:image:A", "only")])
        self.assertEqual(body["content"], {"media": {"id": "urn:li:image:A", "altText": "only"}})

    def test_empty_image_list_has_no_content(self):
        self.assertNotIn("content", build_post_body(AUTHOR, "text", "PUBLIC", images=[]))

    def test_no_scheduling_field(self):
        body = build_post_body(AUTHOR, "x", "PUBLIC")
        self.assertFalse(any("schedul" in k.lower() for k in body))


class CreatePostTests(unittest.TestCase):
    def test_returns_urn_from_header_and_never_parses_empty_body(self):
        session = RecordingSession(make_response(201, b"", {"x-restli-id": "urn:li:share:7000"}))
        client = LinkedInClient("TOKEN", "202509", session=session)

        self.assertEqual(client.create_post(AUTHOR, "hi", "PUBLIC"), "urn:li:share:7000")

        call = session.calls[0]
        self.assertEqual((call["method"], call["url"]), ("POST", POSTS_URL))
        self.assertEqual(call["headers"]["Authorization"], "Bearer TOKEN")
        self.assertEqual(call["headers"]["LinkedIn-Version"], "202509")
        self.assertEqual(call["headers"]["X-Restli-Protocol-Version"], "2.0.0")
        self.assertEqual(call["json"]["commentary"], "hi")

    def test_header_lookup_is_case_insensitive(self):
        session = RecordingSession(make_response(201, b"", {"X-RestLi-Id": "urn:li:ugcPost:9"}))
        self.assertEqual(LinkedInClient("t", "202509", session=session).create_post(AUTHOR, "x", "PUBLIC"),
                         "urn:li:ugcPost:9")

    def test_success_without_id_is_permanent_error(self):
        session = RecordingSession(make_response(201, b""))
        with self.assertRaises(APIError) as ctx:
            LinkedInClient("t", "202509", session=session).create_post(AUTHOR, "x", "PUBLIC")
        self.assertFalse(ctx.exception.retryable)

    def test_error_classification(self):
        cases = [(429, True), (500, True), (503, True), (400, False), (401, False), (403, False), (422, False)]
        for status, retryable in cases:
            with self.subTest(status=status):
                session = RecordingSession(make_response(status, '{"message":"nope"}'))
                with self.assertRaises(APIError) as ctx:
                    LinkedInClient("t", "202509", session=session).create_post(AUTHOR, "x", "PUBLIC")
                self.assertEqual(ctx.exception.status, status)
                self.assertEqual(ctx.exception.retryable, retryable)
                self.assertIn("nope", str(ctx.exception))

    def test_retry_after_header_is_captured(self):
        session = RecordingSession(make_response(429, "", {"Retry-After": "120"}))
        with self.assertRaises(APIError) as ctx:
            LinkedInClient("t", "202509", session=session).create_post(AUTHOR, "x", "PUBLIC")
        self.assertEqual(ctx.exception.retry_after, 120)

    def test_transport_failure_becomes_network_error(self):
        session = RecordingSession(requests.ConnectionError("boom"))
        with self.assertRaises(NetworkError):
            LinkedInClient("t", "202509", session=session).create_post(AUTHOR, "x", "PUBLIC")


class UploadImageTests(unittest.TestCase):
    def test_initialize_then_put_raw_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "a.png"
            img.write_bytes(b"\x89PNG fake bytes")
            session = RecordingSession(
                make_response(200, {"value": {"uploadUrl": "https://upload.example/abc",
                                              "image": "urn:li:image:C4E"}}),
                make_response(201, b""),
            )
            urn = LinkedInClient("TOKEN", "202509", session=session).upload_image(AUTHOR, img)

        self.assertEqual(urn, "urn:li:image:C4E")
        init, put = session.calls
        self.assertEqual((init["method"], init["url"]), ("POST", IMAGES_INIT_URL))
        self.assertEqual(init["json"], {"initializeUploadRequest": {"owner": AUTHOR}})
        self.assertEqual(init["headers"]["LinkedIn-Version"], "202509")
        self.assertEqual((put["method"], put["url"]), ("PUT", "https://upload.example/abc"))
        self.assertEqual(put["data"], b"\x89PNG fake bytes")
        self.assertEqual(put["headers"]["Authorization"], "Bearer TOKEN")


class UserinfoTests(unittest.TestCase):
    def test_userinfo(self):
        session = RecordingSession(make_response(200, {"sub": "abc123", "name": "Ada"}))
        info = LinkedInClient("TOKEN", "202509", session=session).userinfo()
        self.assertEqual(info["sub"], "abc123")
        self.assertEqual(session.calls[0]["url"], USERINFO_URL)
        self.assertEqual(session.calls[0]["headers"], {"Authorization": "Bearer TOKEN"})


if __name__ == "__main__":
    unittest.main()
