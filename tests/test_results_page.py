"""ROI S1: the Assignments page becomes "Results" (Codex GO 12-05 16:29Z on P0 r0 38a24e7d, rulings Q1-Q6, F1-F2).

R1  Same URL (/assignments), nav label and title "Results"; no third page.
R2  Per employee, last 7 days, one top line: "Finished N things, M still open. Used about $X of plan usage
    (not billed) in K sessions." JSON adds `summary` per employee (exact numbers).
R3  Money on the page is whole dollars after "about" ("under $1" below a dollar); JSON keeps the exact values.
R4  Finished (window, newest first) is the main list: title, who, "took N sessions, about $X", and what it
    delivered: links first ("Pull request 192"), then the kind of proof in words; never a ref or a raw note.
R5  JSON adds `delivered` per assignment: [{text, href}] with links first, deduped.
R6  "Spent without a result yet": open assignments by cost, "Open 2 days, about $19 so far." F1: no question
    ("Worth ...") anywhere; a still-spending one adds a plain fact, the recent dollars.
R7  Cancelled with cost: "Dropped after about $X".
R8  Upkeep: the top line adds "Of that, regular check-ins took about $2 (7%)." of the window total; JSON upkeep rows add
    window_cost_usd.
R9  No IDs, hashes or raw timestamps in visible text; F2: no "Most of it went to" line.
R10 A done assignment with no proof keeps its "check it" line.
R11 Every JSON key the Assignments view had stays.
R12 (live shots 12-05 16:44Z) The same issue or PR cited twice (a comment anchor, a trailing slash) shows once; a
    long list shows the first 5 and "and N more".
R13 (live shots) An open assignment that has used nothing is not "spent": it is counted in one line under the list.
R14 A done assignment no session worked on reads "Done 1 h ago." (no "took 0 sessions, nothing").
R15 (run2 mutants r23, r24) An employee with nothing in the window gets no top line; the still-spending line
    names the configured hours, not a fixed 24.
"""
import json
import re
import unittest

from telemetry import pages
from tests.helpers import ServerCase, call
from tests.test_now_v2 import env, received_at
from tests.test_plain_pages import ID_LIKE, visible

VESPER = "employee-0dd65b419de4483a8cefd6899bea5fa8"
DONE = "work-1111aaaa1111aaaa1111aaaa1111aaaa"
OPEN = "work-2222aaaa2222aaaa2222aaaa2222aaaa"
DROP = "work-3333aaaa3333aaaa3333aaaa3333aaaa"
CHEAP = "work-4444aaaa4444aaaa4444aaaa4444aaaa"
ROUTINE = "work-5555aaaa5555aaaa5555aaaa5555aaaa"
OLDCOST = "work-6666aaaa6666aaaa6666aaaa6666aaaa"
PR = "https://github.com/noteling/synthetic/pull/192"
RAW_NOTE = "merge tree == 4ee4f149 on 142249f8, 14/17 killed"


def upsert(n, wid, title, status, at, kind="assignment"):
    return env(VESPER, n, "work.upsert", {"work_id": wid, "title": title, "status": status, "kind": kind,
                                          "priority": 50, "waiting_for": None, "waiting_on": None,
                                          "updated_at": at}, at=at)


def ran(n, run, end, cost, work_ids):
    return env(VESPER, n, "run.ended", {"run_id": run, "started_at": end[:11] + "00:00:00Z", "ended_at": end,
                                        "outcome": "finished", "cost_usd": cost, "work_ids": work_ids,
                                        "attribution": "recorded", "failure": None}, at=end)


