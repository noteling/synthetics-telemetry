"""Edge fixture: ingest results and every view equal the hand-written expected file."""
import random
import unittest

from tests.helpers import ServerCase, fixture_expected

# plain3 (work line + to-dos): emp-a's open session r5 names w2 (working; w2 waits on q1 to emp-b and q2 to the owner,
# so the owner's to-do holds it up); emp-b's w10 is a dated wait; emp-c's w20 waits on a reason only; emp-d has none.
PLAIN3_EDGE = {"emp-a": (("w2", "working", ["emp-b", "owner"]), [("w2", True)]),
               "emp-b": (("w10", "scheduled", []), []),
               "emp-c": (("w20", "waiting", []), []),
               "emp-d": ((None, "idle", []), [])}


class EdgeFixtureTest(ServerCase):
    def setUp(self):
        super(EdgeFixtureTest, self).setUp()
        self.tokens = self.tenant("Alpha")
        self.ingested = self.load_fixture(self.tokens, "A")
        self.expected = fixture_expected("A")
        self.maxDiff = None

    def views(self):
        read = self.tokens["read"]
        return {
            "now": self.get_json(read, "/v1/now.json"),
            "assignments": self.get_json(read, "/v1/assignments.json"),
            "diagnostics": self.get_json(read, "/v1/diagnostics.json"),
        }

    def test_ingest_results(self):
        self.assertEqual(self.ingested, self.expected["ingest"])

    def test_now(self):
        # Now v2 adds keys only; every v1 field and the v1 order are unchanged for a v1-only tenant (T2).
        now = self.views()["now"]
        waits, ons, rows = {}, {}, {}
        for card in now["employees"]:
            rows[card["employee"]] = card.pop("row_level")
            self.assertEqual(card.pop("health"), {"state": "unknown", "level": "grey", "since": None, "detail": None,
                                                  "reason": "health unknown (client v1)"}, card["employee"])
            waits[card["employee"]] = [q["question_id"] for q in card.pop("agent_waits")]
            if card["oldest_blocker"]:
                ons[card["employee"]] = card["oldest_blocker"].pop("on")
            # plain slice 2 adds `blocked` (the card's own assignment) and each owner question's work_title
            blocked = card.pop("blocked")
            card_titles = [q.pop("work_title") for q in card["owner_questions"]]
            self.assertEqual(
                (blocked and (blocked["work_id"], blocked["on"], blocked["to"], blocked["overdue"]), card_titles),
                {"emp-a": (("w2", "human", ["owner"], True), ["Fix flake"]),
                 "emp-b": (None, []),  # w10 waits only until its wake_at, with no question: a dated wait
                 "emp-c": (("w20", "unclassified", [], False), []),
                 "emp-d": (None, [])}[card["employee"]], card["employee"])
            # plain slice 3 adds `work` (the shown assignment and its state) and `todos` (one per owner question)
            work, todos = card.pop("work"), card.pop("todos")
            self.assertEqual(
                ((work["work_id"], work["state"], work["on"]), [(t["work_id"], t["holds_up"]) for t in todos]),
                PLAIN3_EDGE[card["employee"]], card["employee"])
        self.assertEqual(now, self.expected["now"])
        # emp-a's w2 waits on q1 to emp-b (an employee), open 27 h: an agent wait past a2a_after_min. w2 also has
        # q2 to the owner, and a human question outranks an agent one for the blocker label.
        self.assertEqual(waits, {"emp-a": ["q1"], "emp-b": [], "emp-c": [], "emp-d": []})
        self.assertEqual(ons.get("emp-a"), "human")
        # r1: the agent wait turns emp-a's grey (v1-only) row amber; emp-a stays first on its owner question
        self.assertEqual(rows, {"emp-a": "yellow", "emp-b": "grey", "emp-c": "grey", "emp-d": "grey"})

    def test_assignments(self):
        # ROI S1 ("Results") adds keys only: every earlier key keeps its value; the new ones are checked by hand here.
        view = self.views()["assignments"]
        delivered, recent = {}, {}
        for row in view["assignments"]:
            delivered[row["work_id"]] = row.pop("delivered")
            recent[row["work_id"]] = row.pop("recent_usd")
        self.assertEqual(delivered, {
            "w1": [{"text": "Pull request 1", "href": "https://github.com/example/widget/pull/1"}],
            "w2": [], "w10": [], "w11": [], "w20": [],
            "w21": [{"text": "accepted without proof", "href": None}]})
        self.assertEqual(recent, {"w1": 0.0, "w2": 0.0, "w10": 12.0, "w11": 0.0, "w20": 0.0, "w21": 0.0})
        summaries = {e["employee"]: e.pop("summary") for e in view["employees"]}
        self.assertEqual(summaries, {
            "emp-a": {"finished": 0, "open": 2, "total_usd": 12.0, "sessions": 4, "unknown_cost_sessions": 0,
                      "upkeep_usd": 0.5, "upkeep_share": 0.04},
            "emp-b": {"finished": 1, "open": 1, "total_usd": 14.0, "sessions": 2, "unknown_cost_sessions": 0,
                      "upkeep_usd": 0.0, "upkeep_share": 0.0},
            "emp-c": {"finished": 1, "open": 1, "total_usd": 0.0, "sessions": 1, "unknown_cost_sessions": 1,
                      "upkeep_usd": 0.0, "upkeep_share": None},
            "emp-d": {"finished": 0, "open": 0, "total_usd": 0.2, "sessions": 1, "unknown_cost_sessions": 0,
                      "upkeep_usd": 0.0, "upkeep_share": 0.0}})
        self.assertEqual([u.pop("window_cost_usd") for u in view["upkeep"]], [0.5])
        self.assertEqual(view, self.expected["assignments"])

    def test_diagnostics(self):
        self.assertEqual(self.views()["diagnostics"], self.expected["diagnostics"])

    def test_late_old_upsert_keeps_current_title_and_status(self):
        rows = {a["work_id"]: a for a in self.views()["assignments"]["assignments"]}
        self.assertEqual(rows["w1"]["title"], "Build widget CANARY-A")
        self.assertEqual(rows["w1"]["status"], "ready")

    def test_resending_every_batch_is_all_duplicate(self):
        # A 5xx retry resends the whole batch: nothing changes.
        before = self.views()
        again = self.load_fixture(self.tokens, "A")
        self.assertEqual(again["emp-a"]["accepted"], 0)
        self.assertEqual(again["emp-a"]["duplicate"], 20)
        self.assertEqual(again["emp-b"], {"accepted": 0, "duplicate": 7, "rejected": []})
        after = self.views()
        # id_conflicts counts the second conflicting attempt too.
        before["diagnostics"]["sources"][0]["id_conflicts"] = 2
        self.assertEqual(after, before)

    def test_rebuild_from_log_gives_same_views(self):
        before = self.views()
        self.open_store(self.tokens["tenant"]).rebuild()
        self.assertEqual(self.views(), before)

    def test_rebuild_in_any_order_gives_same_views(self):
        before = self.views()
        store = self.open_store(self.tokens["tenant"])
        for seed in (1, 2, 3):
            store.rebuild(order=lambda ids, seed=seed: random.Random(seed).sample(ids, len(ids)))
            self.assertEqual(self.views(), before, "seed %d" % seed)
        store.rebuild(order=lambda ids: list(reversed(ids)))
        self.assertEqual(self.views(), before, "reversed")

    def test_clamped_event_keeps_received_time(self):
        store = self.open_store(self.tokens["tenant"])
        row = store.conn.execute(
            "SELECT occurred_at, clamped FROM events WHERE id = 'emp-a:19'").fetchone()
        self.assertEqual(tuple(row), ("2026-12-03T12:00:00.000000Z", 1))


if __name__ == "__main__":
    unittest.main()
