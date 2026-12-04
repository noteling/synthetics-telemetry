"""Now v2 pages and the visual refresh: one served stylesheet, a strict CSP, health pills and blocker labels (P1-P5)."""
import json
import re
import unittest

from tests.helpers import ServerCase, call
from tests.test_now_v2 import EXPECTED, fixture_h, received_at, work

PAGES = ("/", "/assignments", "/diagnostics", "/password")


class PagesV2Test(ServerCase):
    def setUp(self):
        super(PagesV2Test, self).setUp()
        self.t = self.tenant("H", sources=())
        store = self.open_store(self.t["tenant"])
        for event in fixture_h() + [work("emp-idle", 7, "wi", "waiting", "11:00:00",
                                         waiting_for="<b>David</b> installs")]:
            store.ingest([json.dumps(event)], event["source"], received_at(event))
        self.cookie = self.viewer(self.t["tenant"], "ann")

    def get(self, path, cookie=None):
        return call(self.app, "GET", path, headers={"Cookie": cookie} if cookie else None)

    def test_p1_stylesheet_is_served_publicly_and_self_contained(self):
        resp = self.get("/static/app.css")
        self.assertEqual(resp.code, 200)
        self.assertEqual(resp.headers["Content-Type"], "text/css; charset=utf-8")
        self.assertEqual(resp.headers["X-Content-Type-Options"], "nosniff")
        css = resp.body.decode("utf-8")
        self.assertIn("prefers-color-scheme:dark", css)
        self.assertIn("-apple-system", css)
        for banned in ("@import", "url(", "http:", "https:", "@font-face", "expression("):
            self.assertNotIn(banned, css)
        self.assertEqual(self.get("/static/other.css").code, 404)
        self.assertEqual(call(self.app, "POST", "/static/app.css").code, 405)

    def test_p2_every_page_uses_it_under_a_csp_without_inline_style(self):
        login = self.get("/login")
        pages = [(path, self.get(path, self.cookie)) for path in PAGES] + [("/login", login)]
        for path, resp in pages:
            self.assertEqual(resp.code, 200, path)
            csp = resp.headers["Content-Security-Policy"]
            self.assertIn("style-src 'self'", csp, path)
            self.assertNotIn("unsafe-inline", csp, path)
            self.assertNotIn("script-src", csp, path)
            body = resp.body.decode("utf-8")
            self.assertEqual(body.count('<link rel="stylesheet" href="/static/app.css">'), 1, path)
            self.assertNotIn("<style", body, path)
            self.assertNotIn("<script", body, path)
            self.assertIsNone(re.search(r"\sstyle=", body), path)
            self.assertIsNone(re.search(r"\son[a-z]+=", body), path)
            self.assertNotIn("//", body.replace("https://github.com/", "").replace("<!doctype", ""), path)

    def test_p3_now_shows_a_pill_per_health_state(self):
        body = self.get("/", self.cookie).body.decode("utf-8")
        cards = re.findall(r'<article class="card (\w+)">.*?<span class="name">([^<]+)</span>'
                           r'<span class="pill (\w+)">[^ ]+ ([^<]+)</span>', body)
        got = {name: (card, pill, label) for card, name, pill, label in cards}
        self.assertEqual(set(got), set(EXPECTED))
        label = {"down": "Down", "ai_failing": "AI failing", "stuck": "Stuck", "working": "Working", "idle": "Idle",
                 "unknown": "Health unknown"}
        for name, (state, level, reason, since) in EXPECTED.items():
            row = "yellow" if name == "emp-a2a" else level  # r1 F1: a 3 h agent wait gives an amber row
            self.assertEqual(got[name], (row, level, label[state]), name)
        self.assertIn("Not running, so it cannot pick up any work.", body)
        self.assertIn('<span class="muted">for 3 min</span>', body)  # emp-down, false since 11:57
        # only red and yellow rows get a reason line, in plain words: the green and grey pills say it all
        reasons = re.findall(r'<div class="reason">([^<]+?) <span', body)
        self.assertEqual(len(reasons), sum(1 for st, lvl, r, _ in EXPECTED.values() if lvl in ("red", "yellow")))
        for st, lvl, r, _ in EXPECTED.values():
            self.assertNotIn(r, reasons)

    def test_p4_blocker_labels_and_agent_waits(self):
        body = self.get("/", self.cookie).body.decode("utf-8")
        self.assertIn('<span class="chip agent">on another agent</span> Work wa, waiting for', body)
        # r1 F2: a free-text blocker has no chip and no internal jargon (plain pass: escaped, still no chip)
        self.assertIn('<dt>Blocked</dt><dd>Work wi, waiting for &lt;b&gt;David&lt;/b&gt; installs <span class="muted">'
                      'since', body)
        self.assertNotIn("unclassified", body)
        # plain pass r0 ruling d: the agent wait on the blocking assignment folds into Blocked as a tag
        self.assertIn('waiting for answer from emp-idle <span class="muted">since', body)
        # plain slice 2: the card's one "For you" line follows instead of a todo under Blocked
        self.assertIn('<span class="tag amber">slow reply</span></dd><dt>For you</dt>', body)
        self.assertNotIn('<dt>Agent wait</dt>', body)
        self.assertIn('<dt>Question</dt><dd>asked owner a question 4 min ago', body)

    def test_p5_order_of_cards_follows_the_view(self):
        body = self.get("/", self.cookie).body.decode("utf-8")
        names = re.findall(r'<span class="name">([^<]+)</span>', body)
        now = self.get_json(self.t["read"], "/v1/now.json")
        self.assertEqual(names, [c["name"] for c in now["employees"]])

    def test_p5_active_nav_and_logout_form_keep_the_csrf(self):
        body = self.get("/assignments", self.cookie).body.decode("utf-8")
        self.assertIn('<a href="/assignments" class="on" aria-current="page">Assignments</a>', body)
        self.assertIn('<form class="inline" method="post" action="/logout"><input type="hidden" name="csrf" value="',
                      body)


if __name__ == "__main__":
    unittest.main()
