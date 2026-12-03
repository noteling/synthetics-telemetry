"""Tenant isolation. Two tenants load the same fixture with identical ids; only the canaries differ.

Every route comes from telemetry.app.ROUTES, so a new route is covered without editing this file.
The viewer-cookie row of the token matrix arrives with viewer login in S2.
"""
import json
import unittest

from telemetry.app import ROUTES

from tests.helpers import ServerCase, bearer, call
from tests.test_ingest import ev


class IsolationTest(ServerCase):
    def setUp(self):
        super(IsolationTest, self).setUp()
        self.a = self.tenant("Alpha")
        self.b = self.tenant("Beta")
        self.load_fixture(self.a, "A")
        self.load_fixture(self.b, "B")

    def read_routes(self):
        return [r for r in ROUTES if r.method == "GET"]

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
        self.assertEqual(len(self.ingest_routes()), 1)
        for route in ROUTES:
            self.assertNotIn("<", route.path, "no tenant or id in any path")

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


if __name__ == "__main__":
    unittest.main()
