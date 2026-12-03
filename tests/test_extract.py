"""S3: tools/extract.py (read-only, allowlisted) and tools/check_replay.py on a synthetic Synthetics-shaped home."""
import contextlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import unittest
from unittest import mock

from datetime import datetime, timezone

from telemetry.contract import validate_line
from telemetry.store import Control, TenantStore
from tools import check_replay, extract

SECRET = "CANARY-BODY-7f3a"
FROM, TO = "2026-12-01T00:00:00Z", "2026-12-03T00:00:00Z"
EMP = "employee-aaaa"


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def make_home(path):
    """The tables and JSON shapes extract.py reads, with SECRET in every field it must not read."""
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE identity (id TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE audit (seq INTEGER PRIMARY KEY, at TEXT, action TEXT, record_id TEXT, data TEXT);
        CREATE TABLE runs (id TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE run_works (run_id TEXT, work_id TEXT, how TEXT, first_at TEXT);
        CREATE TABLE events (seq INTEGER PRIMARY KEY, id TEXT, data TEXT, processed_run TEXT);
        CREATE TABLE messages (id TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE questions (id TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE memories (id TEXT PRIMARY KEY, data TEXT);
    """)
    J = json.dumps
    c.execute("INSERT INTO identity VALUES (?, ?)", (EMP, J({"name": "Ada", "role": "maintainer",
                                                             "purpose": SECRET})))
    c.execute("INSERT INTO memories VALUES ('m1', ?)", (J({"value": SECRET}),))

    def work(seq, at, wid, status, routine=False, **over):
        data = {"id": wid, "title": "work " + wid, "status": status, "priority": 5, "waiting_for": None,
                "wake_at": None, "waiting_question_id": None, "waiting_question_ids": [], "updated_at": at,
                "description": SECRET, "note": SECRET, "evidence": [{"ref": "x", "note": SECRET}]}
        if routine:
            data["routine"] = {"kind": "dream"}
        data.update(over)
        c.execute("INSERT INTO audit VALUES (?, ?, 'work.put', ?, ?)", (seq, at, wid, J(data)))

    work(1, "2026-11-20T00:00:00.000001Z", "work-a", "ready")
    work(2, "2026-12-01T01:00:00.000001Z", "work-a", "waiting", waiting_for="Bob's review",
         waiting_question_ids=["question-1"], wake_at="2026-12-02T00:00:00Z")
    work(3, "2026-12-01T02:00:00.000001Z", "work-a", "waiting", note="edited " + SECRET)  # note edit: same since
    work(4, "2026-12-01T03:00:00.000001Z", "work-b", "waiting", title="T" * 250)
    work(5, "2026-12-01T04:00:00.000001Z", "work-r", "waiting", routine=True)
    work(6, "2026-12-01T05:00:00.000001Z", "work-c", "done")
    work(7, "2026-12-04T00:00:00.000001Z", "work-b", "done")  # after TO: not exported, not counted
    c.execute("INSERT INTO audit VALUES (8, '2026-12-01T06:00:00Z', 'message.sent', 'm', ?)", (J({"body": SECRET}),))

    def run(rid, start, end, cost, events=(), status="finished"):
        c.execute("INSERT INTO runs VALUES (?, ?)", (rid, J({
            "id": rid, "started_at": start, "finished_at": end, "status": status, "cost": cost,
            "event_ids": list(events), "summary": SECRET, "error": None, "events": [{"body": SECRET}]})))

    run("run-rec", "2026-12-01T10:00:00Z", "2026-12-01T10:05:00Z", 1.25)       # recorded via run_works
    c.execute("INSERT INTO run_works VALUES ('run-rec', 'work-a', 'wrote', '2026-12-01T10:01:00Z')")
    c.execute("INSERT INTO run_works VALUES ('run-rec', 'work-b', 'sent', '2026-12-01T10:02:00Z')")
    run("run-ref", "2026-12-01T11:00:00Z", "2026-12-01T11:05:00Z", 2.5, ["event-1"])   # woke by a valid work_ref
    run("run-bad", "2026-12-01T12:00:00Z", "2026-12-01T12:05:00Z", 0.75, ["event-2"])  # work_ref not valid: none
    run("run-msg", "2026-12-01T13:00:00Z", "2026-12-01T13:05:00Z", 0.5)               # sent a message for work-c
    run("run-unk", "2026-12-01T14:00:00Z", "2026-12-01T14:05:00Z", None, status="failed")
    run("run-old", "2026-11-29T10:00:00Z", "2026-11-29T10:05:00Z", 9.0)               # before FROM
    run("run-now", "2026-12-02T23:00:00Z", None, None, status="running")
    c.execute("INSERT INTO events VALUES (1, 'event-1', ?, NULL)", (J({
        "body": SECRET, "work_ref": {"id": "work-b", "found": True, "valid": True}}),))
    c.execute("INSERT INTO events VALUES (2, 'event-2', ?, NULL)", (J({
        "body": SECRET, "work_ref": {"id": "work-c", "found": True, "valid": False}}),))
    c.execute("INSERT INTO messages VALUES ('message-1', ?)", (J({
        "sender": EMP, "to": "bob", "work_id": "work-c", "created_at": "2026-12-01T13:02:00Z", "body": SECRET}),))
    c.execute("INSERT INTO messages VALUES ('message-2', ?)", (J({
        "sender": None, "work_id": "work-a", "created_at": "2026-12-01T12:02:00Z", "body": SECRET}),))

    def question(qid, to, created, status, **over):
        data = {"id": qid, "to": to, "to_id": to, "work_id": "work-a", "created_at": created, "status": status,
                "body": SECRET, "answer_event_id": None}
        data.update(over)
        c.execute("INSERT INTO questions VALUES (?, ?)", (qid, J(data)))

    question("question-1", "bob", "2026-12-01T01:00:00Z", "routed")
    question("question-2", "employee-bbbb", "2026-12-01T02:00:00Z", "answered", answered_at="2026-12-01T03:00:00Z")
    question("question-3", "lookout", "2026-12-01T02:30:00Z", "withdrawn", withdrawn_at="2026-12-01T02:40:00Z")
    question("question-4", "bob", "2026-12-04T00:00:00Z", "routed")  # after TO
    c.commit()
    c.close()


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tlm-extract-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.home = os.path.join(self.dir, "state.sqlite3")
        make_home(self.home)

    def run_extract(self, **kw):
        conn = extract.open_readonly(self.home)
        self.addCleanup(conn.close)
        return extract.extract(conn, FROM, TO, humans=("bob",), **kw)

    def of(self, events, type_):
        return [e for e in events if e["type"] == type_]

    def test_output_keys_equal_the_allowlist_and_lines_validate(self):
        events, _ = self.run_extract()
        self.assertEqual({e["type"] for e in events}, set(extract.OUTPUT_ALLOWLIST))
        for e in events:
            self.assertLessEqual(set(e), extract.ENVELOPE_KEYS)
            self.assertEqual(set(e["data"]), extract.OUTPUT_ALLOWLIST[e["type"]], e["type"])
            validate_line(json.dumps(e))

    def test_no_body_note_or_memory_text_leaves(self):
        events, _ = self.run_extract()
        self.assertNotIn(SECRET, json.dumps(events))

    def test_queries_select_only_named_columns_and_paths(self):
        for name, sql in list(extract.QUERIES.items()) + list(check_replay.SOURCE_SQL.items()):
            self.assertNotIn("*", sql, name)
            bare = re.sub(r"json_(extract|type|each)\(\s*(\w+\.)?data\b", "", sql)
            self.assertNotRegex(bare, r"\bdata\b", name)
            for path in re.findall(r"'\$\.([a-z_.]+)'", sql):
                self.assertNotIn(path.split(".")[0], ("body", "note", "description", "summary", "evidence",
                                                      "value", "purpose", "events", "error"), name)

    def test_source_is_opened_read_only_and_unchanged(self):
        before = read_bytes(self.home)
        conn = extract.open_readonly(self.home)
        self.addCleanup(conn.close)
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("INSERT INTO memories VALUES ('m2', '{}')")
        extract.extract(conn, FROM, TO)
        self.assertEqual(read_bytes(self.home), before)
        self.assertFalse(os.path.exists(self.home + "-journal"))
        with self.assertRaises(SystemExit):
            extract.open_readonly(os.path.join(self.dir, "missing.sqlite3"))  # never creates a file

    def test_each_read_only_layer_holds_alone(self):
        conn = extract.open_readonly(self.home)
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("PRAGMA query_only").fetchone()[0], 1)
        conn.execute("PRAGMA query_only=0")  # the mode=ro URI still refuses writes
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("INSERT INTO memories VALUES ('m3', '{}')")

    def test_key_check_refuses_an_extra_field(self):
        events, _ = self.run_extract()
        bad = json.loads(json.dumps(self.of(events, "work.upsert")[0]))
        bad["data"]["note"] = "x"
        with self.assertRaises(AssertionError):
            extract.check_keys(bad)
        bad = json.loads(json.dumps(self.of(events, "run.ended")[0]))
        bad["body"] = "x"
        with self.assertRaises(AssertionError):
            extract.check_keys(bad)

    def test_extract_checks_every_line_before_returning(self):
        narrower = {"question.closed": {"question_id", "outcome"}}
        with mock.patch.dict(extract.OUTPUT_ALLOWLIST, narrower):
            with self.assertRaises(AssertionError):
                self.run_extract()

    def test_work_history_window_kind_and_clip(self):
        events, summary = self.run_extract()
        ups = self.of(events, "work.upsert")
        self.assertEqual([e["seq"] for e in ups], [1, 2, 3, 4, 5, 6])  # seq 7 is after TO
        self.assertEqual(ups[1]["id"], EMP + ":2")
        self.assertEqual(ups[1]["data"]["waiting_on"], ["question-1"])
        self.assertEqual(ups[1]["data"]["waiting_for"], "Bob's review")
        self.assertEqual(ups[4]["data"]["kind"], "routine")
        self.assertEqual(ups[0]["data"]["kind"], "assignment")
        self.assertEqual(len(ups[3]["data"]["title"]), 200)
        self.assertEqual(summary["clipped"], {"title": 1})

    def test_run_attribution(self):
        events, summary = self.run_extract()
        runs = {e["data"]["run_id"]: e["data"] for e in self.of(events, "run.ended")}
        self.assertEqual(sorted(runs), ["run-bad", "run-msg", "run-rec", "run-ref", "run-unk"])
        self.assertEqual((runs["run-rec"]["attribution"], runs["run-rec"]["work_ids"]), ("recorded", ["work-a", "work-b"]))
        self.assertEqual((runs["run-ref"]["attribution"], runs["run-ref"]["work_ids"]), ("inferred", ["work-b"]))
        self.assertEqual((runs["run-bad"]["attribution"], runs["run-bad"]["work_ids"]), ("none", []))
        self.assertEqual((runs["run-msg"]["attribution"], runs["run-msg"]["work_ids"]), ("inferred", ["work-c"]))
        self.assertIsNone(runs["run-unk"]["cost_usd"])
        self.assertEqual(runs["run-unk"]["outcome"], "failed")
        self.assertEqual(summary["attribution"], {"recorded": 1, "inferred": 2, "none": 2})

    def test_questions(self):
        events, _ = self.run_extract()
        opened = {e["data"]["question_id"]: e["data"] for e in self.of(events, "question.opened")}
        self.assertEqual(sorted(opened), ["question-1", "question-2", "question-3"])
        self.assertEqual([opened[q]["to_kind"] for q in sorted(opened)], ["human", "employee", "system"])
        closed = {e["data"]["question_id"]: e["data"]["outcome"] for e in self.of(events, "question.closed")}
        self.assertEqual(closed, {"question-2": "answered", "question-3": "withdrawn"})

    def test_output_file_is_private_and_never_overwritten(self):
        events, _ = self.run_extract()
        out = os.path.join(self.dir, "out")
        old_umask = os.umask(0)  # the mode must come from the code, not from a strict umask
        try:
            path = extract.write_ndjson(events, out)
        finally:
            os.umask(old_umask)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(out).st_mode), 0o700)
        with self.assertRaises(OSError):
            extract.write_ndjson(events, out)

    def checker(self, events_path):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = check_replay.main([self.home, events_path, "--from", FROM, "--to", TO])
        return rc, buf.getvalue()

    def test_checker_passes_on_a_true_replay(self):
        events, _ = self.run_extract()
        rc, text = self.checker(extract.write_ndjson(events, os.path.join(self.dir, "out")))
        self.assertEqual(rc, 0, text)
        self.assertIn("total (cents)        OK    source=500 server=500", text)  # 1.25 + 2.5 + 0.75 + 0.5
        self.assertIn("attributed (cents)   OK    source=425 server=425", text)
        self.assertIn("RESULT: PASS", text)

    def test_checker_fails_on_a_lossy_replay(self):
        events, _ = self.run_extract()
        for drop in ("run-ref", "work-b"):
            kept = [e for e in events if e["data"].get("run_id") != drop and e["data"].get("work_id") != drop]
            rc, text = self.checker(extract.write_ndjson(kept, os.path.join(self.dir, "out-" + drop)))
            self.assertEqual(rc, 1, drop)
            self.assertIn("RESULT: FAIL", text)


    def test_checker_fails_when_only_the_oldest_blocker_moves(self):
        events, _ = self.run_extract()
        for e in events:
            if e["type"] == "work.upsert" and e["seq"] == 2:  # work-a starts waiting later: same set, same costs
                e["data"]["updated_at"] = "2026-12-01T01:30:00Z"
        rc, text = self.checker(extract.write_ndjson(events, os.path.join(self.dir, "out-moved")))
        self.assertEqual(rc, 1, text)
        self.assertIn("waiting set          OK", text)
        self.assertIn("oldest blocker       DIFF", text)

    def test_periodic_extracts_with_different_to_ingest_cleanly(self):
        # F2 (S3 review): a fixed employee.seen id with occurred_at = TO made every extract after the first an
        # id_conflict. Two extracts, the second later and with TO in +00:00 form, go into one server.
        conn = extract.open_readonly(self.home)
        self.addCleanup(conn.close)
        first, _ = extract.extract(conn, FROM, TO)
        second, _ = extract.extract(conn, FROM, "2026-12-04T00:00:00+00:00")
        data_dir = os.path.join(self.dir, "server")
        os.mkdir(data_dir)
        control = Control(data_dir)
        self.addCleanup(control.close)
        store = TenantStore(data_dir, control.add_tenant("periodic"))
        self.addCleanup(store.close)
        now = datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)
        for events in (first, second):
            lines = [json.dumps(e, sort_keys=True) for e in events]
            result = store.ingest(lines, EMP, now)
            self.assertEqual(result["rejected"], [])
        self.assertEqual(store.conn.execute("SELECT COALESCE(SUM(n), 0) FROM diag_counters "
                                            "WHERE name = 'id_conflicts'").fetchone()[0], 0)
        seen = [e for e in second if e["type"] == "employee.seen"]
        self.assertEqual([(e["id"], e["occurred_at"]) for e in seen],
                         [(EMP + ":seen:2026-12-04T00:00:00Z", "2026-12-04T00:00:00Z")])
        key = store.conn.execute("SELECT seen_key FROM employees WHERE id = ?", (EMP,)).fetchone()[0]
        self.assertTrue(key.startswith("2026-12-04T00:00:00"), key)  # the seen time moved to the second TO

    def test_library_call_refuses_a_non_utc_window(self):
        # Codex S3 low (event-d44b7866): the CLI's TS_RE check also guards a direct extract() call, before any read.
        class NoRead:
            def execute(self, *args):
                raise AssertionError("the home was read")

        for frm, to in ((FROM, "2026-12-04T01:00:00+01:00"), (FROM, "2026-12-04T01:00:00"), (FROM, None),
                        ("2026-11-30T19:00:00-05:00", TO)):
            with self.assertRaises(ValueError) as caught:
                extract.extract(NoRead(), frm, to)
            self.assertIn("RFC 3339 UTC", str(caught.exception))
        conn = extract.open_readonly(self.home)
        self.addCleanup(conn.close)
        events, _ = extract.extract(conn, FROM, "2026-12-04T00:00:00+00:00")
        self.assertTrue(events)

if __name__ == "__main__":
    unittest.main()
