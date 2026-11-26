import io
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from linkedin_scheduler.storage import Store, TokenRecord
from linkedin_scheduler.timeutil import to_db, utc_now
from linkedin_scheduler.web import BackgroundPublisher, create_app

from .helpers import make_config

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PDF = b"%PDF-1.7 certificate"


def local_in(hours: float) -> str:
    """A datetime-local style string (naive local time), like the browser sends."""
    return (utc_now() + timedelta(hours=hours)).astimezone().strftime("%Y-%m-%dT%H:%M")


class WebAppTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = make_config(self.tmp)
        self.app = create_app(self.cfg)
        self.client = self.app.test_client()
        self.token = self.app.config["CSRF_TOKEN"]
        self.uploads = self.tmp / "uploads"

    def tearDown(self):
        self._tmp.cleanup()

    def store(self):
        return Store(self.cfg.db_path)

    def send(self, method, url, data=None, **kw):
        headers = kw.pop("headers", {"X-CSRF-Token": self.token})
        return self.client.open(url, method=method, data=data, headers=headers,
                                content_type="multipart/form-data" if data else None, **kw)

    def create(self, text="Hello", when=None, **extra):
        data = {"text": text, "when": when or local_in(2), "visibility": "PUBLIC", **extra}
        return self.send("POST", "/api/posts", data)


class SecurityTests(WebAppTestBase):
    def test_index_embeds_csrf_token(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(self.token, resp.get_data(as_text=True))

    def test_write_without_csrf_token_is_refused(self):
        resp = self.send("POST", "/api/posts", {"text": "x", "when": "now"}, headers={})
        self.assertEqual(resp.status_code, 403)
        with _Closing(self.store()) as s:
            self.assertEqual(s.list_posts(), [])

    def test_wrong_csrf_token_is_refused(self):
        resp = self.send("POST", "/api/posts", {"text": "x", "when": "now"}, headers={"X-CSRF-Token": "guess"})
        self.assertEqual(resp.status_code, 403)

    def test_foreign_host_is_refused(self):
        resp = self.client.get("/api/posts", headers={"Host": "evil.example:8765"})
        self.assertEqual(resp.status_code, 403)


class _Closing:
    def __init__(self, store):
        self.store = store

    def __enter__(self):
        return self.store

    def __exit__(self, *exc):
        self.store.close()


class CreatePostTests(WebAppTestBase):
    def test_text_post_is_queued_in_local_time(self):
        when = local_in(3)
        resp = self.create("Hi there", when=when, visibility="CONNECTIONS")
        self.assertEqual(resp.status_code, 201, resp.get_json())
        post = resp.get_json()["post"]
        self.assertEqual((post["status"], post["visibility"], post["text"]), ("queued", "CONNECTIONS", "Hi there"))
        with _Closing(self.store()) as s:
            stored = s.get_post(post["id"])
        self.assertEqual(stored.publish_at.astimezone().strftime("%Y-%m-%dT%H:%M"), when)

    def test_now_is_due_immediately(self):
        resp = self.create("Right now", when="now")
        self.assertEqual(resp.status_code, 201)
        with _Closing(self.store()) as s:
            self.assertEqual([p.text for p in s.due_posts(utc_now() + timedelta(seconds=1))], ["Right now"])

    def test_crlf_normalised_and_text_trimmed(self):
        self.create('  Line "one"\r\n\r\nLine two  ')
        with _Closing(self.store()) as s:
            self.assertEqual(s.list_posts()[0].text, 'Line "one"\n\nLine two')

    def test_png_upload_is_stored_and_served(self):
        resp = self.create("Cert", image=(io.BytesIO(PNG), "certificate.png"), alt_text="My certificate")
        self.assertEqual(resp.status_code, 201, resp.get_json())
        post = resp.get_json()["post"]
        self.assertEqual(post["alt_text"], "My certificate")
        files = list(self.uploads.iterdir())
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].suffix, ".png")
        img = self.client.get(post["image_url"])
        self.assertEqual(img.status_code, 200)
        self.assertEqual(img.data, PNG)

    def test_type_detected_from_content_not_name(self):
        resp = self.create("Cert", image=(io.BytesIO(JPG), "looks-like.png"))
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(next(self.uploads.iterdir()).suffix, ".jpg")

    def test_pdf_rejected_with_screenshot_tip(self):
        resp = self.create("Cert", image=(io.BytesIO(PDF), "certificate.pdf"))
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Win + Shift + S", resp.get_json()["error"])
        with _Closing(self.store()) as s:
            self.assertEqual(s.list_posts(), [])

    def test_alt_text_dropped_without_image(self):
        self.create("No pic", alt_text="orphan")
        with _Closing(self.store()) as s:
            self.assertIsNone(s.list_posts()[0].alt_text)

    def test_validation_errors(self):
        cases = [
            ({"text": "a" * 3001}, "3000"),
            ({"text": "   "}, "empty"),
            ({"when": "2020-01-01T09:00"}, "past"),
            ({"when": ""}, "when"),
            ({"visibility": "EVERYONE"}, "Audience"),
        ]
        for override, needle in cases:
            with self.subTest(override=override):
                data = {"text": "ok", "when": local_in(1), "visibility": "PUBLIC", **override}
                resp = self.send("POST", "/api/posts", data)
                self.assertEqual(resp.status_code, 400)
                self.assertIn(needle, resp.get_json()["error"])
        with _Closing(self.store()) as s:
            self.assertEqual(s.list_posts(), [])


