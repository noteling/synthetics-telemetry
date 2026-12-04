"""Plain-language slice 3 (Codex rulings 12-04 after David's look at the live Status page: "almost good enough").

S1  Each card splits in two. System: the health badge and one plain reason only (Running / Down / AI failing /
    Stuck / Paused). Work: what it is doing. The red "needs a person" tag is gone from the card head.
S2  Work line: "Working on <assignment>" with its state: "working now", "waiting on <names>" (a question to the
    viewer reads "you"), "next step <when>" (a dated wait with no question), "waiting: <its reason>" (text only),
    or "Idle". The assignment shown: a running session's own works first; else the one recent sessions focused on
    (share of each session, newer sessions count double); else the newest of last update and last session on it.
    A bookkeeping session spread over many works, or a later bulk retitle, does not move the card. Idle when there is no open assignment or the
    newest has not moved for over 24 h.
S3  "For you" becomes "Your to-dos": one line per open question to the viewer, "Answer <asker>'s question in
    Telegram (asked <age>) — unlocks: <the question's assignment> — holds up the work above" only when the shown
    assignment waits on that question, else "— not holding up current work". No card says "blocked".
S4  A to-do line uses the assignment's current title (a later retitle wins).
"""
import json
import re
import unittest

from tests.helpers import ServerCase, call
from tests.test_now_v2 import DAY, asked, env, health, received_at
from tests.test_plain_pages import ID_LIKE, visible

DOTS = ("\U0001f534", "\U0001f7e1", "\U0001f7e2", "\u26aa")

TOP = "work-1000aaaa1000aaaa1000aaaa1000aaaa"
PORTAL = "work-2000aaaa2000aaaa2000aaaa2000aaaa"
CLICK = "work-3000aaaa3000aaaa3000aaaa3000aaaa"
RELAY = "work-1000bbbb1000bbbb1000bbbb1000bbbb"
CAMERA = "work-2000bbbb2000bbbb2000bbbb2000bbbb"
SHIP = "work-1000cccc1000cccc1000cccc1000cccc"
SPLIT = "work-1000dddd1000dddd1000dddd1000dddd"
SWEEP = "work-2000dddd2000dddd2000dddd2000dddd"
RECOUNT = "work-1000eeee1000eeee1000eeee1000eeee"
FINISHED = "work-1000ffff1000ffff1000ffff1000ffff"
OLDWORK = "work-1000abab1000abab1000abab1000abab"
EARLY = "work-1000cdcd1000cdcd1000cdcd1000cdcd"
LATEWORK = "work-2000cdcd2000cdcd2000cdcd2000cdcd"
DOWNWORK = "work-1000efef1000efef1000efef1000efef"
REVIVED = "work-3000abab3000abab3000abab3000abab"
DUE = "work-1000fefe1000fefe1000fefe1000fefe"
GX, GY, GZ, GW = ("work-%d000a1a1%d000a1a1%d000a1a1%d000a1a1" % (n, n, n, n) for n in (1, 2, 3, 4))


def job(employee, n, work_id, title, status, at, priority=50, waiting_for=None, waiting_on=None, wake_at=None):
    data = {"work_id": work_id, "title": title, "status": status, "kind": "assignment", "priority": priority,
            "waiting_for": waiting_for, "waiting_on": waiting_on, "updated_at": at}
    if wake_at:
        data["wake_at"] = wake_at
    return env(employee, n, "work.upsert", data, at=at)


def person(eid, name, kind="employee"):
    return env(eid, 0, "employee.seen", {"name": name, "role": None, "kind": kind}, at=DAY + "08:00:00Z")


def run_started(employee, n, run, start, work_ids):
    return env(employee, n, "run.started", {"run_id": run, "started_at": DAY + start + "Z", "work_ids": work_ids},
               at=DAY + start + "Z")


def run_ended(employee, n, run, start, end, work_ids):
    return env(employee, n, "run.ended", {"run_id": run, "started_at": DAY + start + "Z", "ended_at": DAY + end + "Z",
                                          "outcome": "finished", "cost_usd": 1.0, "work_ids": work_ids,
                                          "attribution": "recorded", "failure": None}, at=DAY + end + "Z")


