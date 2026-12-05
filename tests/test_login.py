"""S2 viewer login: one-time password, forced change, session cookie, CSRF, rate limit, logout, disable, expiry."""
import unittest
from unittest import mock
from datetime import timedelta
from urllib.parse import urlencode

from telemetry import passwords
from telemetry.app import RateLimiter, make_app
from telemetry.store import token_sha

from tests.helpers import CLOCK, FORM, ServerCase, call, csrf_of, form_cookie
from tests.test_ingest import ev


class Clock(object):
    def __init__(self):
        self.now = CLOCK

    def __call__(self):
        return self.now


class LoginTest(ServerCase):
    def setUp(self):
        super(LoginTest, self).setUp()
        self.clock = Clock()
        self.app = make_app(self.data_dir, clock=self.clock, rate_per_s=1000.0, burst=1000.0)
        self.addCleanup(self.app.close)
        self.t = self.tenant("Alpha")
        self.ingest(self.t["emp-a"], [ev(1, title="seen by the viewer CANARY-A")])

    def get(self, path, cookie):
        return call(self.app, "GET", path, headers={"Cookie": cookie})

    def post(self, path, cookie, **fields):
        return call(self.app, "POST", path, urlencode(fields), headers={"Cookie": cookie}, environ_extra=FORM)

    def sessions(self):
        return self.control.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]

    def test_first_login_forces_a_password_change(self):
        one_time = self.control.add_viewer(self.t["tenant"], "ann")
        resp = self.login("ann", one_time)
        self.assertEqual((resp.code, resp.headers["Location"]), (303, "/password"))
        cookie = "tlm_session=" + form_cookie(resp, "tlm_session")
        for path in ("/", "/assignments", "/diagnostics"):
            self.assertEqual(self.get(path, cookie).headers.get("Location"), "/password", path)
        page = self.get("/password", cookie)
        self.assertIn(b"Choose a new password", page.body)
        short = self.post("/password", cookie, csrf=csrf_of(page), current=one_time, new="short")
        self.assertEqual(short.code, 400)
        wrong = self.post("/password", cookie, csrf=csrf_of(page), current="nope", new="a long new password 1")
        self.assertEqual(wrong.code, 400)
        done = self.post("/password", cookie, csrf=csrf_of(page), current=one_time, new="a long new password 1")
        self.assertEqual(done.headers.get("Location"), "/")
        self.assertIn(b"CANARY-A", self.get("/", cookie).body)
        self.clock.now = CLOCK + timedelta(minutes=2)  # 4 attempts so far; the login bucket refills
        self.assertEqual(self.login("ann", one_time).code, 401)  # the one-time password is gone
        self.assertEqual(self.login("ann", "a long new password 1").code, 303)

    def test_cookie_flags_and_only_the_hash_is_stored(self):
        one_time = self.control.add_viewer(self.t["tenant"], "ann")
        resp = self.login("ann", one_time)
        header = [v for k, v in resp.header_list if k == "Set-Cookie" and v.startswith("tlm_session=")][0]
        for flag in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/", "Max-Age=1209600"):
            self.assertIn(flag, header)
        value = form_cookie(resp, "tlm_session")
        stored = [r[0] for r in self.control.conn.execute("SELECT id_hash FROM sessions")]
        self.assertEqual(stored, [token_sha(value)])
        row = self.control.conn.execute("SELECT pw_hash FROM viewers").fetchone()[0]
        self.assertNotIn(one_time, row)
        self.assertTrue(passwords.verify_password(one_time, row))

    def test_insecure_dev_drops_only_the_secure_flag(self):
        app = make_app(self.data_dir, clock=self.clock, secure_cookies=False)
        self.addCleanup(app.close)
        one_time = self.control.add_viewer(self.t["tenant"], "ann")
        resp = self.login("ann", one_time, app=app)
        header = [v for k, v in resp.header_list if k == "Set-Cookie" and v.startswith("tlm_session=")][0]
        self.assertNotIn("Secure", header)
        self.assertIn("HttpOnly", header)

    def test_wrong_password_and_unknown_login_look_the_same(self):
        self.control.add_viewer(self.t["tenant"], "ann")
        a = self.login("ann", "wrong password")
        b = self.login("nobody", "wrong password")
        self.assertEqual((a.code, b.code), (401, 401))
        self.assertIn(b"Wrong login or password.", a.body)
        self.assertIn(b"Wrong login or password.", b.body)
        self.assertEqual(self.sessions(), 0)

    def test_login_needs_the_form_token(self):
        one_time = self.control.add_viewer(self.t["tenant"], "ann")
        body = urlencode({"csrf": "x" * 43, "login": "ann", "password": one_time})
        for headers in ({}, {"Cookie": "tlm_login=" + "y" * 43}):
            resp = call(self.app, "POST", "/login", body, headers=headers, environ_extra=FORM)
            self.assertEqual(resp.code, 403)
        self.assertEqual(self.sessions(), 0)

    def test_logout_and_password_need_the_session_csrf(self):
        cookie = self.viewer(self.t["tenant"], "ann")
        self.assertEqual(self.post("/logout", cookie, csrf="forged").code, 403)
        self.assertEqual(self.post("/password", cookie, csrf="forged", current="a long new password 1",
                                   new="another long password").code, 403)
        self.assertEqual(self.get("/", cookie).code, 200)

    def test_logout_ends_the_session_at_once(self):
        cookie = self.viewer(self.t["tenant"], "ann")
        page = self.get("/", cookie)
        out = self.post("/logout", cookie, csrf=csrf_of(page))
        self.assertEqual(out.headers.get("Location"), "/login")
        self.assertIn("Max-Age=0", [v for k, v in out.header_list if k == "Set-Cookie"][0])
        self.assertEqual(self.get("/", cookie).headers.get("Location"), "/login")
        self.assertEqual(self.sessions(), 0)

    def test_disable_ends_every_session_at_once(self):
        cookie = self.viewer(self.t["tenant"], "ann")
        second = self.login("ann", "a long new password 1")
        cookie2 = "tlm_session=" + form_cookie(second, "tlm_session")
        self.assertTrue(self.control.disable_viewer("ann"))
        for c in (cookie, cookie2):
            self.assertEqual(self.get("/", c).headers.get("Location"), "/login")
        self.assertEqual(self.login("ann", "a long new password 1").code, 401)
        self.assertEqual(self.sessions(), 0)

    def test_password_change_ends_other_sessions(self):
        cookie = self.viewer(self.t["tenant"], "ann")
        other = "tlm_session=" + form_cookie(self.login("ann", "a long new password 1"), "tlm_session")
        page = self.get("/password", cookie)
        self.post("/password", cookie, csrf=csrf_of(page), current="a long new password 1", new="a third long password")
        self.assertEqual(self.get("/", cookie).code, 200)
        self.assertEqual(self.get("/", other).headers.get("Location"), "/login")

    def test_session_slides_and_expires_after_14_idle_days(self):
        cookie = self.viewer(self.t["tenant"], "ann")
        self.clock.now = CLOCK + timedelta(days=13)
        self.assertEqual(self.get("/", cookie).code, 200)   # used: moves the expiry 14 days on
        self.clock.now = CLOCK + timedelta(days=26)
        self.assertEqual(self.get("/", cookie).code, 200)
        self.clock.now = CLOCK + timedelta(days=40, seconds=1)
        self.assertEqual(self.get("/", cookie).headers.get("Location"), "/login")
        self.assertEqual(self.sessions(), 0)

    def test_login_rate_limit_per_login_and_per_address(self):
        one_time = self.control.add_viewer(self.t["tenant"], "ann")
        for _ in range(5):
            self.assertEqual(self.login("ann", "wrong password").code, 401)
        self.assertEqual(self.login("ann", one_time).code, 429)  # even the right password waits
        self.clock.now = CLOCK + timedelta(seconds=13)
        self.assertEqual(self.login("ann", one_time).code, 303)
        # another login from the same address shares the address bucket
        self.clock.now = CLOCK + timedelta(hours=1)
        self.control.add_viewer(self.t["tenant"], "bob")
        for i in range(5):
            self.login("user%d" % i, "x")
        self.assertEqual(self.login("bob", "x").code, 429)

    def test_login_limit_holds_across_addresses(self):
        # Behind a proxy every address may differ (or all be the proxy's): the per-login bucket still holds.
        one_time = self.control.add_viewer(self.t["tenant"], "ann")
        for i in range(5):
            self.assertEqual(self.login("ann", "wrong password", addr="10.0.0.%d" % i).code, 401)
        self.assertEqual(self.login("ann", one_time, addr="10.0.1.1").code, 429)
        self.assertEqual(self.login("bob", "x", addr="10.0.1.2").code, 401)  # other logins are not held

    def test_ill_formed_logins_take_no_login_bucket_but_still_hash(self):
        # L1: the public form must not grow the limiter with arbitrary strings, and a miss still costs one hash.
        calls = []
        real = passwords.verify_password
        with mock.patch("telemetry.store.passwords.verify_password",
                        side_effect=lambda *a: calls.append(1) or real(*a)):
            for i, login in enumerate(["Not A Login %d" % i for i in range(3)] + ["x" * 200, ".dot", ""]):
                self.assertEqual(self.login(login, "x", addr="10.1.0.%d" % i).code, 401, login)
        self.assertEqual(len(calls), 6)
        keys = list(self.app.login_limiter.buckets)
        self.assertEqual([k for k in keys if k.startswith("login:")], [])
        self.assertEqual(len(keys), 6)  # one per address, which the address limit already bounds

    def test_login_limiter_table_is_bounded(self):
        self.app.login_limiter.max_keys = 6
        for i in range(10):
            self.login("user%d" % i, "x", addr="10.2.0.%d" % i)
        self.assertLessEqual(len(self.app.login_limiter.buckets), 6)
        # every bucket is still draining, so a new address is refused rather than evicting one
        self.assertEqual(self.login("ann", "x", addr="10.2.1.1").code, 429)
        # once the buckets refill they are dropped, and new keys get in again
        self.clock.now = CLOCK + timedelta(minutes=2)
        self.control.add_viewer(self.t["tenant"], "ann")
        self.assertEqual(self.login("ann", "x", addr="10.2.1.1").code, 401)
        self.assertLessEqual(len(self.app.login_limiter.buckets), 6)

    def test_rate_limiter_drops_only_full_buckets(self):
        lim = RateLimiter(1.0, 2.0, max_keys=2)
        self.assertEqual(lim.take("a", CLOCK), 0)
        self.assertEqual(lim.take("b", CLOCK), 0)
        self.assertGreater(lim.take("c", CLOCK), 0)  # a and b still draining
        self.assertEqual(sorted(lim.buckets), ["a", "b"])
        self.assertEqual(lim.take("c", CLOCK + timedelta(seconds=1)), 0)  # a and b full again: dropped
        self.assertEqual(sorted(lim.buckets), ["c"])

    def test_html_escapes_tenant_text(self):
        # an open one for Status and a done one for Results (ROI S1 R13 leaves open work that used nothing out of
        # the Results list)
        self.ingest(self.t["emp-a"], [ev(2, title="<script>alert(1)</script> CANARY-A"),
                                      ev(3, work_id="w2", title="<script>alert(2)</script> CANARY-A", status="done")])
        cookie = self.viewer(self.t["tenant"], "ann")
        for path in ("/", "/assignments"):
            body = self.get(path, cookie).body
            self.assertNotIn(b"<script>", body, path)
            self.assertIn(b"&lt;script&gt;", body, path)

    def test_html_security_headers(self):
        cookie = self.viewer(self.t["tenant"], "ann")
        resp = self.get("/", cookie)
        self.assertTrue(resp.headers["Content-Type"].startswith("text/html"))
        self.assertIn("default-src 'none'", resp.headers["Content-Security-Policy"])
        self.assertEqual(resp.headers["X-Frame-Options"], "DENY")
        self.assertEqual(resp.headers["Cache-Control"], "no-store")
        self.assertIn(b'http-equiv="refresh" content="60"', resp.body)
        self.assertNotIn(b"<script", resp.body)

    def test_add_viewer_refuses_bad_login_and_duplicates(self):
        for bad in ("", "Ann", "a b", "x" * 65, "ann;"):
            with self.assertRaises(ValueError):
                self.control.add_viewer(self.t["tenant"], bad)
        self.control.add_viewer(self.t["tenant"], "ann")
        with self.assertRaises(ValueError):
            self.control.add_viewer(self.t["tenant"], "ann")


class PasswordHashTest(unittest.TestCase):
    def test_both_schemes_verify_and_reject(self):
        schemes = ["pbkdf2_sha256"] + (["scrypt"] if passwords.has_scrypt() else [])
        for scheme in schemes:
            stored = passwords.hash_password("correct horse battery", scheme)
            self.assertTrue(stored.startswith(scheme + "$"))
            self.assertTrue(passwords.verify_password("correct horse battery", stored))
            self.assertFalse(passwords.verify_password("correct horse batterz", stored))

    def test_malformed_hashes_are_false(self):
        for stored in ("", "md5$x", "pbkdf2_sha256$1$zz$zz", "scrypt$1$2", None):
            self.assertFalse(passwords.verify_password("x", stored))

    def test_default_scheme_follows_the_host(self):
        stored = passwords.hash_password("correct horse battery")
        self.assertTrue(stored.startswith("scrypt$" if passwords.has_scrypt() else "pbkdf2_sha256$"))


if __name__ == "__main__":
    unittest.main()
