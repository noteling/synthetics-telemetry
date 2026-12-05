"""Plain-language pages (David, 12-04): Now is renamed Status, Diagnostics leaves the nav, and every line a human
reads on Status, Assignments, login and password carries no IDs, hashes, seqs, raw enums or raw timestamps (U1-U8).
/now.json and /diagnostics keep their content."""
import json
import re
import unittest
from html.parser import HTMLParser

from telemetry import pages
from tests.helpers import ServerCase, call
from tests.test_now_v2 import DAY, EXPECTED, asked, env, fixture_h, received_at, work

VESPER = "employee-0dd65b419de4483a8cefd6899bea5fa8"
WORK = "work-9c532413aa0b4c1e8d6f7a2b3c4d5e6f"
QUESTION = "question-3b2b1a4c11224455aa66bb77cc88dd99"


def extra():
    """Real-looking IDs, a named human, a free-text blocker full of IDs, evidence with and without links."""
    return [
        env(VESPER, 0, "employee.seen", {"name": "Vesper", "role": None, "kind": "employee"}, at=DAY + "11:00:00Z"),
        env("david", 0, "employee.seen", {"name": "David", "role": None, "kind": "human"}, at=DAY + "11:00:00Z"),
        work(VESPER, 2, WORK, "waiting", "09:00:00",
             waiting_for="%s (Codex: run the kit on 4ba09cd9, seq 1437)" % QUESTION),
        asked(VESPER, 3, QUESTION, "david", "human", "11:30:00", work_id=WORK),
        work(VESPER, 4, "work-0000aaaa1111bbbb2222cccc3333dddd", "done", "10:00:00"),
        env(VESPER, 5, "work.evidence", {"work_id": "work-0000aaaa1111bbbb2222cccc3333dddd", "items": [
            {"level": "verified", "kind": "pr", "ref": "https://github.com/noteling/synthetic/pull/192", "note": "x"},
            {"level": "observed", "kind": "file", "ref": "event-5ebeb0923b1143ba8132d6e945b1a241"}]},
            at=DAY + "10:00:00Z"),
        work(VESPER, 6, "work-4444eeee5555ffff6666aaaa7777bbbb", "done", "10:30:00"),
    ]


class _Text(HTMLParser):
    """Visible text only: text nodes (title included), never attribute values (links may keep IDs in URLs)."""
    def __init__(self):
        HTMLParser.__init__(self)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def visible(body):
    p = _Text()
    p.feed(body)
    return " ".join(" ".join(p.parts).split())


ID_LIKE = [
    re.compile(r"\b[a-z]+-[0-9a-f]{8,}\b"),                                   # work-/run-/question-/employee- ...
    re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"),  # UUID
    re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,64}\b"),         # hash
    re.compile(r"\bseq\b", re.I),
    re.compile(r"\d{4}-\d\d-\d\d"),                                             # raw timestamp
    re.compile(r"_"),                                                           # raw enum (provider_outage ...)
]