def fixture():
    e = [person("david", "David", "human"), person("ann", "Ann", "human")]
    # Codex: the top-priority work is old; the portal (asked Vesper) moved last; the click work was retitled
    e += [person("emp-codex", "Codex"),
          job("emp-codex", 1, TOP, "Top priority: see hear speak act", "waiting", DAY + "06:00:00Z", priority=100,
              waiting_for="David's time slot", waiting_on=["qc"]),
          job("emp-codex", 2, CLICK, "RW-1 Glance old title here", "waiting", DAY + "08:00:00Z", priority=1,
              waiting_for="David's time slot", waiting_on=["qc"]),
          asked("emp-codex", 3, "qc", "david", "human", "09:00:00", CLICK),
          job("emp-codex", 4, CLICK, "First live test click", "waiting", DAY + "11:30:00Z", priority=1,
              waiting_for="David's time slot", waiting_on=["qc"]),
          job("emp-codex", 5, PORTAL, "Admin portal status split", "waiting", DAY + "11:50:00Z", priority=85,
              waiting_for="Vesper builds the split", waiting_on=["qv"]),
          asked("emp-codex", 6, "qv", "emp-vesper", "employee", "11:50:00", PORTAL),
          run_ended("emp-codex", 7, "run-c1", "11:00:00", "11:20:00", [PORTAL]),
          run_ended("emp-codex", 8, "run-c2", "11:30:00", "11:45:00", [PORTAL]),
          # a later bookkeeping session touches every open work and retitles the old top-priority one last
          run_ended("emp-codex", 9, "run-c3", "11:52:00", "11:56:00", [TOP, CLICK, PORTAL]),
          job("emp-codex", 10, TOP, "Top priority: see hear speak act", "waiting", DAY + "11:57:00Z", priority=100,
              waiting_for="David's time slot", waiting_on=["qc"]),
          health("emp-codex", 11, "11:59:00")]
    # Quill: two priority-50 waits; the relay one sorts first by ID but the camera one moved last
    e += [person("emp-quill", "Quill"),
          job("emp-quill", 1, RELAY, "Relay follow-up from Monday", "waiting", "2026-12-01T10:00:00Z",
              waiting_for="Operator outcome on the copies"),
          job("emp-quill", 2, CAMERA, "Avatar and virtual camera", "waiting", DAY + "11:30:00Z",
              waiting_for="Camera parked until the walkthrough"),
          health("emp-quill", 3, "11:59:00")]
    # Rowan: its only assignment waits on a question to David
    e += [person("emp-rowan", "Rowan"),
          job("emp-rowan", 1, SHIP, "Ship the relay release", "waiting", DAY + "11:00:00Z",
              waiting_for="David: ship the relay?", waiting_on=["qr"]),
          asked("emp-rowan", 2, "qr", "david", "human", "11:00:00", SHIP),
          health("emp-rowan", 3, "11:59:00")]
    # Vesper: a session is open on the split; a dated sweep moved later but is not what the session works on
    e += [person("emp-vesper", "Vesper"),
          job("emp-vesper", 1, SPLIT, "Status split build", "ready", DAY + "11:54:00Z", priority=85),
          run_started("emp-vesper", 2, "run-v1", "11:55:00", [SPLIT]),
          job("emp-vesper", 3, SWEEP, "Daily coverage sweep", "waiting", DAY + "11:58:00Z", priority=3,
              waiting_for="next sweep tomorrow", wake_at="2026-12-04T12:30:00Z"),
          health("emp-vesper", 4, "11:59:00")]
    # Lee: a dated wait, no question
    e += [person("emp-lee", "Lee"),
          job("emp-lee", 1, RECOUNT, "Recount after the weekend", "waiting", DAY + "09:00:00Z",
              waiting_for="recount due", wake_at="2026-12-06T12:00:00Z"),
          health("emp-lee", 2, "11:59:00")]
    # Kim: nothing open
    e += [person("emp-kim", "Kim"),
          job("emp-kim", 1, FINISHED, "A finished thing", "done", DAY + "10:00:00Z"),
          health("emp-kim", 2, "11:59:00")]
    # Pat: its only open assignment has not moved for 2 days
    e += [person("emp-pat", "Pat"),
          job("emp-pat", 1, OLDWORK, "Parked plan from Monday", "waiting", "2026-12-01T09:00:00Z",
              waiting_for="nothing new"),
          health("emp-pat", 2, "11:59:00")]
    # Sam: the older-updated work had the latest finished session
    e += [person("emp-sam", "Sam"),
          job("emp-sam", 1, EARLY, "Early updated work", "waiting", DAY + "08:00:00Z", waiting_for="review"),
          job("emp-sam", 2, LATEWORK, "Later updated work", "waiting", DAY + "09:00:00Z", waiting_for="review"),
          run_ended("emp-sam", 3, "run-s1", "10:30:00", "11:00:00", [EARLY]),
          health("emp-sam", 4, "11:59:00")]
    # Dee: worker down (two alive=false passes) while its assignment is open
    e += [person("emp-dee", "Dee"),
          job("emp-dee", 1, DOWNWORK, "Write the release notes", "ready", DAY + "11:00:00Z"),
          health("emp-dee", 2, "11:58:00", alive=False),
          health("emp-dee", 3, "11:59:00", alive=False)]
    # mutant guards (run2): Max's old work had a session today, so it is not idle; Ola's dated wait is past due;
    # Codex's old top-priority work has a slow agent wait that is not on the shown work; Dee's ready work has a
    # question to David that therefore holds nothing up; Gus's newest session is spread over three works
    e += [person("emp-max", "Max"),
          job("emp-max", 1, REVIVED, "Revived old plan", "waiting", "2026-12-01T09:00:00Z", waiting_for="review"),
          run_ended("emp-max", 2, "run-m1", "10:00:00", "10:30:00", [REVIVED]),
          health("emp-max", 3, "11:59:00")]
    e += [person("emp-ola", "Ola"),
          job("emp-ola", 1, DUE, "Check the nightly build", "waiting", DAY + "08:00:00Z", waiting_for="nightly",
              wake_at=DAY + "10:00:00Z"),
          health("emp-ola", 2, "11:59:00")]
    e += [asked("emp-codex", 20, "qa", "emp-lee", "employee", "06:30:00", TOP),
          asked("emp-dee", 4, "qd", "david", "human", "11:10:00", DOWNWORK)]
    e += [person("emp-gus", "Gus")] + [
        job("emp-gus", i + 1, w, "Gus work number %d" % (i + 1), "waiting", DAY + "08:00:00Z", waiting_for="review")
        for i, w in enumerate((GX, GY, GZ, GW))] + [
        run_ended("emp-gus", 5, "run-g1", "09:00:00", "10:00:00", [GX]),
        run_ended("emp-gus", 6, "run-g2", "10:30:00", "11:00:00", [GY, GZ, GW]),
        health("emp-gus", 7, "11:59:00")]
    return e


