"""Now v2 (contract v2): employee.health + run.ended failure, health verdicts, thresholds, agent waits (T1-T9).

Fixture H: one employee per health state, clock fixed at helpers.CLOCK (2026-12-03T12:00:00Z). Each line is
ingested with its own receive time, as a live client's would be.
"""
import json
import random
import unittest
from datetime import datetime, timezone

from telemetry.contract import ContractError, validate_line
from tests.helpers import CLOCK, ServerCase

DAY = "2026-12-03T"


def env(employee, n, type_, data, v=2, at=None):
    return {"v": v, "id": "%s:%d" % (employee, n), "type": type_, "occurred_at": at or DAY + "11:00:00Z",
            "source": employee, "seq": n, "employee": employee, "data": data}


def health(employee, n, at, alive=True, paused=None, pending=0, oldest=None, how="pid"):
    data = {"alive": alive, "alive_how": how, "paused": paused, "inbox_pending": pending,
            "inbox_oldest_at": oldest, "observed_at": DAY + at + "Z"}
    return env(employee, n, "employee.health", data, at=DAY + at + "Z")


def ended(employee, n, run, start, end, outcome="finished", failure=None, v=2):
    data = {"run_id": run, "started_at": DAY + start + "Z", "ended_at": DAY + end + "Z", "outcome": outcome,
            "cost_usd": 1.0, "work_ids": [], "attribution": "none"}
    if v == 2:
        data["failure"] = failure
    return env(employee, n, "run.ended", data, v=v, at=DAY + end + "Z")


def started(employee, n, run, start):
    return env(employee, n, "run.started", {"run_id": run, "started_at": DAY + start + "Z", "work_ids": []},
               at=DAY + start + "Z")


def seen(employee, n=0, v=2):
    return env(employee, n, "employee.seen", {"name": employee, "role": None, "kind": "employee"}, v=v,
               at=DAY + "08:00:00Z")


def asked(employee, n, qid, to, to_kind, at, work_id=None):
    return env(employee, n, "question.opened", {"question_id": qid, "to": to, "to_kind": to_kind,
                                                "work_id": work_id, "asked_at": DAY + at + "Z"}, at=DAY + at + "Z")


def work(employee, n, work_id, status, at, waiting_for=None, waiting_on=None):
    return env(employee, n, "work.upsert", {"work_id": work_id, "title": "Work " + work_id, "status": status,
                                            "kind": "assignment", "priority": 50, "waiting_for": waiting_for,
                                            "waiting_on": waiting_on, "updated_at": DAY + at + "Z"},
               at=DAY + at + "Z")


def fixture_h():
    e = []
    # down: two passes in a row with alive false (F1)
    e += [seen("emp-down"), health("emp-down", 1, "11:50:00", alive=True),
          health("emp-down", 2, "11:57:00", alive=False), health("emp-down", 3, "11:59:00", alive=False)]
    # down: no report for longer than health_stale_min (10)
    e += [seen("emp-stale"), health("emp-stale", 1, "11:40:00")]
    # AI failing red: the last 3 sessions failed on the provider
    e += [seen("emp-ai"), ended("emp-ai", 1, "ai-r0", "10:00:00", "10:30:00"),
          ended("emp-ai", 2, "ai-r1", "10:40:00", "11:00:00", "failed", "provider_outage"),
          ended("emp-ai", 3, "ai-r2", "11:05:00", "11:10:00", "failed", "timeout"),
          ended("emp-ai", 4, "ai-r3", "11:15:00", "11:20:00", "failed", "provider_outage"),
          health("emp-ai", 5, "11:59:00")]
    # AI failing yellow: provider pause, auto-retry at until
    pause = {"reason": "provider", "kind": "outage", "until": DAY + "12:30:00Z"}
    e += [seen("emp-prov"), health("emp-prov", 1, "11:40:00"), health("emp-prov", 2, "11:50:00", paused=pause),
          health("emp-prov", 3, "11:59:00", paused=pause)]
    # stuck: alive, idle, 2 waking inputs waiting since 11:40 (> stuck_inbox_min 15)
    e += [seen("emp-stuck"), health("emp-stuck", 1, "11:59:00", pending=2, oldest=DAY + "11:40:00Z")]
    # stuck: a session open since 11:00 (> stuck_run_min 45)
    e += [seen("emp-run"), started("emp-run", 1, "run-r1", "11:00:00"), health("emp-run", 2, "11:59:00")]
    # working, with an owner question open (sorts first)
    e += [seen("emp-work"), work("emp-work", 1, "ww", "ready", "11:00:00"),
          started("emp-work", 2, "work-r1", "11:55:00"), health("emp-work", 3, "11:59:00"),
          asked("emp-work", 4, "qw", "owner", "human", "11:56:00", "ww")]
    # idle green since its last session ended
    e += [seen("emp-idle"), ended("emp-idle", 1, "idle-r1", "11:00:00", "11:30:00"), health("emp-idle", 2, "11:59:00")]
    # idle yellow: daily limit
    daily = {"reason": "daily_limit", "kind": None, "until": "2026-12-04T00:00:00Z"}
    e += [seen("emp-daily"), health("emp-daily", 1, "11:30:00", paused=daily), health("emp-daily", 2, "11:59:00", paused=daily)]
    # agent-to-agent wait: waiting 3 h on a question to another employee
    e += [seen("emp-a2a"), work("emp-a2a", 1, "wa", "waiting", "09:00:00", waiting_for="answer from emp-idle",
                                waiting_on=["qa"]),
          asked("emp-a2a", 2, "qa", "emp-idle", "employee", "09:00:00", "wa"), health("emp-a2a", 3, "11:59:00")]
    # v1-only client
    e += [seen("emp-v1", v=1)]
    # F1: one alive=false pass (after a true one) is not down; null never counts
    e += [seen("emp-once"), health("emp-once", 1, "11:58:00"), health("emp-once", 2, "11:59:00", alive=False)]
    e += [seen("emp-null"), health("emp-null", 1, "11:58:00", alive=None, how="none"),
          health("emp-null", 2, "11:59:00", alive=None, how="none")]
    return e


