"""Tenant isolation. Two tenants load the same fixture with identical ids; only the canaries differ.

Every route comes from telemetry.app.ROUTES, grouped by its auth kind, so a new route is covered without editing
this file. Bearer routes are read with each tenant's read token, viewer pages with each tenant's session cookie.
"""
import json
import unittest

from telemetry.app import ROUTES

from tests.helpers import FORM, ServerCase, bearer, call
from tests.test_ingest import ev


class IsolationTest(ServerCase):
    def setUp(self):
        super(IsolationTest, self).setUp()
        self.a = self.tenant("Alpha")
        self.b = self.tenant("Beta")
        self.load_fixture(self.a, "A")
        self.load_fixture(self.b, "B")
        self.a["cookie"] = self.viewer(self.a["tenant"], "ann")
        self.b["cookie"] = self.viewer(self.b["tenant"], "bob")

    def read_routes(self):
        return [r for r in ROUTES if r.method == "GET" and r.auth == "read"]

    def viewer_routes(self):
        return [r for r in ROUTES if r.method == "GET" and r.auth == "viewer"]

    def as_viewer(self, tokens, path, query=""):
        return call(self.app, "GET", path, headers={"Cookie": tokens["cookie"]}, query=query)

    def ingest_routes(self):
        return [r for r in ROUTES if r.method == "POST" and r.auth == "ingest"]

    def snapshot(self, tokens):
        return {r.path: call(self.app, "GET", r.path, headers=bearer(tokens["read"])).body
                for r in self.read_routes()}

    def events(self, tokens):
        store = self.open_store(tokens["tenant"])
        return store.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    def test_routes_exist(self):
        self.assertGreaterEqual(len(self.read_routes()), 3)
        self.assertGreaterEqual(len(self.viewer_routes()), 4)
        self.assertEqual(len(self.ingest_routes()), 1)
        for route in ROUTES:
            self.assertNotIn("<", route.path, "no tenant or id in any path")
            self.assertIn(route.auth, ("ingest", "read", "viewer", "public"), route.path)

    def test_every_viewer_page_shows_own_canary_and_never_the_other(self):
        for route in self.viewer_routes():
            for own, other, tokens in (("A", "B", self.a), ("B", "A", self.b)):
                resp = self.as_viewer(tokens, route.path)
                self.assertEqual(resp.code, 200, route.path)
                text = resp.body.decode("utf-8")
                self.assertNotIn("CANARY-" + other, text, "%s as %s" % (route.path, own))
                if route.shows_canary:
                    self.assertIn("CANARY-" + own, text, "%s as %s" % (route.path, own))

    def test_viewer_tenant_query_params_are_ignored(self):
        for route in self.viewer_routes():
            plain = self.as_viewer(self.a, route.path).body
            for q in ("tenant=" + self.b["tenant"], "tenant_id=" + self.b["tenant"]):
                self.assertEqual(self.as_viewer(self.a, route.path, q).body, plain, route.path)

    def test_public_routes_never_show_tenant_data(self):
        for route in [r for r in ROUTES if r.auth == "public" and r.method == "GET"]:
            for tokens in (self.a, self.b):
                resp = call(self.app, "GET", route.path,
                            headers={"Cookie": tokens["cookie"], "Authorization": "Bearer " + tokens["read"]})
                self.assertNotIn(b"CANARY", resp.body, route.path)

    def test_every_read_route_shows_own_canary_and_never_the_other(self):
        for route in self.read_routes():
            for own, other, tokens in (("A", "B", self.a), ("B", "A", self.b)):
                resp = call(self.app, "GET", route.path, headers=bearer(tokens["read"]))
                self.assertEqual(resp.code, 200, route.path)
                text = resp.body.decode("utf-8")
                self.assertNotIn("CANARY-" + other, text, "%s as %s" % (route.path, own))
                if route.shows_canary:
                    self.assertIn("CANARY-" + own, text, "%s as %s" % (route.path, own))

    def test_tenant_query_params_are_ignored(self):
        for route in self.read_routes():
            plain = call(self.app, "GET", route.path, headers=bearer(self.a["read"])).body
            for q in ("tenant=" + self.b["tenant"], "tenant_id=" + self.b["tenant"]):
                resp = call(self.app, "GET", route.path, headers=bearer(self.a["read"]), query=q)
                self.assertEqual(resp.body, plain, route.path)

    def test_ingest_naming_b_lands_in_a_only(self):
        before_b = self.snapshot(self.b)
        count_b = self.events(self.b)
        line = json.loads(ev(900, title="written by A CANARY-A"))
        line["data"]["work_id"] = "w10"   # B has a w10 too
        resp = self.ingest(self.a["emp-a"], [json.dumps(line)])
        self.assertEqual(resp.json()["accepted"], 1)
        self.assertEqual(self.events(self.b), count_b)
        self.assertEqual(self.snapshot(self.b), before_b)
        store_a = self.open_store(self.a["tenant"])
        self.assertEqual(store_a.conn.execute(
            "SELECT title FROM works WHERE id='w10'").fetchone()[0], "written by A CANARY-A")

    # C2: token-type matrix.
    def test_read_token_cannot_ingest(self):
        for tokens in (self.a, self.b):
            before = (self.events(self.a), self.events(self.b))
            for route in self.ingest_routes():
                resp = call(self.app, route.method, route.path, ev(901), bearer(tokens["read"]))
                self.assertIn(resp.code, (401, 403))
            self.assertEqual((self.events(self.a), self.events(self.b)), before)

    # C2 viewer-cookie rows.
    def test_viewer_cookie_cannot_ingest_or_read_json(self):
        before = (self.events(self.a), self.events(self.b))
        for tokens in (self.a, self.b):
            for route in self.ingest_routes():
                resp = call(self.app, route.method, route.path, ev(904), {"Cookie": tokens["cookie"]})
                self.assertEqual(resp.code, 401)
            for route in self.read_routes():
                resp = call(self.app, "GET", route.path, headers={"Cookie": tokens["cookie"]})
                self.assertEqual(resp.code, 401, route.path)
                self.assertNotIn(b"CANARY", resp.body)
        self.assertEqual((self.events(self.a), self.events(self.b)), before)

    def test_cookie_of_a_with_token_of_b(self):
        before = (self.events(self.a), self.events(self.b))
        mixed = {"Cookie": self.a["cookie"], "Authorization": "Bearer " + self.b["read"]}
        for route in self.ingest_routes():
            self.assertEqual(call(self.app, route.method, route.path, ev(905), mixed).code, 403)
        self.assertEqual((self.events(self.a), self.events(self.b)), before)
        for route in self.viewer_routes():  # the page follows the cookie, never the header
            text = call(self.app, "GET", route.path, headers=mixed).body.decode("utf-8")
            self.assertNotIn("CANARY-B", text, route.path)
        for route in self.read_routes():  # the JSON twin follows the token, never the cookie
            text = call(self.app, "GET", route.path, headers=mixed).body.decode("utf-8")
            self.assertNotIn("CANARY-A", text, route.path)

    def test_tokens_cannot_open_viewer_pages(self):
        for route in self.viewer_routes():
            for token in (self.a["read"], self.a["emp-a"]):
                resp = call(self.app, "GET", route.path, headers=bearer(token))
                self.assertEqual((resp.code, resp.headers.get("Location")), (303, "/login"), route.path)
                self.assertNotIn(b"CANARY", resp.body)

    def test_viewer_posts_need_the_session(self):
        for route in [r for r in ROUTES if r.auth == "viewer" and r.method == "POST"]:
            resp = call(self.app, "POST", route.path, "csrf=x", bearer(self.a["read"]), environ_extra=FORM)
            self.assertEqual((resp.code, resp.headers.get("Location")), (303, "/login"), route.path)

    def test_ingest_token_cannot_read(self):
        for route in self.read_routes():
            for tokens in (self.a, self.b):
                resp = call(self.app, "GET", route.path, headers=bearer(tokens["emp-a"]))
                self.assertIn(resp.code, (401, 403), route.path)
                self.assertNotIn(b"CANARY", resp.body)

    def test_no_token_and_revoked_token_cannot_read(self):
        self.control.revoke_token(self.a["read"])
        for route in self.read_routes():
            for headers in ({}, bearer(self.a["read"]), bearer("tlm_read_" + "0" * 43)):
                resp = call(self.app, "GET", route.path, headers=headers)
                self.assertEqual(resp.code, 401, route.path)
                self.assertNotIn(b"CANARY", resp.body)

    def test_revoked_ingest_token_stores_nothing(self):
        self.control.revoke_token(self.a["emp-a"])
        before = (self.events(self.a), self.events(self.b))
        self.assertEqual(self.ingest(self.a["emp-a"], [ev(902)]).code, 401)
        self.assertEqual((self.events(self.a), self.events(self.b)), before)

    def test_disabled_tenant_is_401_everywhere(self):
        self.control.disable_tenant(self.b["tenant"])
        self.assertEqual(self.ingest(self.b["emp-a"], [ev(903)]).code, 401)
        for route in self.read_routes():
            self.assertEqual(call(self.app, "GET", route.path, headers=bearer(self.b["read"])).code, 401)
            self.assertEqual(call(self.app, "GET", route.path, headers=bearer(self.a["read"])).code, 200)
        for route in self.viewer_routes():
            self.assertEqual(self.as_viewer(self.b, route.path).code, 303, route.path)
            self.assertEqual(self.as_viewer(self.a, route.path).code, 200, route.path)


if __name__ == "__main__":
    unittest.main()