class PlainStatus3Test(ServerCase):
    def setUp(self):
        super(PlainStatus3Test, self).setUp()
        self.t = self.tenant("S", sources=())
        store = self.open_store(self.t["tenant"])
        for event in fixture():
            r = store.ingest([json.dumps(event)], event["source"], received_at(event))
            self.assertFalse(r["rejected"], (event["id"], r))
        self.cookies = {}

    def page(self, path, login="ann"):
        if login not in self.cookies:
            self.cookies[login] = self.viewer(self.t["tenant"], login)
        resp = call(self.app, "GET", path, headers={"Cookie": self.cookies[login]})
        self.assertEqual(resp.code, 200, path)
        return resp.body.decode("utf-8")

    def cards(self, login="ann"):
        body = self.page("/", login)
        return {re.search(r'<span class="name">([^<]+)</span>', card).group(1): card
                for card in re.findall(r'<article class="card \w+">(.*?)</article>', body)}

    def dd(self, card, label):
        m = re.search(r"<dt>%s</dt><dd>(.*?)</dd>" % re.escape(label), card, re.S)
        return None if m is None else visible(m.group(1))

    def system(self, card):
        m = re.search(r'<div class="system">(.*?)</div>', card, re.S)
        return None if m is None else " ".join(w for w in visible(m.group(1)).split() if w not in DOTS)

    def now(self):
        return {c["employee"]: c for c in self.get_json(self.t["read"], "/v1/now.json")["employees"]}

    # ---- S1 ---------------------------------------------------------------------------------------------------
    def test_s1_every_card_has_a_system_line_and_a_work_line(self):
        for login in ("david", "ann"):
            for name, card in self.cards(login).items():
                self.assertIsNotNone(self.system(card), (login, name))
                self.assertIsNotNone(self.dd(card, "Work"), (login, name))
                self.assertLess(card.index('<div class="system">'), card.index("<dt>Work</dt>"), name)

    def test_s1_system_line_is_health_only(self):
        cards = self.cards("david")
        self.assertEqual(self.system(cards["Codex"]), "System Running")
        self.assertEqual(self.system(cards["Vesper"]), "System Running")
        self.assertTrue(self.system(cards["Dee"]).startswith("System Down"), self.system(cards["Dee"]))
        for name, card in cards.items():
            sys_text = self.system(card)
            for word in ("question", "person", "Waiting", "waiting", "Working on"):
                self.assertNotIn(word, sys_text, (name, sys_text))

    def test_s1_needs_a_person_tag_is_gone(self):
        for login in ("david", "ann"):
            self.assertNotIn("needs a person", self.page("/", login))

    def test_s1_down_card_still_says_what_it_works_on(self):
        self.assertEqual(self.dd(self.cards()["Dee"], "Work"), "Working on Write the release notes — to do")

    # ---- S2 ---------------------------------------------------------------------------------------------------
    def test_s2_shows_the_most_recently_moved_assignment_not_the_top_priority(self):
        cards = self.cards()
        self.assertTrue(self.dd(cards["Codex"], "Work").startswith("Working on Admin portal status split"))
        self.assertNotIn("Top priority", visible(cards["Codex"]))
        self.assertTrue(self.dd(cards["Quill"], "Work").startswith("Working on Avatar and virtual camera"))
        self.assertNotIn("Relay follow-up", visible(cards["Quill"]))

    def test_s2_an_open_session_shows_its_own_work(self):
        self.assertEqual(self.dd(self.cards()["Vesper"], "Work"), "Working on Status split build — working now")

    def test_s2_a_bookkeeping_session_or_retitle_does_not_move_the_card(self):
        cards = self.now()
        self.assertEqual(cards["emp-codex"]["work"]["work_id"], PORTAL)  # focus 1/3 + 1/2 + 1/4 beats 1/3 + 0
        store = self.open_store(self.t["tenant"])
        for event in (run_ended("emp-codex", 13, "run-c4", "11:57:00", "11:58:00", [TOP]),):
            self.assertFalse(store.ingest([json.dumps(event)], event["source"], received_at(event))["rejected"])
        self.assertEqual(self.now()["emp-codex"]["work"]["work_id"], TOP)  # one full newest session moves it

    def test_s2_a_finished_session_counts_as_activity(self):
        self.assertTrue(self.dd(self.cards()["Sam"], "Work").startswith("Working on Early updated work"))

    def test_s2_waiting_on_an_agent_names_it(self):
        self.assertEqual(self.dd(self.cards()["Codex"], "Work"),
                         "Working on Admin portal status split — waiting on Vesper")

    def test_s2_waiting_on_the_viewer_reads_you(self):
        self.assertEqual(self.dd(self.cards("david")["Rowan"], "Work"),
                         "Working on Ship the relay release — waiting on you")
        self.assertEqual(self.dd(self.cards("ann")["Rowan"], "Work"),
                         "Working on Ship the relay release — waiting on David")

    def test_s2_dated_wait_says_when(self):
        self.assertEqual(self.dd(self.cards()["Lee"], "Work"),
                         "Working on Recount after the weekend — next step in 3 days")

    def test_s2_text_wait_gives_its_reason(self):
        self.assertEqual(self.dd(self.cards()["Quill"], "Work"),
                         "Working on Avatar and virtual camera — waiting: Camera parked until the walkthrough")

    def test_s2_idle_only_with_nothing_moving(self):
        cards = self.cards()
        self.assertEqual(self.dd(cards["Kim"], "Work"), "Idle — no open assignment")
        self.assertEqual(self.dd(cards["Pat"], "Work"), "Idle — no open assignment has moved for 2 days")
        for name in ("Codex", "Quill", "Rowan", "Vesper", "Lee", "Sam", "Dee"):
            self.assertFalse(self.dd(cards[name], "Work").startswith("Idle"), name)

    def test_s2_json_work(self):
        cards = self.now()
        self.assertEqual(cards["emp-codex"]["work"]["work_id"], PORTAL)
        self.assertEqual(cards["emp-codex"]["work"]["state"], "waiting_on")
        self.assertEqual(cards["emp-codex"]["work"]["on"], ["emp-vesper"])
        self.assertEqual(cards["emp-quill"]["work"]["work_id"], CAMERA)
        self.assertEqual(cards["emp-vesper"]["work"]["state"], "working")
        self.assertEqual(cards["emp-sam"]["work"]["work_id"], EARLY)
        self.assertEqual(cards["emp-kim"]["work"]["state"], "idle")
        self.assertIsNone(cards["emp-kim"]["work"]["work_id"])
        self.assertEqual(cards["emp-pat"]["work"]["state"], "idle")
        self.assertEqual(cards["emp-pat"]["work"]["work_id"], OLDWORK)

    def test_s2_a_recent_session_keeps_an_old_work_from_idle(self):
        self.assertEqual(self.dd(self.cards()["Max"], "Work"), "Working on Revived old plan — waiting: review")

    def test_s2_a_past_due_date_says_so(self):
        self.assertEqual(self.dd(self.cards()["Ola"], "Work"), "Working on Check the nightly build — next step was due 2 h ago")

    def test_s2_a_slow_reply_on_another_work_stays_off_the_card(self):
        self.assertEqual([q["work_id"] for q in self.now()["emp-codex"]["agent_waits"]], [TOP])
        card = self.cards()["Codex"]
        self.assertNotIn("slow reply", card)
        self.assertIn('<article class="card green">', self.page("/").split('<span class="name">Codex</span>')[0][-60:])

    def test_s2_a_spread_session_counts_by_its_share(self):
        self.assertEqual(self.now()["emp-gus"]["work"]["work_id"], GX)  # 1/2 beats 1/3 from the newer, spread one

    # ---- S3 ---------------------------------------------------------------------------------------------------
    def test_s3_todo_line_says_what_and_what_it_unlocks(self):
        self.assertEqual(self.dd(self.cards("david")["Codex"], "Your to-dos"),
                         "Answer Codex's question in Telegram (asked 3 h ago) — unlocks: First live test click"
                         " — not holding up current work")

    def test_s3_todo_holds_up_only_the_shown_work(self):
        self.assertEqual(self.dd(self.cards("david")["Rowan"], "Your to-dos"),
                         "Answer Rowan's question in Telegram (asked 1 h ago) — unlocks: Ship the relay release"
                         " — holds up the work above")

    def test_s3_one_line_per_question(self):
        store = self.open_store(self.t["tenant"])
        event = asked("emp-codex", 12, "qc2", "david", "human", "11:00:00", PORTAL)
        self.assertFalse(store.ingest([json.dumps(event)], event["source"], received_at(event))["rejected"])
        card = self.cards("david")["Codex"]
        items = re.findall(r"<li>(.*?)</li>", re.search(r"<dt>Your to-dos</dt><dd>(.*?)</dd>", card, re.S).group(1))
        self.assertEqual([visible(i) for i in items], [
            "Answer Codex's question in Telegram (asked 3 h ago) — unlocks: First live test click"
            " — not holding up current work",
            "Answer Codex's question in Telegram (asked 1 h ago) — unlocks: Admin portal status split"
            " — holds up the work above"])

    def test_s3_a_question_on_ready_work_holds_nothing_up(self):
        self.assertEqual([(t["work_id"], t["holds_up"]) for t in self.now()["emp-dee"]["todos"]], [(DOWNWORK, False)])

    def test_s3_nothing_for_another_viewer(self):
        cards = self.cards("ann")
        for name in ("Codex", "Rowan", "Quill"):
            self.assertEqual(self.dd(cards[name], "Your to-dos"), "Nothing needed from you.", name)
        self.assertNotIn("<dt>For you</dt>", self.page("/", "david"))

    def test_s3_no_card_says_blocked(self):
        for login in ("david", "ann"):
            text = self.page("/", login)
            self.assertNotIn("<dt>Blocked</dt>", text)
            self.assertNotRegex(visible(text), r"(?i)\bblock")

    def test_s3_json_todos(self):
        cards = self.now()
        todos = cards["emp-rowan"]["todos"]
        self.assertEqual([(t["to"], t["work_id"], t["holds_up"]) for t in todos], [("david", SHIP, True)])
        self.assertEqual([(t["work_id"], t["holds_up"]) for t in cards["emp-codex"]["todos"]], [(CLICK, False)])

    # ---- S4 ---------------------------------------------------------------------------------------------------
    def test_s4_todo_uses_the_current_title(self):
        text = visible(self.page("/", "david"))
        self.assertIn("unlocks: First live test click", text)
        self.assertNotIn("RW-1", text)

    def test_no_ids_or_raw_timestamps(self):
        for login in ("david", "ann"):
            text = visible(self.page("/", login))
            for pattern in ID_LIKE:
                self.assertIsNone(pattern.search(text), (login, pattern.pattern, text))


if __name__ == "__main__":
    unittest.main()
