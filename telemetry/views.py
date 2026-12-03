"""The two v1 views (Now, Assignments) and diagnostics, computed at read time from one tenant file.

Every function takes a TenantStore and the read time; nothing here can name another tenant.
"""
from __future__ import annotations

import json
from datetime import timedelta

from .contract import format_ts, parse_ts

OPEN_RUN_HOURS = 2
WINDOW_DAYS = 7
OPEN = ("ready", "waiting")


def _money(x):
    return round(float(x), 6)


def _age(now, ts):
    return int((now - parse_ts(ts)).total_seconds())


def _history(conn):
    """work_id -> [(status, at)] sorted by the same key as the works LWW."""
    out = {}
    for work_id, status, at in conn.execute(
            "SELECT work_id, status, at FROM work_status_history ORDER BY work_id, sort_key"):
        out.setdefault(work_id, []).append((status, at))
    return out


def _since(rows, status):
    """`at` of the earliest row of the trailing run of `status` (note edits don't reset it)."""
    since = None
    for row_status, at in reversed(rows):
        if row_status != status:
            break
        since = at
    return since


def _works(conn):
    history = _history(conn)
    works = []
    for row in conn.execute(
            "SELECT id, employee, title, status, kind, priority, waiting_for, wake_at, waiting_on "
            "FROM works ORDER BY id"):
        work = dict(zip(("work_id", "employee", "title", "status", "kind", "priority", "waiting_for", "wake_at",
                         "waiting_on"), row))
        rows = history.get(work["work_id"], [])
        work["status_since"] = _since(rows, work["status"])
        work["first_seen"] = min(at for _, at in rows)
        works.append(work)
    return works


def _top_open(works):
    """Synthetics order: ready before waiting, then priority (high first), then work id."""
    open_works = [w for w in works if w["status"] in OPEN and w["kind"] == "assignment"]
    open_works.sort(key=lambda w: (0 if w["status"] == "ready" else 1, -(w["priority"] or 0), w["work_id"]))
    return open_works[0] if open_works else None


def _employees(conn):
    return [dict(zip(("employee", "name", "last_received_at"), r)) for r in conn.execute(
        "SELECT id, COALESCE(name, id), last_received_at FROM employees WHERE kind = 'employee' ORDER BY id")]


def now_view(store, now):
    conn = store.conn
    now_s = format_ts(now)
    open_cutoff = format_ts(now - timedelta(hours=OPEN_RUN_HOURS))
    works = _works(conn)
    titles = {w["work_id"]: w["title"] for w in works}
    open_runs = {}
    for run_id, employee, started_at, work_ids in conn.execute(
            "SELECT s.run_id, s.employee, s.started_at, s.work_ids FROM run_starts s "
            "LEFT JOIN runs r ON r.id = s.run_id WHERE r.id IS NULL ORDER BY s.started_at DESC, s.run_id"):
        open_runs.setdefault(employee, []).append((run_id, started_at, json.loads(work_ids)))
    last_end = dict(conn.execute("SELECT employee, MAX(ended_at) FROM runs GROUP BY employee").fetchall())
    questions = {}
    for qid, employee, to_id, work_id, asked_at in conn.execute(
            "SELECT id, employee, to_id, work_id, asked_at FROM questions "
            "WHERE closed_at IS NULL AND to_kind = 'human' AND asked_at IS NOT NULL ORDER BY asked_at, id"):
        questions.setdefault(employee, []).append(
            {"question_id": qid, "to": to_id, "work_id": work_id, "asked_at": asked_at, "age_s": _age(now, asked_at)})

    cards = []
    for emp in _employees(conn):
        eid = emp["employee"]
        mine = [w for w in works if w["employee"] == eid]
        runs = open_runs.get(eid, [])
        live = [r for r in runs if r[1] >= open_cutoff]
        stale = [r for r in runs if r[1] < open_cutoff]
        top = _top_open(mine)
        waiting_on = None
        if live:
            state, since, run_works = "working", live[0][1], live[0][2]
        elif stale:
            state, since, run_works = "unknown", stale[0][1], stale[0][2]
        else:
            run_works = None
            if top is not None and top["status"] == "waiting":
                state, since = "waiting", top["status_since"]
                targets = [q["to"] for q in questions.get(eid, []) if q["work_id"] == top["work_id"]]
                waiting_on = top["waiting_for"] or (", ".join(targets) if targets else None)
            elif top is not None:
                state, since = "ready", top["status_since"]
            else:
                state, since = "idle", last_end.get(eid)
        if run_works is not None:
            current = [{"work_id": w, "title": titles.get(w)} for w in run_works]
        else:
            current = [] if top is None else [{"work_id": top["work_id"], "title": top["title"]}]
        blockers = [w for w in mine if w["status"] == "waiting" and w["kind"] == "assignment"]
        blockers.sort(key=lambda w: (w["status_since"], w["work_id"]))
        blocker = None
        if blockers:
            b = blockers[0]
            blocker = {"work_id": b["work_id"], "title": b["title"], "waiting_for": b["waiting_for"],
                       "since": b["status_since"], "wake_at": b["wake_at"],
                       "overdue": b["wake_at"] is not None and b["wake_at"] < now_s}
        owner_q = questions.get(eid, [])
        overdue = any(w["wake_at"] is not None and w["wake_at"] < now_s for w in blockers)
        needs_human = bool(owner_q) or overdue or state == "unknown"
        cards.append({
            "employee": eid, "name": emp["name"], "state": state, "since": since, "waiting_on": waiting_on,
            "current": current, "oldest_blocker": blocker, "owner_questions": owner_q,
            "needs_human": needs_human, "last_received_at": emp["last_received_at"]})

    rank = {"waiting": 3, "ready": 4, "working": 5, "idle": 6, "unknown": 2}

    def sort_key(card):
        if card["owner_questions"]:
            return (1, card["owner_questions"][0]["asked_at"], card["employee"])
        if card["needs_human"]:
            return (2, card["since"] or "", card["employee"])
        return (rank[card["state"]], card["since"] or "", card["employee"])

    cards.sort(key=sort_key)
    return {"as_of": now_s, "employees": cards}