def received_at(event):
    text = event["occurred_at"]
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


EXPECTED = {
    "emp-down": ("down", "red", "down: worker not running", DAY + "11:57:00.000000Z"),
    "emp-stale": ("down", "red", "down: no reports since 2026-12-03 11:40Z", DAY + "11:40:00.000000Z"),
    "emp-ai": ("ai_failing", "red", "AI failing: last 3 sessions failed (provider_outage)", DAY + "11:00:00.000000Z"),
    "emp-prov": ("ai_failing", "yellow", "AI failing: provider outage, retrying at 2026-12-03 12:30Z",
                 DAY + "11:50:00.000000Z"),
    "emp-stuck": ("stuck", "red", "stuck: 2 inputs waiting since 2026-12-03 11:40Z", DAY + "11:40:00.000000Z"),
    "emp-run": ("stuck", "red", "stuck: session open since 2026-12-03 11:00Z", DAY + "11:00:00.000000Z"),
    "emp-work": ("working", "green", "working", DAY + "11:55:00.000000Z"),
    "emp-idle": ("idle", "green", "idle", DAY + "11:30:00.000000Z"),
    "emp-daily": ("idle", "yellow", "idle: daily limit until 2026-12-04 00:00Z", DAY + "11:30:00.000000Z"),
    "emp-a2a": ("idle", "green", "idle", DAY + "11:59:00.000000Z"),
    "emp-v1": ("unknown", "grey", "health unknown (client v1)", None),
    "emp-once": ("idle", "green", "idle", DAY + "11:58:00.000000Z"),
    "emp-null": ("idle", "green", "idle", DAY + "11:58:00.000000Z"),
}


class ContractV2Test(unittest.TestCase):
    def check(self, obj):
        return validate_line(json.dumps(obj))

    def rejected(self, obj, needle):
        with self.assertRaises(ContractError) as ctx:
            self.check(obj)
        self.assertIn(needle, str(ctx.exception))

    def test_t1_health_is_v2_only_and_strict(self):
        h = health("emp-a", 1, "11:00:00", paused={"reason": "provider", "kind": "quota", "until": DAY + "12:00:00Z"},
                   pending=3, oldest=DAY + "10:00:00Z")
        out = self.check(h)
        self.assertEqual(out["data"]["paused"]["kind"], "quota")
        self.assertEqual(out["data"]["inbox_oldest_at"], DAY + "10:00:00.000000Z")
        self.rejected(dict(h, v=1), "schema: type not in")
        for field, value, needle in (("alive", 1, "must be true or false"), ("alive", "yes", "true or false"),
                                     ("alive_how", "flock", "not in"), ("inbox_pending", -1, "below 0"),
                                     ("inbox_pending", None, "missing"), ("observed_at", None, "missing"),
                                     ("error", "text", "unknown field data.error"),
                                     ("paused", {"reason": "tired"}, "not in"),
                                     ("paused", {"reason": "other", "note": "x"}, "unknown field data.paused.note")):
            bad = json.loads(json.dumps(h))
            bad["data"][field] = value
            self.rejected(bad, needle)
        # alive null (could not tell) and absent optionals are fine
        h2 = health("emp-a", 2, "11:00:00", alive=None, how="none")
        self.assertIsNone(self.check(h2)["data"]["alive"])

    def test_t3_run_failure_is_v2_only(self):
        ok = ended("emp-a", 1, "r1", "10:00:00", "10:10:00", "failed", "timeout")
        self.assertEqual(self.check(ok)["data"]["failure"], "timeout")
        self.rejected(dict(ok, v=1), "unknown field data.failure")
        bad = json.loads(json.dumps(ok))
        bad["data"]["failure"] = "Claude session exceeded 30 min"
        self.rejected(bad, "not in")
        # v1 run.ended unchanged; v2 run.ended without failure is accepted (null)
        self.check(ended("emp-a", 2, "r2", "10:00:00", "10:10:00", v=1))
        self.assertIsNone(self.check(ended("emp-a", 3, "r3", "10:00:00", "10:10:00"))["data"]["failure"])