def events():
    d = "2026-12-03T"
    return [
        env(VESPER, 0, "employee.seen", {"name": "Vesper", "role": None, "kind": "employee"}, at=d + "08:00:00Z"),
        upsert(1, OPEN, "Fix the job cap", "waiting", "2026-12-01T10:00:00Z"),
        upsert(2, DONE, "Ship the jobs fix", "ready", d + "06:00:00Z"),
        upsert(3, DROP, "Try a faster sweep", "ready", d + "06:00:00Z"),
        upsert(4, CHEAP, "Rename a label", "ready", d + "06:00:00Z"),
        upsert(5, ROUTINE, "Routine: hourly-check", "waiting", d + "06:00:00Z", kind="routine"),
        ran(6, "run-1", d + "07:00:00Z", 4.0, [DONE]),
        ran(7, "run-2", "2026-12-02T08:00:00Z", 2.0, [DONE, OPEN]),
        ran(8, "run-3", d + "11:00:00Z", 18.4, [OPEN]),
        ran(9, "run-4", d + "08:30:00Z", 3.2, [DROP]),
        ran(10, "run-5", d + "08:40:00Z", 0.4, [CHEAP]),
        ran(11, "run-6", d + "09:00:00Z", 2.0, [ROUTINE]),
        ran(12, "run-7", d + "09:10:00Z", None, [OPEN]),
        # routine cost from before the 7-day window: all-time upkeep, but not in the window's line
        ran(13, "run-8", "2026-11-20T09:00:00Z", 5.0, [ROUTINE]),
        upsert(14, DONE, "Ship the jobs fix", "done", d + "10:00:00Z"),
        env(VESPER, 15, "work.evidence", {"work_id": DONE, "items": [
            {"level": "observed", "kind": "file", "ref": "reviews/jobcap/logs/test-py314-run3.txt",
             "note": RAW_NOTE},
            {"level": "verified", "kind": "answer", "ref": "event-b784466e32d54126ba4137707784740d",
             "note": "Codex GO"},
            {"level": "verified", "kind": "pr", "ref": PR, "note": RAW_NOTE},
            {"level": "observed", "kind": "file", "ref": "reviews/jobcap/freeze/notes.md", "note": "frozen"}]},
            at=d + "10:00:00Z"),
        upsert(16, DROP, "Try a faster sweep", "cancelled", d + "09:00:00Z"),
        upsert(17, CHEAP, "Rename a label", "done", d + "11:00:00Z"),
    ]