def _run_costs(conn):
    """run rows: id, employee, ended_at, cost_usd, attribution, work_ids(list)."""
    shares = {}
    for run_id, work_id, share in conn.execute("SELECT run_id, work_id, share FROM run_works"):
        shares.setdefault(run_id, []).append((work_id, share))
    runs = []
    for run_id, employee, ended_at, cost, attribution in conn.execute(
            "SELECT id, employee, ended_at, cost_usd, attribution FROM runs ORDER BY id"):
        runs.append({"run_id": run_id, "employee": employee, "ended_at": ended_at, "cost_usd": cost,
                     "attribution": attribution, "shares": shares.get(run_id, [])})
    return runs


def assignments_view(store, now, window_days=WINDOW_DAYS):
    conn = store.conn
    settings = store.settings()
    now_s = format_ts(now)
    burn_from = format_ts(now - timedelta(hours=settings["burn_hours"]))
    window_from = format_ts(now - timedelta(days=window_days))
    works = _works(conn)
    runs = _run_costs(conn)
    evidence = {}
    for work_id, level, kind, ref, note in conn.execute(
            "SELECT work_id, level, kind, ref, note FROM evidence ORDER BY work_id, event_id, idx"):
        evidence.setdefault(work_id, []).append(
            {"level": level, "kind": kind, "ref": ref, "note": note, "link": ref.startswith("https://")})

    per_work = {}
    for run in runs:
        for work_id, share in run["shares"]:
            acc = per_work.setdefault(work_id, {"cost": 0.0, "recorded": 0.0, "inferred": 0.0, "sessions": 0,
                                                "unknown": 0, "recent": 0.0})
            acc["sessions"] += 1
            if run["cost_usd"] is None:
                acc["unknown"] += 1
                continue
            part = run["cost_usd"] * share
            acc["cost"] += part
            if run["attribution"] in ("recorded", "inferred"):
                acc[run["attribution"]] += part
            if run["ended_at"] >= burn_from:
                acc["recent"] += part
    empty = {"cost": 0.0, "recorded": 0.0, "inferred": 0.0, "sessions": 0, "unknown": 0, "recent": 0.0}

    rows, upkeep = [], {}
    done_at = {}
    for w in works:
        acc = per_work.get(w["work_id"], empty)
        if w["kind"] == "routine":
            up = upkeep.setdefault(w["employee"], {"employee": w["employee"], "works": 0, "cost_usd": 0.0,
                                                   "sessions": 0, "unknown_cost_sessions": 0})
            up["works"] += 1
            up["cost_usd"] = _money(up["cost_usd"] + acc["cost"])
            up["sessions"] += acc["sessions"]
            up["unknown_cost_sessions"] += acc["unknown"]
            continue
        items = evidence.get(w["work_id"], [])
        done = w["status"] == "done"
        if done:
            done_at[w["work_id"]] = w["status_since"]
        dwe = None
        if done and not any(i["level"] in ("observed", "verified") for i in items):
            dwe = "override" if any(i["level"] == "override" for i in items) else "missing"
        burning = (w["status"] in OPEN and w["status_since"] < burn_from and acc["recent"] >= settings["burn_usd"])
        rows.append({
            "work_id": w["work_id"], "employee": w["employee"], "title": w["title"], "priority": w["priority"],
            "status": w["status"], "status_since": w["status_since"], "first_seen": w["first_seen"],
            "age_s": _age(now, w["first_seen"]), "done_at": w["status_since"] if done else None,
            "cost_usd": _money(acc["cost"]),
            "cost_by_attribution": {"recorded": _money(acc["recorded"]), "inferred": _money(acc["inferred"])},
            "sessions": acc["sessions"], "unknown_cost_sessions": acc["unknown"], "evidence": items,
            "flags": {"open_and_burning": burning, "done_without_evidence": dwe}})
    rows.sort(key=lambda r: (r["employee"], -(r["priority"] or 0), r["work_id"]))

    employees = []
    for emp in _employees(conn):
        eid = emp["employee"]
        total = attributed = unattributed = 0.0
        unknown = sessions = 0
        for run in runs:
            if run["employee"] != eid or run["ended_at"] < window_from:
                continue
            sessions += 1
            if run["cost_usd"] is None:
                unknown += 1
                continue
            total += run["cost_usd"]
            if run["shares"]:
                attributed += run["cost_usd"]
            else:
                unattributed += run["cost_usd"]
        done_rows = [r for r in rows if r["employee"] == eid and r["done_at"] and r["done_at"] >= window_from]
        cpd = _money(sum(r["cost_usd"] for r in done_rows) / len(done_rows)) if done_rows else None
        employees.append({"employee": eid, "total_usd": _money(total), "attributed_usd": _money(attributed),
                          "unattributed_usd": _money(unattributed), "unknown_cost_sessions": unknown,
                          "sessions": sessions, "done": len(done_rows), "cost_per_done_usd": cpd})

    days = {}

    def day_row(eid, day):
        return days.setdefault((eid, day), {"employee": eid, "day": day, "cost_usd": 0.0, "sessions": 0,
                                            "unknown_cost_sessions": 0, "done": 0})
    for run in runs:
        d = day_row(run["employee"], run["ended_at"][:10])
        d["sessions"] += 1
        if run["cost_usd"] is None:
            d["unknown_cost_sessions"] += 1
        else:
            d["cost_usd"] = _money(d["cost_usd"] + run["cost_usd"])
    for r in rows:
        if r["done_at"]:
            day_row(r["employee"], r["done_at"][:10])["done"] += 1

    return {"as_of": now_s, "window_days": window_days, "settings": settings, "assignments": rows,
            "upkeep": [upkeep[k] for k in sorted(upkeep)], "employees": employees,
            "days": [days[k] for k in sorted(days)]}


def diagnostics_view(store, now):
    conn = store.conn
    counters = {}
    for source, name, n in conn.execute("SELECT source, name, n FROM diag_counters"):
        counters.setdefault(source, {})[name] = n
    stats = {}
    for source, events, last_seq, last_received, clamped in conn.execute(
            "SELECT source, COUNT(*), MAX(seq), MAX(received_at), SUM(clamped) FROM events GROUP BY source"):
        stats[source] = (events, last_seq, last_received, clamped)
    gaps = {}
    prev = {}
    for source, seq in conn.execute(
            "SELECT DISTINCT source, seq FROM events WHERE seq IS NOT NULL ORDER BY source, seq"):
        if source in prev and seq > prev[source] + 1:
            gaps.setdefault(source, []).append({"from": prev[source] + 1, "to": seq - 1})
        prev[source] = seq
    out = []
    for source in sorted(set(stats) | set(counters)):
        events, last_seq, last_received, clamped = stats.get(source, (0, None, None, 0))
        out.append({"source": source, "events": events, "last_seq": last_seq, "last_received_at": last_received,
                    "id_conflicts": counters.get(source, {}).get("id_conflicts", 0), "clamped": clamped or 0,
                    "gaps": gaps.get(source, [])})
    return {"sources": out}
