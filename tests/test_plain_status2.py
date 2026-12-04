"""Plain-language slice 2 (Codex review of the live Status page, 12-04).

F1  A card's Blocked line is only ever about the card's own Assignment, and only when that work waits on something
    (a question, or a reason with no date). A dated wait (wake_at, no question) is not a block. No other work's
    wait appears on the card.
F2  No hedging. The page works out whether the viewer is needed: an open question to the logged-in human reads
    "Needs your answer (in Telegram): about <assignment>, asked <age> ago."; several read "<n> questions need your
    answer (in Telegram):" with one line each; a title with under 3 words left after cleaning reads "a question";
    everything else reads "Nothing needed from you." (Codex ruling A, 12-04.) The question's own text never
    appears: the contract has no body field, and an event that tries to carry one is refused.
F3  Assignments lists open work first; finished work of the last 7 days sits in a collapsed section below; older
    finished work is not listed.
"""
import json
import re
import unittest

from tests.helpers import ServerCase, call
from tests.test_now_v2 import DAY, asked, env, health, received_at
from tests.test_plain_pages import visible

ADMIN = "work-1111aaaa2222bbbb3333cccc4444dddd"
PARKED = "work-5555eeee6666ffff7777aaaa8888bbbb"
RECOUNT = "work-9999aaaabbbbccccddddeeeeffff0000"
NOTICE = "work-aaaa1111bbbb2222cccc3333dddd4444"
ASKED = "work-bbbb1111cccc2222dddd3333eeee4444"
OLD = "work-cccc1111dddd2222eeee3333ffff4444"
RECENT = "work-dddd1111eeee2222ffff3333aaaa4444"
GONE = "work-eeee1111ffff2222aaaa3333bbbb4444"
LATEST = "work-ffff1111aaaa2222bbbb3333cccc4444"
NAMED = "work-1234abcd1234abcd1234abcd1234abcd"
LATE = "work-abcd1234abcd1234abcd1234abcd1234"
LOGO = "work-0000aaaa1111bbbb2222cccc3333dddd"
SHORT = "work-0000bbbb1111cccc2222dddd3333eeee"
BODY = "SECRET-BODY please confirm the launch date by Friday"


def job(employee, n, work_id, title, status, at, priority=50, waiting_for=None, waiting_on=None, wake_at=None):
    data = {"work_id": work_id, "title": title, "status": status, "kind": "assignment", "priority": priority,
            "waiting_for": waiting_for, "waiting_on": waiting_on, "updated_at": at}
    if wake_at:
        data["wake_at"] = wake_at
    return env(employee, n, "work.upsert", data, at=at)


def person(eid, name, kind="employee"):
    return env(eid, 0, "employee.seen", {"name": name, "role": None, "kind": kind}, at=DAY + "08:00:00Z")


def fixture():
    e = [person("david", "David", "human"), person("ann", "Ann", "human")]
    # Codex: the assignment is the admin portal (ready, high), a parked low-priority item waits since long ago
    e += [person("emp-codex", "Codex"),
          job("emp-codex", 1, PARKED, "Operating defaults parked", "waiting", DAY + "06:00:00Z", priority=2,
              waiting_for="P4 trials after the portal"),
          job("emp-codex", 2, ADMIN, "Admin portal", "ready", DAY + "10:00:00Z", priority=90),
          health("emp-codex", 3, "11:59:00")]
    # Vesper: only open work is a dated wait (wake_at, no question)
    e += [person("emp-vesper", "Vesper"),
          job("emp-vesper", 1, RECOUNT, "Recount after the weekend", "waiting", DAY + "09:00:00Z",
              waiting_for="recount due 12-06 after 14:00Z", wake_at="2026-12-06T14:30:00Z"),
          health("emp-vesper", 2, "11:59:00")]
    # Quill: waits on David's notice; no question to anyone
    e += [person("emp-quill", "Quill"),
          job("emp-quill", 1, NOTICE, "Resume Noteling", "waiting", DAY + "08:00:00Z",
              waiting_for="David's notice to resume Noteling"),
          health("emp-quill", 2, "11:59:00")]
    # Rowan: its assignment waits on an open question to David
    e += [person("emp-rowan", "Rowan"),
          job("emp-rowan", 1, ASKED, "Ship the relay release", "waiting", DAY + "11:00:00Z",
              waiting_for="David: ship the relay?", waiting_on=["qr"]),
          asked("emp-rowan", 2, "qr", "david", "human", "11:30:00", ASKED),
          health("emp-rowan", 3, "11:59:00")]
    # Assignments page (F3): finished 10 days ago, finished this morning and an hour ago, cancelled 10 days ago
    e += [job("emp-rowan", 4, OLD, "Old finished thing", "done", "2026-11-23T10:00:00Z"),
          job("emp-rowan", 5, RECENT, "Recently finished thing", "done", DAY + "07:00:00Z"),
          job("emp-rowan", 6, GONE, "Long cancelled thing", "cancelled", "2026-11-23T10:00:00Z"),
          job("emp-rowan", 7, LATEST, "Latest finished thing", "done", DAY + "11:00:00Z")]
    # Lee: its assignment waits on a question to Codex and is past its wake_at (overdue)
    e += [person("emp-lee", "Lee"),
          job("emp-lee", 1, LATE, "Late thing", "waiting", DAY + "08:00:00Z", waiting_for="Codex replies",
              waiting_on=["ql"], wake_at=DAY + "10:00:00Z"),
          asked("emp-lee", 2, "ql", "emp-codex", "employee", "08:00:00", LATE),
          health("emp-lee", 3, "11:59:00")]
    # Sam: a dated work that also names an open question to David in waiting_on (the question has no work_id)
    e += [person("emp-sam", "Sam"),
          job("emp-sam", 1, NAMED, "Pick a name", "waiting", DAY + "10:00:00Z", waiting_for="David picks",
              waiting_on=["qs"], wake_at="2026-12-05T10:00:00Z"),
          asked("emp-sam", 2, "qs", "david", "human", "10:00:00"),
          health("emp-sam", 3, "11:59:00")]
    # Kim: two open questions to David; one assignment's title is under 3 words once its ID is cleaned away
    e += [person("emp-kim", "Kim"),
          job("emp-kim", 1, LOGO, "Pick the logo colour", "waiting", DAY + "09:00:00Z", waiting_for="David picks",
              waiting_on=["qk1"]),
          job("emp-kim", 2, SHORT, "Logo (" + SHORT + ")", "waiting", DAY + "09:00:00Z", waiting_for="David again",
              waiting_on=["qk2"], priority=10),
          asked("emp-kim", 3, "qk1", "david", "human", "09:00:00", LOGO),
          asked("emp-kim", 4, "qk2", "david", "human", "11:00:00", SHORT),
          health("emp-kim", 5, "11:59:00")]
    return e