class NowV2Test(ServerCase):
    def setUp(self):
        super(NowV2Test, self).setUp()
        self.tokens = self.tenant("H", sources=())
        self.store = self.open_store(self.tokens["tenant"])
        self.load(fixture_h())

    def load(self, events):
        for event in events:
            result = self.store.ingest([json.dumps(event)], event["source"], received_at(event))
            self.assertEqual(result["rejected"], [], event["id"])

    def now(self):
        return self.get_json(self.tokens["read"], "/v1/now.json")

    def states(self, now=None):
        now = now or self.now()
        return {c["employee"]: (c["health"]["state"], c["health"]["level"], c["health"]["reason"],
                                c["health"]["since"]) for c in now["employees"]}

    def setting(self, key, value):
        self.store.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))

    def test_t4_fixture_h_states_reasons_since(self):
        self.maxDiff = None
        self.assertEqual(self.states(), EXPECTED)

    def test_t4_detail_has_only_observations(self):
        cards = {c["employee"]: c for c in self.now()["employees"]}
        self.assertEqual(cards["emp-prov"]["health"]["detail"], {
            "alive": True, "paused": {"reason": "provider", "kind": "outage", "until": DAY + "12:30:00.000000Z"},
            "inbox_pending": 0, "inbox_oldest_at": None, "last_report_at": DAY + "11:59:00.000000Z"})
        self.assertIsNone(cards["emp-null"]["health"]["detail"]["alive"])

    def test_t5_each_threshold_moves_only_its_boundary(self):
        base = self.states()
        cases = [("health_stale_min", 30, "emp-stale", ("idle", "green", "idle", DAY + "11:40:00.000000Z")),
                 ("ai_fail_runs", 4, "emp-ai", ("idle", "green", "idle", DAY + "11:20:00.000000Z")),
                 ("stuck_inbox_min", 30, "emp-stuck", ("idle", "green", "idle", DAY + "11:59:00.000000Z")),
                 ("stuck_run_min", 90, "emp-run", ("working", "green", "working", DAY + "11:00:00.000000Z"))]
        for key, value, who, verdict in cases:
            self.setting(key, value)
            got = self.states()
            want = dict(base, **{who: verdict})
            self.assertEqual(got, want, key)
            self.store.conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        # and the other side of each boundary: a tighter threshold turns a green row red
        self.setting("stuck_inbox_min", 1)
        self.load([health("emp-idle", 9, "11:59:30", pending=1, oldest=DAY + "11:57:00Z")])
        self.assertEqual(self.states()["emp-idle"][0], "stuck")
        # a report exactly N minutes old is not stale yet; older is
        self.setting("health_stale_min", 1)
        got = self.states()
        self.assertEqual(got["emp-a2a"][0], "idle")  # last report 11:59:00, now 12:00:00
        self.assertEqual(got["emp-stale"][2], "down: no reports since 2026-12-03 11:40Z")
        self.load([health("emp-null", 3, "11:58:59", alive=None, how="none")])  # older than the 11:59 one: no change
        self.setting("health_stale_min", 2)
        self.assertEqual(self.states()["emp-null"][0], "idle")

    def test_t5_bad_setting_keeps_default(self):
        self.setting("ai_fail_runs", "many")
        self.assertEqual(self.states(), EXPECTED)

    def test_t6_since_follows_transitions(self):
        # emp-prov: provider pause ends -> idle green, since the session it ran after the pause
        self.load([ended("emp-prov", 4, "p-r1", "11:59:10", "11:59:40"), health("emp-prov", 5, "11:59:50")])
        self.assertEqual(self.states()["emp-prov"], ("idle", "green", "idle", DAY + "11:59:40.000000Z"))
        # emp-once: a second alive=false pass -> down since the first false one
        self.load([health("emp-once", 3, "11:59:30", alive=False)])
        self.assertEqual(self.states()["emp-once"], ("down", "red", "down: worker not running",
                                                     DAY + "11:59:00.000000Z"))
        # emp-ai: a finished run breaks the streak
        self.load([ended("emp-ai", 6, "ai-r4", "11:30:00", "11:40:00")])
        self.assertEqual(self.states()["emp-ai"][0], "idle")

    def test_t6_rebuild_in_any_order_gives_same_view(self):
        before = self.now()
        for seed in (1, 2, 3):
            self.store.rebuild(order=lambda ids, seed=seed: random.Random(seed).sample(ids, len(ids)))
            self.assertEqual(self.now(), before, "seed %d" % seed)

    def test_t6_orphan_session_start_is_not_the_current_session(self):
        # a run.started whose end never came, followed by a later ended run (worker crashed, restarted): not stuck
        self.load([started("emp-idle", 8, "orphan", "10:00:00")])
        self.assertEqual(self.states()["emp-idle"], EXPECTED["emp-idle"])
        # an open start after the last end is the session
        self.load([started("emp-idle", 9, "live", "11:58:00")])
        self.assertEqual(self.states()["emp-idle"], ("working", "green", "working", DAY + "11:58:00.000000Z"))

    def test_t6_a_paused_employee_is_not_stuck_on_its_inbox(self):
        # the daily limit holds inputs back on purpose: still idle (yellow), not stuck
        daily = {"reason": "daily_limit", "kind": None, "until": "2026-12-04T00:00:00Z"}
        self.load([health("emp-daily", 3, "11:59:30", paused=daily, pending=4, oldest=DAY + "10:00:00Z")])
        self.assertEqual(self.states()["emp-daily"][:2], ("idle", "yellow"))
        self.load([health("emp-daily", 4, "11:59:45", pending=4, oldest=DAY + "10:00:00Z")])  # pause lifted
        self.assertEqual(self.states()["emp-daily"][0], "stuck")

    def test_t7_agent_wait_after_threshold_human_always(self):
        cards = {c["employee"]: c for c in self.now()["employees"]}
        self.assertEqual([q["question_id"] for q in cards["emp-a2a"]["agent_waits"]], ["qa"])
        self.assertEqual(cards["emp-a2a"]["agent_waits"][0]["age_s"], 3 * 3600)
        self.assertEqual(cards["emp-a2a"]["oldest_blocker"]["on"], "agent")
        self.assertEqual([q["question_id"] for q in cards["emp-work"]["owner_questions"]], ["qw"])
        self.setting("a2a_after_min", 240)
        cards = {c["employee"]: c for c in self.now()["employees"]}
        self.assertEqual(cards["emp-a2a"]["agent_waits"], [])
        self.assertEqual(cards["emp-a2a"]["oldest_blocker"]["on"], "agent")  # the label does not wait
        self.assertEqual([q["question_id"] for q in cards["emp-work"]["owner_questions"]], ["qw"])

    def test_t7_agent_wait_turns_the_row_amber_and_lifts_it(self):
        # r1 (Codex F1): past a2a_after_min the row turns amber (row_level yellow) while the health badge stays the
        # agent's own; it sorts above healthy rows, below red rows and rows that need a human.
        def view():
            cards = self.now()["employees"]
            return cards, {c["employee"]: c for c in cards}
        cards, by = view()
        self.assertEqual((by["emp-a2a"]["health"]["level"], by["emp-a2a"]["row_level"]), ("green", "yellow"))
        for c in cards:
            if c["employee"] != "emp-a2a":
                self.assertEqual(c["row_level"], c["health"]["level"], c["employee"])
        order = [c["employee"] for c in cards]
        i = order.index("emp-a2a")
        for c in cards[:i]:
            self.assertTrue(c["health"]["level"] in ("red", "yellow") or c["needs_human"] or c["owner_questions"],
                            (c["employee"], order))
        for c in cards[i + 1:]:
            self.assertFalse(c["health"]["level"] == "red" or c["needs_human"] or c["owner_questions"],
                             (c["employee"], order))
        healthy_below = [c["employee"] for c in cards[i + 1:] if c["health"]["level"] == "green"]
        self.assertTrue(healthy_below, order)
        # emp-early waits (free text) since 08:00, before emp-a2a's 09:00, so the v1 order alone would put it first;
        # emp-late is green but needs a human (its wake is overdue), so it stays above the amber row (mutants m21, m22)
        late = work("emp-late", 1, "wl", "waiting", "08:30:00", waiting_for="the release window")
        late["data"]["wake_at"] = DAY + "10:00:00Z"
        self.load([seen("emp-early"), work("emp-early", 1, "we", "waiting", "08:00:00", waiting_for="Monday"),
                   health("emp-early", 2, "11:59:00"), seen("emp-late"), late, health("emp-late", 2, "11:59:00")])
        cards, by = view()
        order = [c["employee"] for c in cards]
        self.assertEqual((by["emp-early"]["row_level"], by["emp-early"]["needs_human"]), ("green", False))
        self.assertEqual((by["emp-late"]["row_level"], by["emp-late"]["needs_human"]), ("green", True))
        self.assertLess(order.index("emp-late"), order.index("emp-a2a"), order)
        self.assertLess(order.index("emp-a2a"), order.index("emp-early"), order)
        # under the threshold the row is plain green again, sorted among the healthy rows
        self.setting("a2a_after_min", 240)
        cards, by = view()
        self.assertEqual(by["emp-a2a"]["row_level"], "green")
        self.assertEqual(by["emp-a2a"]["agent_waits"], [])

    def test_t7_red_or_yellow_health_keeps_its_own_row_level_with_an_agent_wait(self):
        self.load([health("emp-a2a", 4, "11:59:30", alive=False), health("emp-a2a", 5, "11:59:45", alive=False)])
        by = {c["employee"]: c for c in self.now()["employees"]}
        self.assertEqual(by["emp-a2a"]["health"]["level"], "red")
        self.assertEqual(by["emp-a2a"]["row_level"], "red")
        self.assertTrue(by["emp-a2a"]["agent_waits"])

    def test_t7_free_text_blocker_is_unclassified(self):
        self.load([work("emp-idle", 7, "wi", "waiting", "11:00:00", waiting_for="David installs the kit")])
        cards = {c["employee"]: c for c in self.now()["employees"]}
        blocker = cards["emp-idle"]["oldest_blocker"]
        self.assertEqual((blocker["waiting_for"], blocker["on"]), ("David installs the kit", "unclassified"))

    def test_t8_sort_human_then_red_then_yellow_then_rest(self):
        order = [c["employee"] for c in self.now()["employees"]]
        levels = [EXPECTED[e][1] for e in order]
        self.assertEqual(order[0], "emp-work")  # the owner question outranks every colour
        rest = levels[1:]
        tier = {"red": 0, "yellow": 1}
        self.assertEqual([tier.get(x, 2) for x in rest], sorted(tier.get(x, 2) for x in rest), order)
        self.assertIn("emp-v1", order[-6:])

    def test_t9_v1_only_is_unknown_never_red(self):
        card = [c for c in self.now()["employees"] if c["employee"] == "emp-v1"][0]
        self.assertEqual((card["health"]["state"], card["health"]["level"]), ("unknown", "grey"))
        # even with a stale v1 report and an old open run, health stays unknown (v1 state shows the run)
        self.load([env("emp-v1", 1, "run.started", {"run_id": "v1-r", "started_at": DAY + "08:00:00Z",
                                                    "work_ids": []}, v=1, at=DAY + "08:00:00Z")])
        card = [c for c in self.now()["employees"] if c["employee"] == "emp-v1"][0]
        self.assertEqual((card["health"]["level"], card["state"]), ("grey", "unknown"))

    def test_t9_pre_v2_tenant_file_gains_tables(self):
        from telemetry.store import TenantStore
        self.store.conn.executescript("DROP TABLE health; DROP TABLE run_failure;")
        again = TenantStore(self.data_dir, self.tokens["tenant"])
        self.addCleanup(again.close)
        names = {r[0] for r in again.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertTrue({"health", "run_failure"} <= names)
        again.rebuild()
        self.assertEqual(self.states(), EXPECTED)

    def test_ingest_over_http_v2(self):
        tokens = self.tenant("H2", sources=("emp-h",))
        body = "\n".join(json.dumps(e) for e in (seen("emp-h"), health("emp-h", 1, "11:59:00"))) + "\n"
        from tests.helpers import bearer, call
        resp = call(self.app, "POST", "/v1/ingest", body, bearer(tokens["emp-h"]))
        self.assertEqual(resp.json(), {"accepted": 2, "duplicate": 0, "rejected": []})
        now = self.get_json(tokens["read"], "/v1/now.json")
        self.assertEqual(now["employees"][0]["health"]["state"], "idle")
        self.assertEqual(CLOCK.isoformat(), "2026-12-03T12:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
