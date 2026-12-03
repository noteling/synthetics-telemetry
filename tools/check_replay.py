"""Independent check of an extract (S3): replay its NDJSON into a fresh server and compare with the source home.

usage: python3 -m tools.check_replay STATE_FILE EVENTS_NDJSON --from TS --to TS

This file shares no code with tools/extract.py. From the source it computes, by its own SQL:
  total    the cost of runs that ended (finished/failed/interrupted) in FROM..TO, unknown cost left out;
  attributed  the cost of those runs that name a work: a run_works row (#177 (1)), or a waking event with work_id
           or a found+valid work_ref.id, or a message sent with a work_id while the run ran;
  waiting  the assignments (not routines) whose last work.* audit row up to TO says waiting;
  oldest   the waiting assignment that has waited longest (start of its trailing waiting rows, dated by the
           work's own updated_at as the contract orders a work's history), ties by work id.
It then ingests the NDJSON into a temporary data dir through the WSGI app (server clock = TO) and reads
/v1/assignments.json and /v1/now.json with a read token. Acceptance: totals equal to the cent, the waiting set equal,
the oldest blocker equal. Like the extract, the source is opened read-only (mode=ro URI, query_only) and only
allowlisted columns / JSON paths are selected. Exit 0 when everything matches, 1 otherwise.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone

SOURCE_SQL = {
    "employee": "SELECT id FROM identity LIMIT 1",
    "window_runs": (
        "SELECT r.id, json_extract(r.data, '$.cost'), ("
        "  EXISTS (SELECT 1 FROM run_works rw WHERE rw.run_id = r.id)"
        "  OR EXISTS (SELECT 1 FROM json_each(r.data, '$.event_ids') x JOIN events e ON e.id = x.value"
        "     WHERE json_extract(e.data, '$.work_id') IS NOT NULL"
        "        OR (json_extract(e.data, '$.work_ref.found') AND json_extract(e.data, '$.work_ref.valid')"
        "            AND json_extract(e.data, '$.work_ref.id') IS NOT NULL))"
        "  OR EXISTS (SELECT 1 FROM messages m WHERE json_extract(m.data, '$.sender') IS NOT NULL"
        "     AND json_extract(m.data, '$.work_id') IS NOT NULL"
        "     AND json_extract(m.data, '$.created_at') >= json_extract(r.data, '$.started_at')"
        "     AND json_extract(m.data, '$.created_at') <= json_extract(r.data, '$.finished_at'))"
        ") FROM runs r WHERE json_extract(r.data, '$.status') IN ('finished', 'failed', 'interrupted')"
        " AND json_extract(r.data, '$.finished_at') >= ? AND json_extract(r.data, '$.finished_at') <= ?"),
    "work_rows": (
        "SELECT json_extract(data, '$.id'), COALESCE(json_extract(data, '$.updated_at'), at), "
        "json_extract(data, '$.status'), json_type(data, '$.routine') "
        "FROM audit WHERE action LIKE 'work.%' AND at <= ? "
        "ORDER BY COALESCE(json_extract(data, '$.updated_at'), at), seq"),
}


def source_numbers(path, frm, to):
    conn = sqlite3.connect("file:%s?mode=ro" % os.path.abspath(path), uri=True)
    conn.execute("PRAGMA query_only=1")
    try:
        employee = conn.execute(SOURCE_SQL["employee"]).fetchone()[0]
        total = attributed = 0.0
        runs = 0
        for _run_id, cost, named in conn.execute(SOURCE_SQL["window_runs"], (frm, to)):
            runs += 1
            if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0:
                total += cost
                if named:
                    attributed += cost
        history = {}
        for work_id, at, status, routine in conn.execute(SOURCE_SQL["work_rows"], (to,)):
            if work_id:
                history.setdefault(work_id, []).append((at, status, routine == "object"))
    finally:
        conn.close()
    waiting = {}
    for work_id, rows in history.items():
        at, status, routine = rows[-1]
        if status != "waiting" or routine:
            continue
        since = at
        for row_at, row_status, _ in reversed(rows):
            if row_status != "waiting":
                break
            since = row_at
        waiting[work_id] = since
    oldest = min(waiting.items(), key=lambda kv: (kv[1], kv[0])) if waiting else None
    return {"employee": employee, "runs": runs, "total_cents": round(total * 100), "attributed_cents":
            round(attributed * 100), "waiting": sorted(waiting), "oldest": list(oldest) if oldest else None}


def _call(app, method, path, body=b"", token=None):
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": "", "SERVER_NAME": "replay",
               "SERVER_PORT": "80", "SERVER_PROTOCOL": "HTTP/1.1", "REMOTE_ADDR": "127.0.0.1", "wsgi.version": (1, 0),
               "wsgi.url_scheme": "http", "wsgi.input": io.BytesIO(body), "wsgi.errors": io.StringIO(),
               "wsgi.multithread": False, "wsgi.multiprocess": False, "wsgi.run_once": False,
               "CONTENT_LENGTH": str(len(body))}
    if body:
        environ["CONTENT_TYPE"] = "application/x-ndjson"
    if token:
        environ["HTTP_AUTHORIZATION"] = "Bearer " + token
    got = {}
    chunks = app(environ, lambda status, headers, exc_info=None: got.update(status=status))
    data = b"".join(chunks)
    return int(got["status"].split()[0]), json.loads(data.decode("utf-8"))


def _batches(lines, max_lines=400, max_bytes=400 * 1024):
    batch, size = [], 0
    for line in lines:
        n = len(line.encode("utf-8")) + 1
        if batch and (len(batch) >= max_lines or size + n > max_bytes):
            yield batch
            batch, size = [], 0
        batch.append(line)
        size += n
    if batch:
        yield batch


def server_numbers(ndjson_path, employee, to):
    from telemetry.app import make_app
    from telemetry.store import Control
    clock = datetime.strptime(to.replace("+00:00", "Z")[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    data_dir = tempfile.mkdtemp(prefix="tlm-replay-")
    try:
        control = Control(data_dir)
        try:
            tenant = control.add_tenant("replay")
            with open(ndjson_path, encoding="utf-8") as fh:
                lines = [l for l in fh.read().splitlines() if l.strip()]
            sources = sorted({json.loads(l)["source"] for l in lines})
            ingest = {s: control.issue_token(tenant, "ingest", s) for s in sources}
            read = control.issue_token(tenant, "read", "checker")
        finally:
            control.close()
        app = make_app(data_dir, clock=lambda: clock, rate_per_s=1e6, burst=1e6)
        try:
            accepted, rejected = 0, []
            for source in sources:
                mine = [l for l in lines if json.loads(l)["source"] == source]
                for batch in _batches(mine):
                    code, result = _call(app, "POST", "/v1/ingest", ("\n".join(batch) + "\n").encode("utf-8"),
                                         ingest[source])
                    if code != 200:
                        raise SystemExit("ingest answered %d: %s" % (code, result))
                    accepted += result["accepted"]
                    rejected += result["rejected"]
            _, assignments = _call(app, "GET", "/v1/assignments.json", token=read)
            _, now = _call(app, "GET", "/v1/now.json", token=read)
        finally:
            app.close()
    finally:
        shutil.rmtree(data_dir, True)
    emp = [e for e in assignments["employees"] if e["employee"] == employee]
    card = [c for c in now["employees"] if c["employee"] == employee]
    blocker = card[0]["oldest_blocker"] if card else None
    return {"accepted": accepted, "rejected": len(rejected), "sessions": emp[0]["sessions"] if emp else 0,
            "total_cents": round(emp[0]["total_usd"] * 100) if emp else 0,
            "attributed_cents": round(emp[0]["attributed_usd"] * 100) if emp else 0,
            "waiting": sorted(r["work_id"] for r in assignments["assignments"]
                              if r["employee"] == employee and r["status"] == "waiting"),
            "oldest": [blocker["work_id"], blocker["since"]] if blocker else None}


def compare(src, srv):
    checks = [("runs == sessions", src["runs"], srv["sessions"]),
              ("total (cents)", src["total_cents"], srv["total_cents"]),
              ("attributed (cents)", src["attributed_cents"], srv["attributed_cents"]),
              ("waiting set", src["waiting"], srv["waiting"]),
              ("oldest blocker", src["oldest"], srv["oldest"]),
              ("rejected lines", 0, srv["rejected"])]
    return [(name, a == b, a, b) for name, a, b in checks]


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m tools.check_replay", description=__doc__.splitlines()[0])
    p.add_argument("state_file")
    p.add_argument("events")
    p.add_argument("--from", dest="frm", required=True)
    p.add_argument("--to", required=True)
    args = p.parse_args(argv)
    src = source_numbers(args.state_file, args.frm, args.to)
    srv = server_numbers(args.events, src["employee"], args.to)
    ok = True
    print("employee %s window %s .. %s; accepted %d lines" % (src["employee"], args.frm, args.to, srv["accepted"]))
    for name, same, a, b in compare(src, srv):
        ok = ok and same
        shown = (lambda v: "%d items" % len(v) if isinstance(v, list) and len(v) > 3 else v)
        print("%-20s %s  source=%s server=%s" % (name, "OK  " if same else "DIFF", shown(a), shown(b)))
    print("RESULT: %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