class PlainPagesTest(ServerCase):
    def setUp(self):
        super(PlainPagesTest, self).setUp()
        self.t = self.tenant("H", sources=())
        store = self.open_store(self.t["tenant"])
        for event in fixture_h() + extra():
            r = store.ingest([json.dumps(event)], event["source"], received_at(event))
            self.assertFalse(r["rejected"], (event["id"], r))
        self.cookie = self.viewer(self.t["tenant"], "ann")

    def get(self, path, cookie=None):
        return call(self.app, "GET", path, headers={"Cookie": cookie} if cookie else None)

    def body(self, path):
        resp = self.get(path, self.cookie)
        self.assertEqual(resp.code, 200, path)
        return resp.body.decode("utf-8")

    def test_u1_now_is_called_status_at_the_same_url(self):
        body = self.body("/")
        self.assertIn("<title>Status · ", body)
        self.assertIn("<h1>Status</h1>", body)
        self.assertIn('<a href="/" class="on" aria-current="page">Status</a>', body)
        self.assertNotIn(">Now<", body)
        cards = {c["employee"]: c for c in self.get_json(self.t["read"], "/v1/now.json")["employees"]}
        self.assertEqual(cards["emp-ai"]["health"]["reason"], EXPECTED["emp-ai"][2])  # the JSON keeps exact reasons
        self.assertEqual(cards[VESPER]["oldest_blocker"]["work_id"], WORK)

    def test_u2_diagnostics_leaves_the_nav_but_stays_reachable(self):
        for path in ("/", "/assignments"):
            body = self.body(path)
            nav = re.search(r"<nav>(.*?)</nav>", body).group(1)
            self.assertNotIn("diagnostics", nav.lower(), path)
            self.assertIn('<footer class="foot-links"><a href="/diagnostics">Operator diagnostics</a></footer>', body,
                          path)
        diag = self.body("/diagnostics")
        self.assertIn("<h1>Diagnostics</h1>", diag)
        self.assertIn("<th>Gaps</th>", diag)

    def test_u3_no_ids_hashes_seqs_enums_or_raw_times_in_visible_text(self):
        login = self.get("/login").body.decode("utf-8")
        for path, body in (("/", self.body("/")), ("/assignments", self.body("/assignments")),
                           ("/password", self.body("/password")), ("/login", login)):
            text = visible(body)
            for pattern in ID_LIKE:
                self.assertIsNone(pattern.search(text), (path, pattern.pattern, pattern.search(text) and
                                                         text[max(0, pattern.search(text).start() - 60):][:140]))
            self.assertNotIn("unclassified", text, path)

    def test_u4_people_and_agents_by_name(self):
        status = visible(self.body("/"))
        self.assertIn("Vesper", status)
        self.assertIn("Working on Work — waiting on David", status)  # plain3: the question's person, by name
        assignments = visible(self.body("/assignments"))
        self.assertIn("Vesper", assignments)

    def test_u5_every_warning_says_what_it_means_and_what_to_do(self):
        body = self.body("/")
        cards = re.findall(r'<article class="card (\w+)">(.*?)</article>', body)
        self.assertTrue(cards)
        for level, card in cards:
            pill = re.search(r'<span class="pill (\w+)">', card).group(1)
            if pill in ("red", "yellow"):
                self.assertRegex(card, r'<p class="reason">[^<]+', card)
                self.assertRegex(card, r'<p class="todo">[^<]+\.</p>', card)
        text = visible(body)
        self.assertIn("Its last 3 sessions failed: the AI service had an outage.", text)
        self.assertIn("Nothing needed from you", text)
        self.assertNotIn("If that's you", text)  # slice 2 F2: the page works out whether it is you (ann is not)
        self.assertIn("waiting on David", text)

    def test_u6_times_are_relative(self):
        text = visible(self.body("/"))
        self.assertIn("Last heard from 1 min ago", text)
        self.assertRegex(text, r"\b\d+ h ago\b")
        self.assertIn("Updates every minute", text)

    def test_u7_costs_are_whole_dollars_and_agent_only_columns_are_gone(self):
        # ROI S1 (Codex Q2, Q5): whole dollars after "about" on the page; no raw proof, a link reads as itself
        body = self.body("/assignments")
        text = visible(body)
        for amount in re.findall(r"\$\d[\d,]*(?:\.\d+)?", text):
            self.assertRegex(amount, r"^\$\d+$")
        for gone in ("Prio", "Sessions", "Attributed", "Unattributed", "verified", "observed", "Upkeep",
                     "Proof recorded"):
            self.assertNotIn(gone, text)
        self.assertIn('>Pull request 192</a>', body)
        self.assertIn("a file kept on this Mac", text)

    def test_u8_scrub_drops_ids_and_keeps_words(self):
        cases = {
            "question-3b2b1a4c (Codex: run the kit)": "Codex: run the kit",
            "Codex pushes vesper/RTN (message-f650099d, message-ac4ba97f)": "Codex pushes vesper/RTN",
            "freeze r0 4ba09cd9 tree 82fbb8a3 on main": "freeze r0 tree on main",
            "#172 slice 2: .vtt/.srt import": "#172 slice 2: .vtt/.srt import",
            "next sweep 12-04 12:30Z": "next sweep 12-04 12:30Z",
            "seq 8258-8339 done": "done",
            "run the kit on 4ba09cd9": "run the kit",
            "waiting on Codex": "waiting on Codex",
            "review at 2026-12-05T01:00:00.000000Z": "review at 5 Dec 01:00 UTC",
            "": "",
            None: "",
        }
        for raw, want in cases.items():
            self.assertEqual(pages.plain(raw), want, raw)

    def cards(self):
        body = self.body("/")
        return {re.search(r'<span class="name">([^<]+)</span>', card).group(1): card
                for card in re.findall(r'<article class="card \w+">(.*?)</article>', body)}

    def test_u9_one_waiting_statement_per_card(self):
        # plain3: the Work line is the card's one waiting statement
        cards = self.cards()
        for name, phrase in (("Vesper", "waiting on David"), ("emp-a2a", "waiting on emp-idle")):
            text = visible(cards[name])
            self.assertEqual(text.count(phrase), 1, (name, text))
            self.assertIn("Work Working on Work", text)
            self.assertNotIn("<dt>Blocked</dt>", cards[name])
        for name, card in cards.items():
            text = visible(card).lower()
            self.assertLessEqual(len(re.findall(r"waiting on|waiting:|waiting for|reply from", text)), 1, name)

    def test_u9b_an_agent_wait_on_another_assignment_stays_off_the_card(self):
        # plain3 (Codex 12-04): a card is about its shown assignment only; another work's agent wait is not on it
        view = self.get_json(self.t["read"], "/v1/now.json")
        card = [c for c in view["employees"] if c["employee"] == "emp-a2a"][0]
        card["agent_waits"].append({"question_id": "qz", "to": "emp-run", "work_id": "wz",
                                    "asked_at": DAY + "07:00:00Z", "age_s": 5 * 3600})
        view["employees"] = [card]
        text = visible(pages.now_page(view, "ann", "c"))
        self.assertNotIn("emp-run", text)
        self.assertIn("waiting on emp-idle slow reply", text)  # the one on the shown assignment stays, as a tag

    def test_u12_a_health_line_is_the_only_statement_for_the_viewer(self):
        # red and yellow cards already say what to do (or that nothing is needed) in their health line, so they get
        # no "Your to-dos" line; no card says "Nothing needed from you" twice
        cards = self.cards()
        checked = 0
        for name, card in cards.items():
            self.assertLessEqual(visible(card).count("Nothing needed from you"), 1, name)
            if re.search(r'<span class="pill (red|yellow)">', card):
                checked += 1
                self.assertIn('<p class="reason">', card, name)
                self.assertNotIn("<dt>Your to-dos</dt>", card, name)
        self.assertGreaterEqual(checked, 7)

    def test_u10_health_unknown_says_what_it_means(self):
        cards = self.cards()
        for name in ("emp-v1", "Vesper"):
            card = cards[name]
            self.assertIn("Health unknown", card)
            self.assertIn('<p class="reason">This one runs an older version that doesn&#x27;t report its health.'
                          '</p>', card)
            self.assertIn('<dt>Your to-dos</dt><dd><p class="todo">Nothing needed from you.</p></dd>', card)
        self.assertNotIn("older version", cards["emp-idle"])

    def test_u11_still_spending_line_is_a_plain_fact_in_whole_dollars(self):
        # ROI S1 F1 (Codex 12-05): no "Worth asking" question; the recent dollars are a plain fact
        row = {"work_id": WORK, "employee": VESPER, "title": "Long one", "status": "waiting",
               "status_since": DAY + "09:00:00Z", "age_s": 3600, "cost_usd": 12.5, "recent_usd": 11.2,
               "sessions": 3, "unknown_cost_sessions": 0, "evidence": [], "delivered": [],
               "flags": {"open_and_burning": True, "done_without_evidence": None}}
        view = {"as_of": DAY + "12:00:00Z", "assignments": [row], "employees": [], "window_days": 7, "upkeep": [],
                "settings": {"burn_hours": 24, "burn_usd": 10.0, "cost_label": "API-equivalent USD"}}
        text = visible(pages.assignments_page(view, "ann", "c", {VESPER: "Vesper"}))
        self.assertIn("Open 1 h, about $13 so far. About $11 of it in the last 24 h.", text.replace(" .", "."))
        self.assertNotIn("Worth", text)
        for amount in re.findall(r"\$\d[\d,]*(?:\.\d+)?", text):
            self.assertRegex(amount, r"^\$\d+$")

if __name__ == "__main__":
    unittest.main()