class ResultsPageTest(ServerCase):
    def setUp(self):
        super(ResultsPageTest, self).setUp()
        self.t = self.tenant("R", sources=())
        store = self.open_store(self.t["tenant"])
        for event in events():
            r = store.ingest([json.dumps(event)], event["source"], received_at(event))
            self.assertFalse(r["rejected"], (event["id"], r))
        self.cookie = self.viewer(self.t["tenant"], "ann")

    def body(self):
        resp = call(self.app, "GET", "/assignments", headers={"Cookie": self.cookie})
        self.assertEqual(resp.code, 200, resp.body)
        return resp.body.decode("utf-8")

    def text(self):
        # visible() joins text nodes with a space: "Pull request 192 , a file" reads "Pull request 192, a file"
        return visible(self.body()).replace(" ,", ",").replace(" .", ".")

    def view(self):
        return self.get_json(self.t["read"], "/v1/assignments.json")

    def rows(self):
        return {r["work_id"]: r for r in self.view()["assignments"]}

    def section(self, heading):
        """Visible text from one h2 heading to the next."""
        text = self.text()
        self.assertIn(heading, text)
        part = text.split(heading, 1)[1]
        return re.split(r"Spent without a result yet|Finished \(last", part)[0]

    # R1
    def test_r1_page_is_results_at_the_same_url(self):
        body = self.body()
        self.assertIn('<a href="/assignments" class="on" aria-current="page">Results</a>', body)
        self.assertIn("<h1>Results</h1>", body)
        self.assertIn("<title>Results", body)
        self.assertNotIn(">Assignments<", body)
        self.assertEqual(dict(pages.NAV)["/assignments"], "Results")
        self.assertEqual(len(pages.NAV), 2)

    # R2
    def test_r2_summary_json_per_employee(self):
        emp = {e["employee"]: e for e in self.view()["employees"]}[VESPER]
        self.assertEqual(emp["summary"], {"finished": 2, "open": 1, "total_usd": 30.0, "sessions": 7,
                                          "unknown_cost_sessions": 1, "upkeep_usd": 2.0, "upkeep_share": 0.07})

    def test_r2_top_line(self):
        self.assertIn("Vesper: Finished 2 things, 1 still open. Used about $30 of plan usage (not billed) in "
                      "7 sessions, 1 of them of unknown cost.", self.text())

    # R3
    def test_r3_whole_dollars_on_the_page_exact_in_json(self):
        text = self.text()
        for amount in re.findall(r"\$\d[\d,]*(?:\.\d+)?", text):
            self.assertRegex(amount, r"^\$\d+$", amount)
        self.assertNotRegex(text, r"\$\d+\.\d")
        rows = self.rows()
        self.assertEqual(rows[DONE]["cost_usd"], 5.0)
        self.assertEqual(rows[OPEN]["cost_usd"], 19.4)
        self.assertIn("under $1", text)

    def test_r3_money_words(self):
        self.assertEqual(pages.about_usd(19.4), "about $19")
        self.assertEqual(pages.about_usd(19.5), "about $20")
        self.assertEqual(pages.about_usd(0.99), "under $1")
        self.assertEqual(pages.about_usd(0.0), "nothing")
        self.assertEqual(pages.about_usd(None), "an unknown amount")

    # R4
    def test_r4_finished_list_reads_as_results(self):
        part = self.section("Finished (last 7 days)")
        self.assertIn("Ship the jobs fix", part)
        self.assertIn("Vesper", part)
        self.assertIn("took 2 sessions, about $5", part)
        self.assertIn("Delivered: Pull request 192, a reply in the team's messages, a file kept on this Mac", part)
        # newest first: Rename a label (11:00) before Ship the jobs fix (10:00)
        self.assertLess(part.index("Rename a label"), part.index("Ship the jobs fix"))

    def test_r4_pr_is_a_link_and_no_raw_evidence_shows(self):
        body = self.body()
        self.assertIn('<a href="%s" rel="noreferrer">Pull request 192</a>' % PR, body)
        text = self.text()
        for raw in ("merge tree", "killed", "reviews/jobcap", "Codex GO", "frozen", "Proof recorded", "event-"):
            self.assertNotIn(raw, text)

    # R5
    def test_r5_delivered_json(self):
        self.assertEqual(self.rows()[DONE]["delivered"], [
            {"text": "Pull request 192", "href": PR},
            {"text": "a reply in the team's messages", "href": None},
            {"text": "a file kept on this Mac", "href": None}])
        self.assertEqual(self.rows()[CHEAP]["delivered"], [])

    def test_r5_delivered_words_per_kind(self):
        items = [{"level": "observed", "kind": k, "ref": r, "note": "n", "link": r.startswith("https://")}
                 for k, r in (("check", "x"), ("commit", "abc1234"), ("other", "memory-1"), ("url",
                              "https://example.com/a"), ("pr", "https://github.com/o/r/issues/7"))]
        items.append({"level": "override", "kind": "other", "ref": "operator-override", "note": None,
                      "link": False})
        self.assertEqual([d["text"] for d in pages_delivered(items)], [
            "Link on example.com", "Issue 7", "a test run", "a commit", "a note", "accepted without proof"])

    # R6
    def test_r6_open_spending_section(self):
        part = self.section("Spent without a result yet")
        self.assertIn("Fix the job cap", part)
        self.assertIn("Open 2 days, about $19 so far, plus 1 session of unknown cost.", part)
        self.assertIn("About $18 of it in the last 24 h.", part)
        self.assertNotIn("Ship the jobs fix", part)

    def test_r6_no_question_anywhere(self):
        text = self.text()
        self.assertNotIn("Worth", text)
        self.assertNotIn("?", text)

    def test_r6_open_sorted_by_cost(self):
        view = {"as_of": "2026-12-03T12:00:00.000000Z", "window_days": 7, "upkeep": [], "employees": [],
                "settings": {"burn_hours": 24, "burn_usd": 10.0, "cost_label": "API-equivalent USD"},
                "assignments": [_row("Small one", 2.0), _row("Big one", 40.0), _row("Middle one", 9.0)]}
        text = visible(pages.assignments_page(view, "ann", "c", {VESPER: "Vesper"}))
        self.assertLess(text.index("Big one"), text.index("Middle one"))
        self.assertLess(text.index("Middle one"), text.index("Small one"))

    # R7
    def test_r7_dropped_after(self):
        part = self.section("Finished (last 7 days)")
        self.assertIn("Try a faster sweep", part)
        self.assertIn("Dropped after about $3", part)

    # R8
    def test_r8_upkeep_line_and_json(self):
        self.assertIn("Of that, regular check-ins took about $2 (7%).", self.text())
        up = self.view()["upkeep"][0]
        self.assertEqual(up["window_cost_usd"], 2.0)
        self.assertEqual(up["cost_usd"], 7.0)

    # R9
    def test_r9_no_ids_and_no_top_titles_line(self):
        text = self.text()
        for pattern in ID_LIKE:
            self.assertIsNone(pattern.search(text), (pattern.pattern, pattern.search(text)))
        self.assertNotIn("Most of it went to", text)

    # R10
    def test_r10_done_without_proof_keeps_check_line(self):
        part = self.section("Finished (last 7 days)")
        cheap = part[part.index("Rename a label"):part.index("Ship the jobs fix")]
        self.assertIn("Marked done with no proof attached. Check it before relying on it.", cheap)

    # R11
    def test_r11_json_keeps_every_old_key(self):
        view = self.view()
        for key in ("as_of", "window_days", "settings", "assignments", "upkeep", "employees", "days"):
            self.assertIn(key, view)
        row = self.rows()[DONE]
        for key in ("work_id", "employee", "title", "priority", "status", "status_since", "first_seen", "age_s",
                    "done_at", "cost_usd", "cost_by_attribution", "sessions", "unknown_cost_sessions", "evidence",
                    "flags"):
            self.assertIn(key, row)
        self.assertEqual(row["evidence"][2]["note"], RAW_NOTE)
        emp = self.view()["employees"][0]
        for key in ("employee", "total_usd", "attributed_usd", "unattributed_usd", "unknown_cost_sessions",
                    "sessions", "done", "cost_per_done_usd"):
            self.assertIn(key, emp)
        for key in ("employee", "works", "cost_usd", "sessions", "unknown_cost_sessions"):
            self.assertIn(key, self.view()["upkeep"][0])


    # R12
    def test_r12_same_link_once(self):
        items = [{"level": "observed", "kind": "pr", "ref": r, "note": None, "link": True} for r in (
            "https://github.com/o/r/issues/188", "https://github.com/o/r/issues/188#issuecomment-1",
            "https://github.com/o/r/pull/5", "https://github.com/o/other/pull/5/", "https://github.com/o/r/pull/5")]
        self.assertEqual(pages_delivered(items), [
            {"text": "Issue 188", "href": "https://github.com/o/r/issues/188"},
            {"text": "Pull request 5", "href": "https://github.com/o/r/pull/5"},
            {"text": "Pull request 5", "href": "https://github.com/o/other/pull/5/"}])

    def test_r12_long_list_is_cut_at_five(self):
        row = _row("Many links", 4.0)
        row.update(status="done", status_since="2026-12-03T11:00:00.000000Z", sessions=2, delivered=[
            {"text": "Pull request %d" % n, "href": "https://github.com/o/r/pull/%d" % n} for n in range(1, 8)])
        view = {"as_of": "2026-12-03T12:00:00.000000Z", "window_days": 7, "upkeep": [], "employees": [],
                "settings": {"burn_hours": 24, "burn_usd": 10.0, "cost_label": "API-equivalent USD"},
                "assignments": [row]}
        text = visible(pages.assignments_page(view, "ann", "c", {VESPER: "Vesper"})).replace(" ,", ",").replace(" .", ".")
        self.assertIn("Delivered: Pull request 1, Pull request 2, Pull request 3, Pull request 4, Pull request 5, "
                      "and 2 more.", text)
        self.assertNotIn("Pull request 6", text)

    # R13
    def test_r13_open_with_nothing_used_is_one_count_line(self):
        view = {"as_of": "2026-12-03T12:00:00.000000Z", "window_days": 7, "upkeep": [], "employees": [],
                "settings": {"burn_hours": 24, "burn_usd": 10.0, "cost_label": "API-equivalent USD"},
                "assignments": [_row("Big one", 40.0), _row("Free one", 0.0), _row("Free two", 0.0),
                                dict(_row("Unknown one", 0.0), unknown_cost_sessions=1)]}
        text = visible(pages.assignments_page(view, "ann", "c", {VESPER: "Vesper"})).replace(" .", ".")
        self.assertIn("Big one", text)
        self.assertIn("Open 3 h, 1 session of unknown cost so far.", text)
        self.assertNotIn("Free one", text)
        self.assertNotIn("nothing so far", text)
        self.assertIn("2 more open assignments have used nothing yet.", text)
        view["assignments"] = [_row("Free one", 0.0)]
        text = visible(pages.assignments_page(view, "ann", "c", {VESPER: "Vesper"})).replace(" .", ".")
        self.assertIn("1 more open assignment has used nothing yet.", text)

    # R14
    def test_r14_done_with_no_sessions(self):
        row = _row("Quick one", 0.0)
        row.update(status="done", status_since="2026-12-03T11:00:00.000000Z", sessions=0)
        view = {"as_of": "2026-12-03T12:00:00.000000Z", "window_days": 7, "upkeep": [], "employees": [],
                "settings": {"burn_hours": 24, "burn_usd": 10.0, "cost_label": "API-equivalent USD"},
                "assignments": [row]}
        text = visible(pages.assignments_page(view, "ann", "c", {VESPER: "Vesper"})).replace(" .", ".")
        self.assertIn("Quick one Vesper Done 1 h ago.", text)
        self.assertNotIn("0 sessions", text)

    # R15 (run2 survivors r23, r24)
    def test_r15_idle_employee_has_no_top_line(self):
        idle = {"sessions": 0, "finished": 0, "open": 0, "total_usd": 0.0, "unknown_cost_sessions": 0,
                "upkeep_usd": 0.0, "upkeep_share": None}
        view = {"as_of": "2026-12-03T12:00:00.000000Z", "window_days": 7, "upkeep": [],
                "employees": [{"employee": VESPER, "summary": idle}],
                "settings": {"burn_hours": 24, "burn_usd": 10.0, "cost_label": "API-equivalent USD"},
                "assignments": []}
        text = visible(pages.assignments_page(view, "ann", "c", {VESPER: "Vesper"})).replace(" .", ".")
        self.assertNotIn("Vesper: Finished", text)
        self.assertIn("No sessions yet.", text)

    def test_r15_still_spending_uses_the_configured_hours(self):
        row = dict(_row("Burner", 30.0), recent_usd=12.0,
                   flags={"open_and_burning": True, "done_without_evidence": None})
        view = {"as_of": "2026-12-03T12:00:00.000000Z", "window_days": 7, "upkeep": [], "employees": [],
                "settings": {"burn_hours": 6, "burn_usd": 10.0, "cost_label": "API-equivalent USD"},
                "assignments": [row]}
        text = visible(pages.assignments_page(view, "ann", "c", {VESPER: "Vesper"})).replace(" .", ".")
        self.assertIn("About $12 of it in the last 6 h.", text)
        self.assertNotIn("last 24 h", text)

def pages_delivered(items):
    from telemetry import views
    return views.delivered(items)


def _row(title, cost):
    return {"work_id": "w", "employee": VESPER, "title": title, "status": "ready", "status_since":
            "2026-12-03T09:00:00.000000Z", "first_seen": "2026-12-03T09:00:00.000000Z", "age_s": 10800, "cost_usd": cost,
            "sessions": 1, "unknown_cost_sessions": 0, "evidence": [], "delivered": [], "recent_usd": 0.0,
            "flags": {"open_and_burning": False, "done_without_evidence": None}}


if __name__ == "__main__":
    unittest.main()
