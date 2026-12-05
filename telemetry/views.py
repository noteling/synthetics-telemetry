"""The views (Now, Assignments) and diagnostics, computed at read time from one tenant file.

Now v2 adds a health verdict per employee (classify_health), computed here from observations only: a threshold
changed in settings re-colours history without any client resending.

Every function takes a TenantStore and the read time; nothing here can name another tenant.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

from .contract import format_ts, parse_ts

OPEN_RUN_HOURS = 2
WINDOW_DAYS = 7
OPEN = ("ready", "waiting")
STALE_HOURS = 24  # plain3: an open assignment that has not moved for longer than this leaves its employee idle
FOCUS_SESSIONS = 6  # plain3: how many recent sessions decide which assignment a card shows


def _money(x):
    return round(float(x), 6)


# ROI S1 ("Results", Codex GO 12-05): what an assignment delivered, in words a human reads. Links first, then the
# kind of proof; never the ref itself or the raw note (Q5).
PROOF_WORDS = {"answer": "a reply in the team's messages", "file": "a file kept on this Mac", "commit": "a commit",
               "check": "a test run", "pr": "a link", "url": "a link", "other": "a note"}
OVERRIDE_WORDS = "accepted without proof"


GITHUB_REF = re.compile(r"https://github\.com/[^/]+/[^/]+/(pull|issues|commit)/(\w+)")


def link_text(ref):
    m = GITHUB_REF.match(ref)
    if m:
        return {"pull": "Pull request %s", "issues": "Issue %s"}.get(m.group(1), "Commit") % m.group(2) \
            if m.group(1) != "commit" else "Commit"
    m = re.match(r"https://([^/]+)", ref)
    return "Link on %s" % m.group(1) if m else "Link"


def delivered(items):
    """[{text, href}] for one assignment's evidence: links first, then proof kinds in words (stronger proof first:
    confirmed by someone else, then checked, then tried), each once."""
    rank = {"verified": 0, "observed": 1, "attempted": 2}
    links, words, seen = [], [], set()
    for n, item in enumerate(items):
        if item.get("link"):
            entry = {"text": link_text(item["ref"]), "href": item["ref"]}
        elif item.get("level") == "override":
            entry = {"text": OVERRIDE_WORDS, "href": None}
        else:
            entry = {"text": PROOF_WORDS.get(item.get("kind"), PROOF_WORDS["other"]), "href": None}
        # R12: one issue or PR cited twice (a comment anchor, a trailing slash) is one item
        m = GITHUB_REF.match(entry["href"]) if entry["href"] else None
        key = (entry["text"], m.group(0) if m else entry["href"])
        if key in seen:
            continue
        seen.add(key)
        if entry["href"]:
            links.append(entry)
        else:
            words.append((rank.get(item.get("level"), 3), n, entry))
    return links + [entry for _, _, entry in sorted(words, key=lambda w: (w[0], w[1]))]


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
            "SELECT id, employee, title, status, kind, priority, waiting_for, wake_at, waiting_on, updated_at "
            "FROM works ORDER BY id"):
        work = dict(zip(("work_id", "employee", "title", "status", "kind", "priority", "waiting_for", "wake_at",
                         "waiting_on", "updated_at"), row))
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


def _last_session_end(conn):
    """work_id -> ended_at of the newest finished session attributed to it."""
    return dict(conn.execute(
        "SELECT rw.work_id, MAX(r.ended_at) FROM run_works rw JOIN runs r ON r.id = rw.run_id GROUP BY rw.work_id"
    ).fetchall())


def _sessions(conn):
    """employee -> [{work_id: share}] of its finished sessions, newest first (attributed ones only)."""
    out, order = {}, {}
    for employee, run_id, work_id, share in conn.execute(
            "SELECT r.employee, r.id, rw.work_id, rw.share FROM runs r JOIN run_works rw ON rw.run_id = r.id "
            "ORDER BY r.employee, r.ended_at DESC, r.id DESC"):
        runs = out.setdefault(employee, [])
        if order.get(employee) != run_id:
            order[employee] = run_id
            runs.append({})
        runs[-1][work_id] = runs[-1].get(work_id, 0) + (share or 0)
    return out


def _focus(open_ids, sessions):
    """work_id -> focus score: each of the last FOCUS_SESSIONS sessions that touched an open assignment gives it its
    share, halved for every newer such session. A session spread over many works (bookkeeping) counts little; one
    full newest session outweighs all older ones together."""
    score = {}
    recent = [s for s in sessions if open_ids.intersection(s)][:FOCUS_SESSIONS]
    for i, shares in enumerate(recent):
        for work_id, share in shares.items():
            if work_id in open_ids:
                score[work_id] = score.get(work_id, 0) + share * 0.5 ** i
    return score


def _activity(work, session_end):
    """When an assignment last moved: its own last update or the end of the last session that worked on it."""
    return max(work["updated_at"] or "", session_end.get(work["work_id"]) or "")


def work_line(mine, live_works, questions, session_end, now, sessions=()):
    """plain3: the one assignment a card shows and its state (Codex rulings 12-04).

    Shown: a running session's own open assignments first, else every open assignment; of those the one recent
    sessions focused on (_focus), then the most recently active (_activity), then work id. State: working (a session is open now), idle (no open assignment, or the
    shown one has not moved for STALE_HOURS), ready, or for a waiting work: waiting_on (it has open questions;
    `on` lists who they are to, in asking order), scheduled (a date and no question) or waiting (only a reason)."""
    open_works = [w for w in mine if w["status"] in OPEN and w["kind"] == "assignment"]
    in_session = [w for w in open_works if live_works is not None and w["work_id"] in live_works]
    pool = in_session or open_works
    if not pool:
        return {"work_id": None, "title": None, "state": "working" if live_works is not None else "idle",
                "on": [], "since": None, "wake_at": None, "waiting_for": None, "overdue": False}
    focus = _focus({w["work_id"] for w in open_works}, sessions)
    shown = max(pool, key=lambda w: (focus.get(w["work_id"], 0), _activity(w, session_end), w["work_id"]))
    last = _activity(shown, session_end)
    now_s = format_ts(now)
    qs = _asked_for(questions, shown) if shown["status"] == "waiting" else []
    on = []
    for q in qs:
        if q["to"] not in on:
            on.append(q["to"])
    if live_works is not None:
        state = "working"
    elif last < format_ts(now - timedelta(hours=STALE_HOURS)):
        state = "idle"
    elif shown["status"] == "ready":
        state = "ready"
    elif on:
        state = "waiting_on"
    elif shown["wake_at"]:
        state = "scheduled"
    else:
        state = "waiting"
    return {"work_id": shown["work_id"], "title": shown["title"], "state": state, "on": on, "since": last or None,
            "wake_at": shown["wake_at"], "waiting_for": shown["waiting_for"],
            "overdue": shown["wake_at"] is not None and shown["wake_at"] < now_s}


def _employees(conn):
    return [dict(zip(("employee", "name", "last_received_at"), r)) for r in conn.execute(
        "SELECT id, COALESCE(name, id), last_received_at FROM employees WHERE kind = 'employee' ORDER BY id")]


def display_names(store):
    """id -> name for every employee and human the tenant has seen (pages show names, never IDs)."""
    return {i: n for i, n in store.conn.execute("SELECT id, name FROM employees WHERE name IS NOT NULL AND name != ''")}


AI_FAILURES = ("provider_quota", "provider_outage", "provider_auth", "timeout")
LEVEL_TIER = {"red": 1, "yellow": 2}


def _health_rows(conn):
    out = {}
    for row in conn.execute(
            "SELECT employee, observed_at, received_at, alive, paused_reason, paused_kind, paused_until, "
            "inbox_pending, inbox_oldest_at FROM health ORDER BY employee, sort_key"):
        out.setdefault(row[0], []).append(dict(zip(
            ("observed_at", "received_at", "alive", "paused_reason", "paused_kind", "paused_until", "inbox_pending",
             "inbox_oldest_at"), row[1:])))
    return out


def _ended_runs(conn):
    """employee -> [(ended_at, outcome, failure)] newest first."""
    out = {}
    for employee, ended_at, outcome, failure in conn.execute(
            "SELECT r.employee, r.ended_at, r.outcome, f.failure FROM runs r LEFT JOIN run_failure f ON f.run_id = r.id "
            "ORDER BY r.employee, r.ended_at DESC, r.id DESC"):
        out.setdefault(employee, []).append((ended_at, outcome, failure))
    return out


def _short(ts):
    """A timestamp as people read it in a reason: 2026-12-03 11:40Z (the exact value is in `since`/`detail`)."""
    return "%s %sZ" % (ts[:10], ts[11:16])


def _trailing_since(obs, test):
    """observed_at of the first observation of the trailing run of observations for which test(o) holds."""
    since = None
    for o in reversed(obs):
        if not test(o):
            break
        since = o["observed_at"]
    return since


def classify_health(obs, ended, open_run_at, now, limits):
    """One employee's health verdict. obs: its employee.health rows, oldest first; ended: its ended runs, newest
    first; open_run_at: start of its open session (None if none). First match wins (docs/contract.md, Now v2)."""
    if not obs:
        return {"state": "unknown", "level": "grey", "reason": "health unknown (client v1)", "since": None,
                "detail": None}
    last = obs[-1]
    detail = {"alive": None if last["alive"] is None else bool(last["alive"]),
              "paused": None if last["paused_reason"] is None else {
                  "reason": last["paused_reason"], "kind": last["paused_kind"], "until": last["paused_until"]},
              "inbox_pending": last["inbox_pending"], "inbox_oldest_at": last["inbox_oldest_at"],
              "last_report_at": last["received_at"]}

    def verdict(state, level, reason, since):
        return {"state": state, "level": level, "reason": reason, "since": since, "detail": detail}

    minutes = lambda n: format_ts(now - timedelta(minutes=n))  # noqa: E731
    reason = last["paused_reason"]
    if last["received_at"] < minutes(limits["health_stale_min"]):
        return verdict("down", "red", "down: no reports since %s" % _short(last["received_at"]), last["received_at"])
    # F1: one alive=false pass may be a read between the worker's truncate and its pid write; null never counts.
    if len(obs) >= 2 and obs[-1]["alive"] == 0 and obs[-2]["alive"] == 0:
        return verdict("down", "red", "down: worker not running",
                       _trailing_since(obs, lambda o: o["alive"] == 0))
    k = limits["ai_fail_runs"]
    streak = 0
    for ended_at, outcome, failure in ended:
        if outcome != "failed" or failure not in AI_FAILURES:
            break
        streak += 1
    if streak >= k:
        return verdict("ai_failing", "red", "AI failing: last %d sessions failed (%s)" % (streak, ended[0][2]),
                       ended[streak - 1][0])
    if reason == "recent_failures":
        return verdict("ai_failing", "red", "AI failing: worker stopped after repeated failures",
                       _trailing_since(obs, lambda o: o["paused_reason"] == reason))
    if reason in ("provider", "host_slept"):
        text = "AI failing: %s, retrying" % ("host slept" if reason == "host_slept" else
                                             "provider %s" % (last["paused_kind"] or "unavailable"))
        if last["paused_until"]:
            text += " at %s" % _short(last["paused_until"])
        return verdict("ai_failing", "yellow", text, _trailing_since(obs, lambda o: o["paused_reason"] == reason))
    if open_run_at is not None and open_run_at < minutes(limits["stuck_run_min"]):
        return verdict("stuck", "red", "stuck: session open since %s" % _short(open_run_at), open_run_at)
    oldest = last["inbox_oldest_at"]
    if (open_run_at is None and last["alive"] != 0 and reason is None and last["inbox_pending"] and oldest
            and oldest < minutes(limits["stuck_inbox_min"])):
        return verdict("stuck", "red", "stuck: %d inputs waiting since %s" % (last["inbox_pending"], _short(oldest)), oldest)
    if open_run_at is not None:
        return verdict("working", "green", "working", open_run_at)
    if reason is not None:
        text = "idle: daily limit" if reason == "daily_limit" else "idle: paused"
        if last["paused_until"]:
            text += " until %s" % _short(last["paused_until"])
        return verdict("idle", "yellow", text, _trailing_since(obs, lambda o: o["paused_reason"] == reason))
    since = ended[0][0] if ended else obs[0]["observed_at"]
    return verdict("idle", "green", "idle", since)


def _asked_for(questions, work):
    """The open questions a waiting work waits on: linked by work_id or named in its waiting_on."""
    named = json.loads(work["waiting_on"] or "[]")
    return [q for q in questions if q["work_id"] == work["work_id"] or q["question_id"] in named]


def now_view(store, now):
    conn = store.conn
    now_s = format_ts(now)
    limits = store.health_settings()
    health_rows = _health_rows(conn)
    ended_runs = _ended_runs(conn)
    a2a_cutoff = format_ts(now - timedelta(minutes=limits["a2a_after_min"]))
    open_qs = {}
    for qid, employee, to_id, to_kind, work_id, asked_at in conn.execute(
            "SELECT id, employee, to_id, to_kind, work_id, asked_at FROM questions "
            "WHERE closed_at IS NULL AND asked_at IS NOT NULL ORDER BY asked_at, id"):
        open_qs.setdefault(employee, []).append(
            {"question_id": qid, "to": to_id, "to_kind": to_kind, "work_id": work_id, "asked_at": asked_at})
    open_cutoff = format_ts(now - timedelta(hours=OPEN_RUN_HOURS))
    works = _works(conn)
    session_end = _last_session_end(conn)
    sessions = _sessions(conn)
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
        mine_q = open_qs.get(eid, [])
        if blocker is not None:
            b = blockers[0]
            on = {q["to_kind"] for q in _asked_for(mine_q, b)}
            blocker["on"] = "human" if "human" in on else ("agent" if "employee" in on else "unclassified")
        # JSON only since plain3 (the page uses `work` and `todos`): `blocked` is only about the card's own Assignment (the works in `current`), and only
        # when that work waits on something: a question, or a reason with no date. A dated wait is not a block.
        # oldest_blocker above keeps its JSON meaning.
        blocked = None
        by_id = {w["work_id"]: w for w in mine}
        for cw in current:
            w = by_id.get(cw["work_id"])
            if w is None or w["status"] != "waiting" or w["kind"] != "assignment":
                continue
            qs = _asked_for(mine_q, w)
            if w["wake_at"] is not None and not qs:
                continue
            kinds = {q["to_kind"] for q in qs}
            blocked = {"work_id": w["work_id"], "title": w["title"], "waiting_for": w["waiting_for"],
                       "since": w["status_since"], "wake_at": w["wake_at"],
                       "overdue": w["wake_at"] is not None and w["wake_at"] < now_s,
                       "on": "human" if "human" in kinds else ("agent" if "employee" in kinds else "unclassified"),
                       "to": sorted({q["to"] for q in qs if q["to_kind"] == "human"})}
            break
        for q in owner_q:
            q["work_title"] = titles.get(q["work_id"])
        # plain3: the card's Work line, and one to-do per open question to a person
        work = work_line(mine, set(live[0][2]) if live else None, mine_q, session_end, now, sessions.get(eid, []))
        held = set()
        if work["work_id"] is not None and by_id[work["work_id"]]["status"] == "waiting":
            held = {q["question_id"] for q in _asked_for(mine_q, by_id[work["work_id"]])}
        todos = [{"question_id": q["question_id"], "to": q["to"], "work_id": q["work_id"],
                  "work_title": q["work_title"], "asked_at": q["asked_at"], "age_s": q["age_s"],
                  "holds_up": q["question_id"] in held} for q in owner_q]
        # The session the health verdict sees: an open run that started after the last ended one (an older open
        # start whose end never arrived is not the current session).
        ended = ended_runs.get(eid, [])
        current_runs = [r for r in runs if not ended or r[1] > ended[0][0]]
        a2a = [dict(q, age_s=_age(now, q["asked_at"])) for q in mine_q
               if q["to_kind"] == "employee" and q["asked_at"] < a2a_cutoff]
        for q in a2a:
            del q["to_kind"]
        health = classify_health(health_rows.get(eid, []), ended,
                                 current_runs[0][1] if current_runs else None, now, limits)
        # The badge stays the agent's own health; the row turns amber once an agent wait passes a2a_after_min.
        row_level = health["level"]
        if a2a and row_level not in ("red", "yellow"):
            row_level = "yellow"
        cards.append({
            "employee": eid, "name": emp["name"], "state": state, "since": since, "waiting_on": waiting_on,
            "current": current, "oldest_blocker": blocker, "blocked": blocked, "owner_questions": owner_q,
            "needs_human": needs_human, "last_received_at": emp["last_received_at"],
            "health": health, "row_level": row_level, "agent_waits": a2a, "work": work, "todos": todos})

    rank = {"waiting": 3, "ready": 4, "working": 5, "idle": 6, "unknown": 2}

    def v1_key(card):
        if card["owner_questions"]:
            return (1, card["owner_questions"][0]["asked_at"], card["employee"])
        if card["needs_human"]:
            return (2, card["since"] or "", card["employee"])
        return (rank[card["state"]], card["since"] or "", card["employee"])

    def sort_key(card):
        # Now v2: human questions first, then red, then yellow health; within a tier the v1 order. Among the rest,
        # rows that need a human come first, then rows turned amber by an agent wait, then healthy rows. A v1-only
        # employee (grey) with no agent wait keeps exactly its v1 place.
        tier = 0 if card["owner_questions"] else LEVEL_TIER.get(card["health"]["level"], 3)
        sub = 0 if tier < 3 or card["needs_human"] else (1 if card["row_level"] == "yellow" else 2)
        return (tier, sub, v1_key(card))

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
                                                "unknown": 0, "recent": 0.0, "window": 0.0})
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
            if run["ended_at"] >= window_from:
                acc["window"] += part
    empty = {"cost": 0.0, "recorded": 0.0, "inferred": 0.0, "sessions": 0, "unknown": 0, "recent": 0.0,
             "window": 0.0}

    rows, upkeep = [], {}
    done_at = {}
    for w in works:
        acc = per_work.get(w["work_id"], empty)
        if w["kind"] == "routine":
            up = upkeep.setdefault(w["employee"], {"employee": w["employee"], "works": 0, "cost_usd": 0.0,
                                                   "sessions": 0, "unknown_cost_sessions": 0,
                                                   "window_cost_usd": 0.0})
            up["works"] += 1
            up["cost_usd"] = _money(up["cost_usd"] + acc["cost"])
            up["sessions"] += acc["sessions"]
            up["unknown_cost_sessions"] += acc["unknown"]
            up["window_cost_usd"] = _money(up["window_cost_usd"] + acc["window"])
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
            "delivered": delivered(items), "recent_usd": _money(acc["recent"]),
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
        upkeep_usd = upkeep.get(eid, {}).get("window_cost_usd", 0.0)
        summary = {"finished": len(done_rows),
                   "open": sum(1 for r in rows if r["employee"] == eid and r["status"] in OPEN),
                   "total_usd": _money(total), "sessions": sessions, "unknown_cost_sessions": unknown,
                   "upkeep_usd": _money(upkeep_usd),
                   "upkeep_share": round(upkeep_usd / total, 2) if total > 0 else None}
        employees.append({"employee": eid, "total_usd": _money(total), "attributed_usd": _money(attributed),
                          "unattributed_usd": _money(unattributed), "unknown_cost_sessions": unknown,
                          "sessions": sessions, "done": len(done_rows), "cost_per_done_usd": cpd,
                          "summary": summary})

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