class MultiImageWebTests(WebAppTestBase):
    def create_multi(self, slots, files, **extra):
        import json as _json
        data = {"text": "pics", "when": local_in(2), "visibility": "PUBLIC",
                "image_slots": _json.dumps(slots), **extra}
        data["image_files"] = [(io.BytesIO(b), f"f{i}.png") for i, b in enumerate(files)]
        return self.send("POST", "/api/posts", data)

    def test_three_images_in_order_with_alts(self):
        resp = self.create_multi([{"new": 0, "alt": "cert"}, {"new": 1, "alt": "stage"}, {"new": 2}],
                                 [PNG, JPG, PNG])
        self.assertEqual(resp.status_code, 201, resp.get_json())
        post = resp.get_json()["post"]
        self.assertEqual([i["alt"] for i in post["images"]], ["cert", "stage", None])
        self.assertEqual(self.client.get(post["images"][1]["url"]).data, JPG)
        self.assertEqual(len(list(self.uploads.iterdir())), 3)

    def test_too_many_images_rejected(self):
        resp = self.create_multi([{"new": i} for i in range(10)], [PNG] * 10)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(list(self.uploads.glob("*")) if self.uploads.exists() else [], [])

    def test_bad_file_rolls_back_saved_images(self):
        resp = self.create_multi([{"new": 0}, {"new": 1}], [PNG, PDF])
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(list(self.uploads.iterdir()), [])  # the first, valid one was cleaned up too

    def test_edit_reorders_keeps_removes_and_adds(self):
        import json as _json
        post = self.create_multi([{"new": 0, "alt": "a"}, {"new": 1, "alt": "b"}, {"new": 2, "alt": "c"}],
                                 [PNG, JPG, PNG]).get_json()["post"]
        with _Closing(self.store()) as s:
            before = s.get_post(post["id"]).images
            s.set_image_urn(post["id"], "urn:li:image:C", 2)
        # new order: old #2 (keeps its upload), a brand-new image, old #0; old #1 dropped
        data = {"text": "pics", "when": local_in(3), "visibility": "PUBLIC",
                "image_slots": _json.dumps([{"keep": 2, "alt": "c!"}, {"new": 0, "alt": "new"}, {"keep": 0, "alt": "a"}]),
                "image_files": [(io.BytesIO(JPG), "n.jpg")]}
        resp = self.send("PUT", f"/api/posts/{post['id']}", data)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        with _Closing(self.store()) as s:
            after = s.get_post(post["id"]).images
        self.assertEqual([i.alt for i in after], ["c!", "new", "a"])
        self.assertEqual((after[0].path, after[0].urn), (before[2].path, "urn:li:image:C"))
        self.assertEqual(after[2].path, before[0].path)
        self.assertFalse(Path(before[1].path).exists())  # dropped image file deleted
        self.assertEqual(len(list(self.uploads.iterdir())), 3)

    def test_draft_with_images_scheduled_keeps_them(self):
        import json as _json
        data = {"text": "draft", "visibility": "PUBLIC",
                "image_slots": _json.dumps([{"new": 0, "alt": "x"}, {"new": 1, "alt": "y"}]),
                "image_files": [(io.BytesIO(PNG), "a.png"), (io.BytesIO(JPG), "b.jpg")]}
        draft = self.send("POST", "/api/drafts", data).get_json()["draft"]
        self.assertEqual(len(draft["images"]), 2)
        resp = self.send("POST", "/api/posts", {
            "text": "draft", "when": local_in(1), "visibility": "PUBLIC", "draft_id": str(draft["id"]),
            "image_slots": _json.dumps([{"keep": 1, "alt": "y"}, {"keep": 0, "alt": "x"}])})
        self.assertEqual(resp.status_code, 201, resp.get_json())
        self.assertEqual([i["alt"] for i in resp.get_json()["post"]["images"]], ["y", "x"])
        self.assertEqual(len(list(self.uploads.iterdir())), 2)  # same files, now the post's

    def test_remove_post_deletes_all_images(self):
        post = self.create_multi([{"new": 0}, {"new": 1}], [PNG, JPG]).get_json()["post"]
        self.send("POST", f"/api/posts/{post['id']}/cancel")
        self.send("DELETE", f"/api/posts/{post['id']}")
        self.assertEqual(list(self.uploads.iterdir()), [])


