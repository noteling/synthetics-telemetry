"""Read-only extract of one Synthetics home into ingest-contract v1 NDJSON (S3; review condition C1).

usage: python3 -m tools.extract STATE_FILE --from TS --to TS [--source ID] [--human ID ...] [--out DIR]

- The state file is opened with a `file:...?mode=ro` URI and `PRAGMA query_only=1`. No copy is made (no `.backup`).
- Every SELECT is in QUERIES below and names only allowlisted columns or JSON paths (`json_extract` inside SQLite), so
  message, question and event bodies, notes, descriptions, memories and evidence never reach this process.
- Output keys are checked against OUTPUT_ALLOWLIST before a line is written; a test asserts they are equal.
- Output: DIR/events.ndjson (DIR from mkdtemp unless --out names a new directory), mode 0600, never overwritten.

What it emits for the window FROM..TO (UTC):
- employee.seen for the home's identity at TO; envelope id `<employee>:seen:<TO>` (TO in Z form), so each periodic
  extract sends a new id and the server's seen time moves instead of rejecting a reused id as id_conflict;
- work.upsert for every work.* audit row up to TO (each row is the work's full public state at that time, so the
  rows are its status history); envelope id `<employee>:<audit seq>`;
- run.ended for runs that ended (finished/failed/interrupted) in FROM..TO. work_ids come from the run_works table
  (#177 (1), attribution `recorded`) when the run has rows there; otherwise inferred by rule A' (the waking events'
  work_id, or work_ref.id when found and valid, plus the work_id of messages sent while the run ran:
  `inferred`); otherwise `none`;
- question.opened / question.closed for questions asked up to TO; to_kind is `employee` for `employee-` ids,
  `human` for ids given with --human, else `system`.
Text over the contract caps (title 200, waiting_for 300) is cut and counted in the summary, never sent over cap.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile

ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|\+00:00)$")
STATUSES = ("ready", "waiting", "done", "cancelled")
RUN_OUTCOMES = ("finished", "failed", "interrupted")
TITLE_MAX, WAITING_FOR_MAX, LIST_MAX = 200, 300, 50

QUERIES = {
    "identity": "SELECT id, json_extract(data, '$.name'), json_extract(data, '$.role') FROM identity LIMIT 1",
    "works": (
        "SELECT seq, at, json_extract(data, '$.id'), json_extract(data, '$.title'), json_extract(data, '$.status'), "
        "json_extract(data, '$.priority'), json_extract(data, '$.waiting_for'), json_extract(data, '$.wake_at'), "
        "json_extract(data, '$.waiting_question_ids'), json_extract(data, '$.waiting_question_id'), "
        "json_extract(data, '$.updated_at'), json_type(data, '$.routine') "
        "FROM audit WHERE action LIKE 'work.%' AND at <= ? ORDER BY seq"),
    "runs": (
        "SELECT json_extract(data, '$.id'), json_extract(data, '$.started_at'), json_extract(data, '$.finished_at'), "
        "json_extract(data, '$.status'), json_extract(data, '$.cost'), json_extract(data, '$.event_ids') "
        "FROM runs WHERE json_extract(data, '$.finished_at') >= ? AND json_extract(data, '$.finished_at') <= ? "
        "ORDER BY json_extract(data, '$.finished_at'), id"),
    "run_works": "SELECT run_id, work_id FROM run_works ORDER BY run_id, work_id",
    "event_works": (
        "SELECT id, json_extract(data, '$.work_id'), json_extract(data, '$.work_ref.id'), "
        "json_extract(data, '$.work_ref.found'), json_extract(data, '$.work_ref.valid') FROM events"),
    "sent_works": (
        "SELECT json_extract(data, '$.created_at'), json_extract(data, '$.work_id') FROM messages "
        "WHERE json_extract(data, '$.sender') IS NOT NULL AND json_extract(data, '$.work_id') IS NOT NULL"),
    "questions": (
        "SELECT id, json_extract(data, '$.to_id'), json_extract(data, '$.to'), json_extract(data, '$.work_id'), "
        "json_extract(data, '$.created_at'), json_extract(data, '$.status'), json_extract(data, '$.answered_at'), "
        "json_extract(data, '$.withdrawn_at') FROM questions WHERE json_extract(data, '$.created_at') <= ? "
        "ORDER BY json_extract(data, '$.created_at'), id"),
}

ENVELOPE_KEYS = {"v", "id", "type", "occurred_at", "source", "seq", "employee", "data"}
OUTPUT_ALLOWLIST = {
    "employee.seen": {"name", "role", "kind"},
    "work.upsert": {"work_id", "title", "status", "kind", "priority", "waiting_for", "wake_at", "waiting_on",
                    "updated_at"},
    "run.ended": {"run_id", "started_at", "ended_at", "outcome", "cost_usd", "work_ids", "attribution"},
    "question.opened": {"question_id", "to", "to_kind", "work_id", "asked_at"},
    "question.closed": {"question_id", "outcome", "closed_at"},
}


def open_readonly(path):
    if not os.path.isfile(path):
        raise SystemExit("no such state file: %s" % path)
    conn = sqlite3.connect("file:%s?mode=ro" % os.path.abspath(path), uri=True)
    conn.execute("PRAGMA query_only=1")
    return conn


def _ts(value):
    return value if isinstance(value, str) and TS_RE.match(value) else None


def _id(value):
    return value if isinstance(value, str) and ID_RE.match(value) else None


def _ids(values):
    return sorted({v for v in values if _id(v)})[:LIST_MAX]


def _clip(text, cap, counter, name):
    if text is None:
        return None
    text = str(text)
    if len(text) > cap:
        counter[name] = counter.get(name, 0) + 1
        return text[:cap - 1] + "…"
    return text


def _json_list(text):
    if text is None:
        return []
    try:
        value = json.loads(text)
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def extract(conn, frm, to, source=None, humans=()):
    """[(envelope dict)] in emit order, and a summary dict. FROM and TO are RFC 3339 UTC (Z or +00:00): the window
    compares them as text with stored UTC times, and TO names the employee.seen id. Anything else raises ValueError
    before the home is read (the CLI checks the same rule)."""
    for name, value in (("FROM", frm), ("TO", to)):
        if not isinstance(value, str) or not TS_RE.match(value):
            raise ValueError("%s must be an RFC 3339 UTC timestamp (Z or +00:00), e.g. 2026-11-30T19:00:00Z; got %r"
                             % (name, value))
    summary = {"clipped": {}, "skipped": {}}
    skipped = summary["skipped"]

    def skip(why):
        skipped[why] = skipped.get(why, 0) + 1

    emp_id, name, role = conn.execute(QUERIES["identity"]).fetchone()
    source = source or emp_id
    out = []

    def env(eid, etype, at, data, seq=None):
        e = {"v": 1, "id": eid, "type": etype, "occurred_at": at, "source": source, "employee": emp_id, "data": data}
        if seq is not None:
            e["seq"] = seq
        out.append(e)

    seen_at = to[:-6] + "Z" if to.endswith("+00:00") else to  # one id per instant, and ID_RE has no '+'
    env("%s:seen:%s" % (emp_id, seen_at), "employee.seen", seen_at,
        {"name": _clip(name or emp_id, 120, summary["clipped"], "name"), "role": _clip(role, 120, summary["clipped"],
                                                                                         "role"), "kind": "employee"})

    known_works = set()
    for (seq, at, wid, title, status, prio, waiting_for, wake_at, wq_ids, wq_id, updated_at,
         routine) in conn.execute(QUERIES["works"], (to,)):
        if not (_id(wid) and _ts(at) and status in STATUSES and title):
            skip("work_row")
            continue
        known_works.add(wid)
        waiting_on = _ids(_json_list(wq_ids) or ([wq_id] if wq_id else []))
        env("%s:%d" % (emp_id, seq), "work.upsert", at, {
            "work_id": wid, "title": _clip(title, TITLE_MAX, summary["clipped"], "title"), "status": status,
            "kind": "routine" if routine == "object" else "assignment",
            "priority": prio if isinstance(prio, int) and not isinstance(prio, bool) else None,
            "waiting_for": _clip(waiting_for, WAITING_FOR_MAX, summary["clipped"], "waiting_for") or None,
            "wake_at": _ts(wake_at), "waiting_on": waiting_on, "updated_at": _ts(updated_at) or at}, seq)

    recorded = {}
    for run_id, work_id in conn.execute(QUERIES["run_works"]):
        recorded.setdefault(run_id, set()).add(work_id)
    woke = {}
    for eid, work_id, ref_id, found, valid in conn.execute(QUERIES["event_works"]):
        w = work_id or (ref_id if found and valid else None)
        if w:
            woke[eid] = w
    sent = [(at, w) for at, w in conn.execute(QUERIES["sent_works"]) if isinstance(at, str)]

    attribution_counts = {"recorded": 0, "inferred": 0, "none": 0}
    for run_id, started, finished, status, cost, event_ids in conn.execute(QUERIES["runs"], (frm, to)):
        if not (_id(run_id) and _ts(started) and _ts(finished) and status in RUN_OUTCOMES):
            skip("run_row")
            continue
        if run_id in recorded:
            works, how = recorded[run_id], "recorded"
        else:
            works = {woke[e] for e in _json_list(event_ids) if e in woke}
            works |= {w for at, w in sent if started <= at <= finished}
            how = "inferred" if works else "none"
        work_ids = _ids(works)
        if not work_ids:
            how = "none"
        attribution_counts[how] += 1
        if isinstance(cost, bool) or not isinstance(cost, (int, float)) or cost < 0:
            cost = None
        env("%s:run:%s" % (emp_id, run_id), "run.ended", finished, {
            "run_id": run_id, "started_at": started, "ended_at": finished, "outcome": status, "cost_usd": cost,
            "work_ids": work_ids, "attribution": how})
    summary["attribution"] = attribution_counts

    humans = set(humans)
    for qid, to_id, to_alias, work_id, asked, status, answered_at, withdrawn_at in conn.execute(
            QUERIES["questions"], (to,)):
        target = _id(to_id) or _id(to_alias)
        if not (_id(qid) and target and _ts(asked)):
            skip("question_row")
            continue
        kind = "employee" if target.startswith("employee-") else ("human" if target in humans else "system")
        env("%s:qo:%s" % (emp_id, qid), "question.opened", asked, {
            "question_id": qid, "to": target, "to_kind": kind, "work_id": _id(work_id), "asked_at": asked})
        closed = None
        if status == "answered" and _ts(answered_at) and answered_at <= to:
            closed = ("answered", answered_at)
        elif status == "withdrawn" and _ts(withdrawn_at) and withdrawn_at <= to:
            closed = ("withdrawn", withdrawn_at)
        if closed:
            env("%s:qc:%s" % (emp_id, qid), "question.closed", closed[1], {
                "question_id": qid, "outcome": closed[0], "closed_at": closed[1]})

    for e in out:
        check_keys(e)
    counts = {}
    for e in out:
        counts[e["type"]] = counts.get(e["type"], 0) + 1
    summary["events"] = counts
    summary["employee"] = emp_id
    return out, summary


def check_keys(event):
    if set(event) - ENVELOPE_KEYS:
        raise AssertionError("envelope keys outside the allowlist: %s" % sorted(set(event) - ENVELOPE_KEYS))
    allowed = OUTPUT_ALLOWLIST[event["type"]]
    if set(event["data"]) != allowed:
        raise AssertionError("%s data keys %s != allowlist %s" % (event["type"], sorted(event["data"]),
                                                                   sorted(allowed)))


def write_ndjson(events, out_dir=None):
    if out_dir is None:
        out_dir = tempfile.mkdtemp(prefix="tlm-extract-")
    else:
        os.mkdir(out_dir, 0o700)
    path = os.path.join(out_dir, "events.ndjson")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps(e, sort_keys=True, separators=(",", ":")) + "\n")
    return path


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m tools.extract", description=__doc__.splitlines()[0])
    p.add_argument("state_file")
    p.add_argument("--from", dest="frm", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--source")
    p.add_argument("--human", action="append", default=[])
    p.add_argument("--out")
    args = p.parse_args(argv)
    for ts in (args.frm, args.to):
        if not TS_RE.match(ts):
            p.error("timestamps are RFC 3339 UTC, e.g. 2026-11-30T19:00:00Z")
    conn = open_readonly(args.state_file)
    try:
        events, summary = extract(conn, args.frm, args.to, args.source, args.human)
    finally:
        conn.close()
    summary["path"] = write_ndjson(events, args.out)
    json.dump(summary, sys.stdout, sort_keys=True, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