class PlainStatus2Test(ServerCase):
    def setUp(self):
        super(PlainStatus2Test, self).setUp()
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

    # ---- F1 ---------------------------------------------------------------------------------------------------
    def test_f1_blocked_never_shows_another_work(self):
        card = self.cards()["Codex"]
        text = visible(card)
        self.assertIn("Assignment Admin portal", text)
        self.assertNotIn("<dt>Blocked</dt>", card)
        self.assertNotIn("Operating defaults", text)
        self.assertNotIn("P4 trials", text)

    def test_f1_a_dated_wait_is_not_a_block(self):
        card = self.cards()["Vesper"]
        self.assertNotIn("<dt>Blocked</dt>", card)
        text = visible(card)
        self.assertIn("Assignment Recount after the weekend", text)
        self.assertIn("Doing Waiting for recount due 12-06 after 14:00Z", text)

    def test_f1_own_assignment_waiting_on_something_is_blocked(self):
        cards = self.cards()
        for name, title in (("Rowan", "Ship the relay release"), ("Quill", "Resume Noteling")):
            card = cards[name]
            self.assertIn("<dt>Blocked</dt>", card, name)
            blocked = re.search(r"<dt>Blocked</dt><dd>(.*?)</dd>", card).group(1)
            self.assertIn(title, blocked, name)

    def test_f1_json_keeps_oldest_blocker_and_adds_blocked(self):
        view = self.get_json(self.t["read"], "/v1/now.json")
        cards = {c["employee"]: c for c in view["employees"]}
        self.assertEqual(cards["emp-codex"]["oldest_blocker"]["work_id"], PARKED)  # JSON meaning unchanged
        self.assertIsNone(cards["emp-codex"]["blocked"])
        self.assertIsNone(cards["emp-vesper"]["blocked"])
        self.assertEqual(cards["emp-quill"]["blocked"]["work_id"], NOTICE)
        self.assertEqual(cards["emp-rowan"]["blocked"]["work_id"], ASKED)
        self.assertEqual(cards["emp-rowan"]["blocked"]["to"], ["david"])

    def test_f1_a_question_named_in_waiting_on_makes_a_dated_wait_a_block(self):
        cards = {c["employee"]: c for c in self.get_json(self.t["read"], "/v1/now.json")["employees"]}
        self.assertEqual(cards["emp-sam"]["blocked"]["work_id"], NAMED)
        self.assertEqual(cards["emp-sam"]["blocked"]["to"], ["david"])
        card = self.cards("david")["Sam"]
        self.assertIn("<dt>Blocked</dt>", card)
        self.assertIn("Needs your answer (in Telegram): a question, asked 2 h ago.", visible(card))  # no linked work

    def test_f2_a_past_due_wait_gives_the_action_instead_of_nothing(self):
        card = self.cards("david")["Lee"]
        self.assertIn("Ask its manager whether it is stuck.", visible(card))
        self.assertNotIn("<dt>For you</dt>", card)
        self.assertNotIn("Nothing needed from you", visible(card))

    # ---- F2 ---------------------------------------------------------------------------------------------------
    def test_f2_question_to_the_viewer_needs_an_answer(self):
        text = visible(self.cards("david")["Rowan"])
        self.assertIn("Needs your answer (in Telegram): about Ship the relay release, asked 30 min ago.", text)
        self.assertNotIn("A person has to answer", text)

    def test_f2_question_to_someone_else_needs_nothing_from_the_viewer(self):
        text = visible(self.cards("ann")["Rowan"])
        self.assertNotIn("Needs your answer", text)
        self.assertIn("asked David a question 30 min ago", text)
        self.assertIn("Nothing needed from you.", text)

    def test_f2_quill_waiting_on_a_notice_needs_nothing(self):
        for login in ("david", "ann"):
            card = self.cards(login)["Quill"]
            self.assertIn('<dt>For you</dt><dd><p class="todo">Nothing needed from you.</p></dd>', card, login)
            self.assertNotIn("Needs your answer", visible(card), login)

    def test_f2_every_card_says_once_whether_you_are_needed(self):
        # each card carries exactly one statement for the viewer: "Needs your answer" (one per question to them),
        # a health warning's own action line, a past-due wait's action line, or "Nothing needed from you."
        for login in ("david", "ann"):
            for name, card in self.cards(login).items():
                text = visible(card)
                needs = len(re.findall(r"[Nn]eeds? your answer", text))
                health = len(re.findall(r'<div class="reason">', card))
                overdue = text.count("Ask its manager whether it is stuck")
                nothing = text.count("Nothing needed from you")
                self.assertLessEqual(nothing, 1, (login, name, text))
                self.assertEqual(bool(needs) + bool(health) + bool(overdue and not health) + (nothing and not health),
                                 1, (login, name, text))
        self.assertIn("Needs your answer", visible(self.cards("david")["Rowan"]))
        self.assertIn('<dt>For you</dt><dd><p class="todo">Nothing needed from you.</p></dd>',
                      self.cards("ann")["Rowan"])

    def test_f2_several_questions_list_one_line_each(self):
        card = self.cards("david")["Kim"]
        text = visible(card)
        self.assertIn("2 questions need your answer (in Telegram):", text)
        items = re.findall(r"<li>(.*?)</li>", re.search(r"<dt>For you</dt><dd>(.*?)</dd>", card).group(1))
        self.assertEqual(sorted(items), ["a question, asked 1 h ago", "about Pick the logo colour, asked 3 h ago"])
        self.assertNotIn("Needs your answer (in Telegram):", text)
        self.assertNotIn("about Logo", text)
        self.assertNotIn("Nothing needed from you", text)
        self.assertIn("Nothing needed from you.", visible(self.cards("ann")["Kim"]))

    def test_f2_a_title_under_three_words_reads_a_question(self):
        self.assertIn("a question, asked 1 h ago", visible(self.cards("david")["Kim"]))

    def test_f2_question_body_never_appears(self):
        store = self.open_store(self.t["tenant"])
        event = asked("emp-kim", 6, "qk3", "david", "human", "11:30:00", LOGO)
        event["data"]["body"] = BODY
        r = store.ingest([json.dumps(event)], event["source"], received_at(event))
        self.assertTrue(r["rejected"], r)  # the contract has no body field: the whole event is refused
        for login in ("david", "ann"):
            for path in ("/", "/assignments"):
                self.assertNotIn("SECRET-BODY", self.page(path, login), (login, path))
        view = json.dumps(self.get_json(self.t["read"], "/v1/now.json"))
        self.assertNotIn("SECRET-BODY", view)
        self.assertNotIn("qk3", view)

    def test_f2_never_hedges(self):
        for login in ("david", "ann"):
            text = visible(self.page("/", login))
            for hedge in ("Unless", "If that's you", "If that’s you"):
                self.assertNotIn(hedge, text, login)

    # ---- F3 ---------------------------------------------------------------------------------------------------
    def test_f3_open_first_finished_collapsed(self):
        body = self.page("/assignments")
        m = re.search(r"<details( [^>]*)?><summary>Finished \(last 7 days\)</summary>(.*?)</details>", body, re.S)
        self.assertIsNotNone(m, body)
        self.assertNotIn("open", m.group(1) or "")
        finished = visible(m.group(2))
        self.assertIn("Recently finished thing", finished)
        before = visible(body[:m.start()])
        for title in ("Admin portal", "Ship the relay release", "Resume Noteling", "Operating defaults parked"):
            self.assertIn(title, before)
            self.assertNotIn(title, finished)
        self.assertNotIn("Recently finished thing", before)
        self.assertLess(finished.index("Latest finished thing"), finished.index("Recently finished thing"))
        text = visible(body)
        self.assertNotIn("Old finished thing", text)
        self.assertNotIn("Long cancelled thing", text)


if __name__ == "__main__":
    unittest.main()