class ManagePostTests(WebAppTestBase):
    def test_edit_replaces_image_and_deletes_old_upload(self):
        post = self.create("v1", image=(io.BytesIO(PNG), "a.png")).get_json()["post"]
        old_file = next(self.uploads.iterdir())
        with _Closing(self.store()) as s:
            s.set_image_urn(post["id"], "urn:li:image:OLD")

        resp = self.send("PUT", f"/api/posts/{post['id']}",
                         {"text": "v2", "when": local_in(5), "visibility": "PUBLIC",
                          "alt_text": "new", "image": (io.BytesIO(JPG), "b.jpg")})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertFalse(old_file.exists())
        with _Closing(self.store()) as s:
            p = s.get_post(post["id"])
        self.assertEqual((p.text, p.alt_text, p.image_urn), ("v2", "new", None))
        self.assertTrue(p.image_path.endswith(".jpg"))

    def test_edit_can_remove_image(self):
        post = self.create("pic", image=(io.BytesIO(PNG), "a.png"), alt_text="x").get_json()["post"]
        self.send("PUT", f"/api/posts/{post['id']}",
                  {"text": "pic", "when": local_in(5), "visibility": "PUBLIC", "remove_image": "1"})
        with _Closing(self.store()) as s:
            p = s.get_post(post["id"])
        self.assertEqual((p.image_path, p.alt_text), (None, None))
        self.assertEqual(list(self.uploads.iterdir()), [])

    def test_edit_keeps_image_when_untouched(self):
        post = self.create("pic", image=(io.BytesIO(PNG), "a.png")).get_json()["post"]
        self.send("PUT", f"/api/posts/{post['id']}",
                  {"text": "edited", "when": local_in(5), "visibility": "PUBLIC", "alt_text": "added later"})
        with _Closing(self.store()) as s:
            p = s.get_post(post["id"])
        self.assertIsNotNone(p.image_path)
        self.assertEqual(p.alt_text, "added later")

    def test_only_queued_posts_can_be_edited(self):
        post = self.create("x").get_json()["post"]
        self.send("POST", f"/api/posts/{post['id']}/cancel")
        resp = self.send("PUT", f"/api/posts/{post['id']}", {"text": "y", "when": local_in(1), "visibility": "PUBLIC"})
        self.assertEqual(resp.status_code, 409)

    def test_cancel_then_remove(self):
        post = self.create("x", image=(io.BytesIO(PNG), "a.png")).get_json()["post"]
        self.assertEqual(self.send("DELETE", f"/api/posts/{post['id']}").status_code, 409)  # must cancel first
        self.assertEqual(self.send("POST", f"/api/posts/{post['id']}/cancel").status_code, 200)
        self.assertEqual(self.send("DELETE", f"/api/posts/{post['id']}").status_code, 200)
        self.assertEqual(self.client.get("/api/posts").get_json()["posts"], [])
        self.assertEqual(list(self.uploads.iterdir()), [])

    def test_retry_failed_post_goes_out_now(self):
        post = self.create("x").get_json()["post"]
        with _Closing(self.store()) as s:
            s.conn.execute("UPDATE posts SET publish_at = ? WHERE id = ?",
                           (to_db(utc_now() - timedelta(hours=1)), post["id"]))
            s.claim(post["id"])
            s.mark_failed(post["id"], 5, "HTTP 503 (gave up)")
        resp = self.send("POST", f"/api/posts/{post['id']}/retry")
        self.assertEqual(resp.status_code, 200)
        with _Closing(self.store()) as s:
            p = s.get_post(post["id"])
            self.assertEqual((p.status, p.attempts, p.last_error), ("queued", 0, None))
            self.assertEqual([x.id for x in s.due_posts(utc_now() + timedelta(seconds=1))], [post["id"]])

    def test_delete_on_linkedin(self):
        post = self.create("x").get_json()["post"]
        with _Closing(self.store()) as s:
            s.save_token(TokenRecord("TOK", utc_now() + timedelta(days=30), author_urn="urn:li:person:me"))
            s.claim(post["id"])
            s.mark_published(post["id"], 1, "urn:li:share:99")
        with mock.patch("linkedin_scheduler.web.LinkedInClient") as client_cls:
            resp = self.send("POST", f"/api/posts/{post['id']}/delete-on-linkedin")
        self.assertEqual(resp.status_code, 200, resp.get_json())
        client_cls.assert_called_once_with("TOK", self.cfg.api_version)
        client_cls.return_value.delete_post.assert_called_once_with("urn:li:share:99")
        self.assertEqual(self.client.get("/api/posts").get_json()["posts"], [])

    def test_delete_on_linkedin_needs_login(self):
        post = self.create("x").get_json()["post"]
        with _Closing(self.store()) as s:
            s.claim(post["id"])
            s.mark_published(post["id"], 1, "urn:li:share:99")
        resp = self.send("POST", f"/api/posts/{post['id']}/delete-on-linkedin")
        self.assertEqual(resp.status_code, 401)
        self.assertTrue(resp.get_json()["needs_login"])


