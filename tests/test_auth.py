import dataclasses
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from linkedin_scheduler import auth
from linkedin_scheduler.auth import AuthError, CallbackServer, build_authorization_url, get_valid_token
from linkedin_scheduler.config import TOKEN_URL
from linkedin_scheduler.storage import Store, TokenRecord
from linkedin_scheduler.timeutil import utc_now

from .helpers import RecordingSession, make_config, make_response


class AuthorizationUrlTests(unittest.TestCase):
    def test_url_has_required_params(self):
        cfg = make_config(Path("."))
        url = build_authorization_url(cfg, "STATE123")
        parsed = urlparse(url)
        self.assertEqual(f"{parsed.scheme}://{parsed.netloc}{parsed.path}",
                         "https://www.linkedin.com/oauth/v2/authorization")
        q = parse_qs(parsed.query)
        self.assertEqual(q["response_type"], ["code"])
        self.assertEqual(q["client_id"], ["client-id"])
        self.assertEqual(q["redirect_uri"], ["http://localhost:8000/callback"])
        self.assertEqual(q["state"], ["STATE123"])
        self.assertEqual(q["scope"], ["openid profile w_member_social"])
        self.assertIn("scope=openid%20profile%20w_member_social", url)


class CallbackServerTests(unittest.TestCase):
    """Real sockets on an OS-assigned port."""

    def _hit(self, server, query):
        def go():
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{server.port}/callback?{query}", timeout=5).read()
            except urllib.error.HTTPError:
                pass
        t = threading.Thread(target=go)
        t.start()
        return t

    def test_correct_state_yields_code(self):
        server = CallbackServer("http://localhost:0/callback", "good-state")
        t = self._hit(server, "code=AUTHCODE&state=good-state")
        self.assertEqual(server.wait_for_code(timeout=5), "AUTHCODE")
        t.join()

    def test_wrong_state_discards_code(self):
        server = CallbackServer("http://localhost:0/callback", "good-state")
        t = self._hit(server, "code=EVIL&state=bad-state")
        with self.assertRaisesRegex(AuthError, "state mismatch"):
            server.wait_for_code(timeout=5)
        self.assertIsNone(server.code)
        t.join()

    def test_missing_state_discards_code(self):
        server = CallbackServer("http://localhost:0/callback", "good-state")
        t = self._hit(server, "code=EVIL")
        with self.assertRaisesRegex(AuthError, "state mismatch"):
            server.wait_for_code(timeout=5)
        t.join()

    def test_linkedin_error_is_reported(self):
        server = CallbackServer("http://localhost:0/callback", "s")
        t = self._hit(server, "error=user_cancelled_login&error_description=The+user+cancelled&state=s")
        with self.assertRaisesRegex(AuthError, "user_cancelled_login"):
            server.wait_for_code(timeout=5)
        t.join()

    def test_non_localhost_redirect_rejected(self):
        with self.assertRaises(auth.ConfigError):
            CallbackServer("https://example.com/callback", "s")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LoginFlowTests(unittest.TestCase):
    """Full login(): real loopback server, simulated browser redirect, faked LinkedIn HTTP."""

    def test_login_exchanges_code_and_stores_author_urn(self):
        with tempfile.TemporaryDirectory() as tmp:
            port = _free_port()
            cfg = dataclasses.replace(make_config(Path(tmp)),
                                      redirect_uri=f"http://localhost:{port}/callback")
            store = Store(cfg.db_path)
            session = RecordingSession(
                make_response(200, {"access_token": "AT", "expires_in": 5183999,
                                    "scope": "openid,profile,w_member_social"}),
                make_response(200, {"sub": "782bbtaQ", "name": "Ada Lovelace"}),
            )
            threads = []

            def browser(url):
                state = parse_qs(urlparse(url).query)["state"][0]
                t = threading.Thread(target=lambda: urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/callback?code=THE_CODE&state={state}", timeout=5).read())
                t.start()
                threads.append(t)

            try:
                rec = auth.login(cfg, store, on_url=browser, open_browser=False, session=session)
                for t in threads:
                    t.join()

                self.assertEqual(rec.author_urn, "urn:li:person:782bbtaQ")
                self.assertIsNone(rec.refresh_token)
                self.assertEqual(store.load_token().author_urn, "urn:li:person:782bbtaQ")
                token_call, userinfo_call = session.calls
                self.assertEqual(token_call["url"], TOKEN_URL)
                self.assertEqual(token_call["data"], {
                    "grant_type": "authorization_code", "code": "THE_CODE",
                    "redirect_uri": cfg.redirect_uri,
                    "client_id": "client-id", "client_secret": "client-secret",
                })
                self.assertEqual(userinfo_call["headers"]["Authorization"], "Bearer AT")
            finally:
                store.close()


class GetValidTokenTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg = make_config(Path(self._tmp.name))
        self.store = Store(self.cfg.db_path)
        self.now = utc_now().replace(microsecond=0)

    def tearDown(self):
        self.store.close()
        self._tmp.cleanup()

    def save(self, expires_in, refresh=None, refresh_expires_in=None):
        self.store.save_token(TokenRecord(
            access_token="OLD",
            expires_at=self.now + expires_in,
            refresh_token=refresh,
            refresh_token_expires_at=(self.now + refresh_expires_in) if refresh_expires_in else None,
            author_urn="urn:li:person:abc",
            name="Ada",
        ))

    def test_not_logged_in(self):
        with self.assertRaisesRegex(AuthError, "login"):
            get_valid_token(self.cfg, self.store, now=self.now)

    def test_valid_token_returned_without_network(self):
        self.save(timedelta(days=10))
        session = RecordingSession()
        self.assertEqual(get_valid_token(self.cfg, self.store, now=self.now, session=session).access_token, "OLD")
        self.assertEqual(session.calls, [])

    def test_expired_without_refresh_token_fails_loudly(self):
        self.save(timedelta(seconds=-1))
        session = RecordingSession()
        with self.assertRaises(AuthError) as ctx:
            get_valid_token(self.cfg, self.store, now=self.now, session=session)
        msg = str(ctx.exception)
        self.assertIn("linkedin-scheduler login", msg)
        self.assertIn("Marketing Developer Platform", msg)
        self.assertEqual(session.calls, [])

    def test_about_to_expire_is_treated_as_expired(self):
        self.save(timedelta(minutes=2))
        with self.assertRaises(AuthError):
            get_valid_token(self.cfg, self.store, now=self.now, session=RecordingSession())

    def test_expired_with_refresh_token_refreshes_and_saves(self):
        self.save(timedelta(seconds=-1), refresh="REFRESH", refresh_expires_in=timedelta(days=200))
        session = RecordingSession(make_response(200, {
            "access_token": "NEW", "expires_in": 5184000,
            "refresh_token": "REFRESH", "refresh_token_expires_in": 17000000,
        }))
        rec = get_valid_token(self.cfg, self.store, now=self.now, session=session)

        self.assertEqual(rec.access_token, "NEW")
        self.assertEqual(rec.expires_at, self.now + timedelta(seconds=5184000))
        self.assertEqual(rec.author_urn, "urn:li:person:abc")  # identity carried over
        self.assertEqual(self.store.load_token().access_token, "NEW")
        call = session.calls[0]
        self.assertEqual(call["url"], TOKEN_URL)
        self.assertEqual(call["data"]["grant_type"], "refresh_token")
        self.assertEqual(call["data"]["refresh_token"], "REFRESH")

    def test_refresh_rejected_tells_user_to_login(self):
        self.save(timedelta(seconds=-1), refresh="REFRESH", refresh_expires_in=timedelta(days=200))
        session = RecordingSession(make_response(400, '{"error":"invalid_grant"}'))
        with self.assertRaisesRegex(AuthError, "linkedin-scheduler login"):
            get_valid_token(self.cfg, self.store, now=self.now, session=session)
        self.assertEqual(self.store.load_token().access_token, "OLD")

    def test_expired_refresh_token(self):
        self.save(timedelta(seconds=-1), refresh="REFRESH", refresh_expires_in=timedelta(seconds=-1))
        with self.assertRaisesRegex(AuthError, "both expired"):
            get_valid_token(self.cfg, self.store, now=self.now, session=RecordingSession())

    def test_expiry_warning(self):
        self.save(timedelta(days=3))
        self.assertIn("expires", auth.expiry_warning(self.store, now=self.now))
        self.save(timedelta(days=30))
        self.assertIsNone(auth.expiry_warning(self.store, now=self.now))


if __name__ == "__main__":
    unittest.main()