class DraftAndTemplateTests(WebAppTestBase):
    def save_draft(self, **fields):
        data = {"text": "idea", "visibility": "PUBLIC", **fields}
        return self.send("POST", "/api/drafts", data)

    def test_draft_roundtrip_with_image(self):
        resp = self.save_draft(text="Half-written", image=(io.BytesIO(PNG), "a.png"), alt_text="cert")
        self.assertEqual(resp.status_code, 201, resp.get_json())
        draft = resp.get_json()["draft"]
        self.assertEqual(self.client.get(draft["image_url"]).data, PNG)
        listed = self.client.get("/api/drafts").get_json()["drafts"]
        self.assertEqual([d["text"] for d in listed], ["Half-written"])
        with _Closing(self.store()) as s:
            self.assertEqual(s.list_posts(), [])  # a draft is never queued

    def test_empty_draft_rejected(self):
        self.assertEqual(self.save_draft(text="  ").status_code, 400)

    def test_update_draft_replaces_image(self):
        draft = self.save_draft(image=(io.BytesIO(PNG), "a.png")).get_json()["draft"]
        old = next(self.uploads.iterdir())
        resp = self.send("PUT", f"/api/drafts/{draft['id']}",
                         {"text": "better", "visibility": "CONNECTIONS", "image": (io.BytesIO(JPG), "b.jpg")})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["draft"]["visibility"], "CONNECTIONS")
        self.assertFalse(old.exists())

    def test_scheduling_a_draft_moves_its_image_and_removes_draft(self):
        draft = self.save_draft(text="ship it", image=(io.BytesIO(PNG), "a.png"), alt_text="pic").get_json()["draft"]
        resp = self.create("ship it", draft_id=str(draft["id"]), alt_text="pic")
        self.assertEqual(resp.status_code, 201, resp.get_json())
        post = resp.get_json()["post"]
        self.assertIsNotNone(post["image_url"])
        self.assertEqual(self.client.get(post["image_url"]).data, PNG)
        self.assertEqual(self.client.get("/api/drafts").get_json()["drafts"], [])
        self.assertEqual(len(list(self.uploads.iterdir())), 1)  # same file, now owned by the post

    def test_delete_draft_removes_upload(self):
        draft = self.save_draft(image=(io.BytesIO(PNG), "a.png")).get_json()["draft"]
        self.assertEqual(self.send("DELETE", f"/api/drafts/{draft['id']}").status_code, 200)
        self.assertEqual(list(self.uploads.iterdir()), [])

    def test_templates(self):
        resp = self.client.post("/api/templates", json={"title": "Weekly", "text": "Week [n]: learned [x]"},
                                headers={"X-CSRF-Token": self.token})
        self.assertEqual(resp.status_code, 201, resp.get_json())
        tid = resp.get_json()["template"]["id"]
        self.assertEqual([t["title"] for t in self.client.get("/api/templates").get_json()["templates"]], ["Weekly"])
        bad = self.client.post("/api/templates", json={"title": "", "text": "x"}, headers={"X-CSRF-Token": self.token})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.send("DELETE", f"/api/templates/{tid}").status_code, 200)
        self.assertEqual(self.client.get("/api/templates").get_json()["templates"], [])

    def test_template_and_draft_ids_dont_cross(self):
        tid = self.client.post("/api/templates", json={"title": "T", "text": "x"},
                               headers={"X-CSRF-Token": self.token}).get_json()["template"]["id"]
        self.assertEqual(self.send("DELETE", f"/api/drafts/{tid}").status_code, 404)


class PortfolioWebTests(WebAppTestBase):
    def test_portfolio_tick_rejected_when_not_configured(self):
        resp = self.create("x", portfolio="1")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("PORTFOLIO_DIR", resp.get_json()["error"])

    def test_portfolio_flag_stored_and_connections_rejected(self):
        import dataclasses
        site = self.tmp / "site"
        site.mkdir()
        self.app = create_app(dataclasses.replace(self.cfg, portfolio_dir=site))
        self.client = self.app.test_client()
        self.token = self.app.config["CSRF_TOKEN"]

        bad = self.create("x", portfolio="1", visibility="CONNECTIONS")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("Anyone", bad.get_json()["error"])

        ok = self.create("x", portfolio="1")
        self.assertEqual(ok.status_code, 201)
        self.assertEqual(ok.get_json()["post"]["portfolio"], "want")
        status = self.client.get("/api/status").get_json()["portfolio"]
        self.assertEqual((status["enabled"], status["folder"]), (True, "site"))

        pid = ok.get_json()["post"]["id"]
        resp = self.client.post(f"/api/posts/{pid}/portfolio", json={"show": False},
                                headers={"X-CSRF-Token": self.token})
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.get_json()["post"]["portfolio"])

    def test_status_reports_portfolio_disabled(self):
        self.assertEqual(self.client.get("/api/status").get_json()["portfolio"], {"enabled": False})


class PortfolioSitePreviewTests(WebAppTestBase):
    def setUp(self):
        super().setUp()
        import dataclasses
        import json as _json
        self.site = self.tmp / "site"
        (self.site / "css").mkdir(parents=True)
        (self.site / "data").mkdir()
        (self.site / ".git").mkdir()
        (self.site / ".git" / "config").write_text("[remote] secret", encoding="utf-8")
        (self.site / ".env").write_text("TOKEN=secret", encoding="utf-8")
        (self.site / "index.html").write_text(
            '<html><body><section id="updates" hidden></section>'
            '<script src="data/linkedin-updates.js"></script></body></html>', encoding="utf-8")
        (self.site / "css" / "style.css").write_text("body{}", encoding="utf-8")
        (self.site / "data" / "linkedin-updates.json").write_text(_json.dumps({"updates": [
            {"urn": "urn:li:share:1", "url": "https://x/", "date": "2026-01-01T00:00:00Z", "text": "Old live post"}]}),
            encoding="utf-8")
        self.cfg = dataclasses.replace(self.cfg, portfolio_dir=self.site)
        self.app = create_app(self.cfg)
        self.client = self.app.test_client()
        self.token = self.app.config["CSRF_TOKEN"]

    def updates(self, mode):
        import json as _json
        body = self.client.get(f"/site/{mode}/data/linkedin-updates.js").get_data(as_text=True)
        return _json.loads(body[len("window.LINKEDIN_UPDATES = "):].rstrip().rstrip(";"))["updates"]

    def test_serves_site_with_preview_helper(self):
        page = self.client.get("/site/live/")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn("added by linkedin-scheduler's preview", html)
        self.assertLess(html.index("ps-preview-tag"), html.index("</body>"))
        self.assertEqual(self.client.get("/site/live/css/style.css").get_data(as_text=True), "body{}")
        self.assertNotIn("linkedin-scheduler", (self.site / "index.html").read_text(encoding="utf-8"))

    def test_hidden_files_and_traversal_blocked(self):
        for path in ("/site/live/.git/config", "/site/live/.env", "/site/live/css/../.env",
                     "/site/live/..%2f..%2fREADME.md", "/site/live/%2e%2e/test.db"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_live_mode_is_repo_data(self):
        self.assertEqual([u["text"] for u in self.updates("live")], ["Old live post"])

    def test_scheduled_mode_adds_ticked_scheduled_posts(self):
        self.create("Coming soon", portfolio="1", when=local_in(5))
        self.create("Not ticked", when=local_in(6))
        updates = self.updates("scheduled")
        self.assertEqual([u["text"] for u in updates], ["Coming soon", "Old live post"])
        self.assertEqual(updates[0]["preview"], "scheduled")

    def test_draft_preview_with_image(self):
        resp = self.send("POST", "/api/portfolio/preview",
                         {"text": "My draft", "when": local_in(1), "visibility": "PUBLIC",
                          "image": (io.BytesIO(PNG), "c.png"), "alt_text": "cert"})
        self.assertEqual(resp.status_code, 201, resp.get_json())
        path = resp.get_json()["path"]
        mode = path.strip("/").split("/")[1]
        updates = self.updates(mode)
        self.assertEqual(updates[0]["text"], "My draft")
        self.assertEqual(updates[0]["preview"], "draft")
        self.assertEqual(self.client.get(f"{path}{updates[0]['image']}").data, PNG)
        with _Closing(self.store()) as s:
            self.assertEqual(s.list_posts(), [])  # previewing never queues anything
        self.assertEqual(list(self.site.glob("data/*")), [self.site / "data" / "linkedin-updates.json"])

    def test_unknown_preview_token_404(self):
        self.assertEqual(self.client.get("/site/nope/").status_code, 404)

    def test_preview_needs_csrf(self):
        resp = self.send("POST", "/api/portfolio/preview", {"text": "x"}, headers={})
        self.assertEqual(resp.status_code, 403)


class StatusTests(WebAppTestBase):
    def test_not_logged_in(self):
        data = self.client.get("/api/status").get_json()
        self.assertIsNone(data["account"])
        self.assertEqual(data["max_chars"], 3000)

    def test_logged_in(self):
        with _Closing(self.store()) as s:
            s.save_token(TokenRecord("TOK", utc_now() + timedelta(days=59, hours=1),
                                     author_urn="urn:li:person:me", name="Ada Lovelace"))
        a = self.client.get("/api/status").get_json()["account"]
        self.assertEqual((a["name"], a["days_left"], a["expired"], a["refreshable"]), ("Ada Lovelace", 59, False, False))
        self.assertNotIn("access_token", str(a))


class BackgroundPublisherTests(unittest.TestCase):
    def test_auth_problem_is_reported_not_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(Path(tmp))
            store = Store(cfg.db_path)
            try:
                store.add_post("due", utc_now() - timedelta(seconds=1), "PUBLIC")
                publisher = BackgroundPublisher(cfg)
                publisher.run_once(store)
                snap = publisher.snapshot()
                self.assertIn("login", snap["last_error"])
                self.assertIsNotNone(snap["last_run"])
                self.assertEqual(store.list_posts()[0].status, "queued")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
