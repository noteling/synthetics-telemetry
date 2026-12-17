"""Server-rendered HTML for viewers: Now, Assignments, Diagnostics, login and password change.

One shared stylesheet (STYLESHEET, served at /static/app.css; system fonts, light and dark). No JavaScript, no
inline styles or handlers, nothing loaded from elsewhere. Every value from a tenant file or a request goes through
esc(). The pages render the same dicts as the JSON twin (views.py), so the two never disagree.
"""
from __future__ import annotations

import re
from html import escape

from . import views
from .contract import parse_ts

STYLESHEET = """\
:root{color-scheme:light dark;--bg:#f6f7f9;--card:#fff;--fg:#1c2330;--muted:#667085;--line:#e4e7ec;
--accent:#3b5bdb;--red:#d92d20;--red-bg:#fef3f2;--amber:#b54708;--amber-bg:#fffaeb;--green:#067647;
--green-bg:#ecfdf3;--grey:#475467;--grey-bg:#f2f4f7;--blue-bg:#eef2ff;--on-accent:#fff;
--shadow:0 1px 2px rgba(16,24,40,.06)}
@media (prefers-color-scheme:dark){:root{--bg:#0f1218;--card:#171b24;--fg:#e6e9ef;--muted:#98a2b3;
--line:#2a303c;--accent:#8ea2ff;--red:#f97066;--red-bg:#3a1714;--amber:#fdb022;--amber-bg:#35260b;
--green:#47cd89;--green-bg:#0f2e1f;--grey:#cfd4dc;--grey-bg:#262b36;--blue-bg:#1e2547;--on-accent:#0f1218;
--shadow:none}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",
Roboto,"Helvetica Neue",Arial,sans-serif,"Apple Color Emoji","Segoe UI Emoji"}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
.top{background:var(--card);border-bottom:1px solid var(--line)}
.top-in{max-width:1080px;margin:0 auto;padding:10px 20px;display:flex;align-items:center;gap:20px;flex-wrap:wrap}
.brand{font-weight:650;letter-spacing:-.01em}
.brand span{color:var(--muted);font-weight:500}
.top nav{display:flex;gap:4px;flex:1}
.top nav a{color:var(--muted);padding:6px 10px;border-radius:8px;font-weight:500}
.top nav a:hover{background:var(--grey-bg);text-decoration:none;color:var(--fg)}
.top nav a.on{background:var(--blue-bg);color:var(--accent)}
.who{display:flex;align-items:center;gap:10px;color:var(--muted);font-size:.9em}
main{max-width:1080px;margin:0 auto;padding:20px}
h1{font-size:1.5em;margin:4px 0 2px;letter-spacing:-.02em}
h2{font-size:1.1em;margin:28px 0 10px}
.muted{color:var(--muted);font-size:.9em}
.sub{margin:0 0 16px}
button{font:inherit;font-size:.9em;padding:6px 14px;border-radius:8px;border:1px solid var(--line);
background:var(--card);color:var(--fg);cursor:pointer}
button:hover{border-color:var(--muted)}
button.primary{background:var(--accent);border-color:var(--accent);color:var(--on-accent);width:100%;padding:9px}
form.inline{display:inline}
.cards{display:grid;gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--line);border-radius:12px;
padding:14px 16px;box-shadow:var(--shadow)}
.card.red{border-left-color:var(--red)}.card.yellow{border-left-color:var(--amber)}
.card.green{border-left-color:var(--green)}.card.grey{border-left-color:var(--grey)}
.head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.name{font-weight:650;font-size:1.05em;margin-right:4px}
.reason{margin:6px 0 2px}
.system{display:flex;align-items:center;gap:8px;margin:8px 0 0}
.system .label{color:var(--muted);font-size:.9em}
.todo{margin:2px 0 4px;color:var(--muted);font-size:.9em}
.foot-links{margin:28px 0 8px;font-size:.85em}
.foot-links a{color:var(--muted)}
.pill,.tag,.chip{display:inline-flex;align-items:center;gap:4px;border-radius:999px;padding:1px 10px;
font-size:.8em;font-weight:600;white-space:nowrap}
.pill.red,.tag{background:var(--red-bg);color:var(--red)}
.pill.yellow,.tag.amber{background:var(--amber-bg);color:var(--amber)}
.pill.green{background:var(--green-bg);color:var(--green)}
.pill.grey,.chip{background:var(--grey-bg);color:var(--grey)}
.chip.human{background:var(--red-bg);color:var(--red)}.chip.agent{background:var(--blue-bg);color:var(--accent)}
.facts{display:grid;grid-template-columns:max-content 1fr;gap:4px 14px;margin:10px 0 0}
.facts dt{color:var(--muted);font-size:.9em}.facts dd{margin:0}
.foot{margin-top:10px}
.empty{background:var(--card);border:1px dashed var(--line);border-radius:12px;padding:24px;text-align:center}
.table{background:var(--card);border:1px solid var(--line);border-radius:12px;overflow-x:auto;
box-shadow:var(--shadow)}
table{border-collapse:collapse;width:100%}
th{font-size:.78em;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);font-weight:600;
background:var(--grey-bg)}
td,th{padding:9px 12px;text-align:left;vertical-align:top;border-bottom:1px solid var(--line)}
tr:last-child td{border-bottom:0}
tbody tr:hover td{background:var(--grey-bg)}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
ul.plain{margin:0;padding-left:18px}
.login{max-width:380px;margin:9vh auto 0;background:var(--card);border:1px solid var(--line);
border-radius:14px;padding:26px 28px;box-shadow:var(--shadow)}
.login h1{margin-bottom:14px}
label{display:block;font-size:.9em;color:var(--muted);margin:12px 0 4px}
input{font:inherit;width:100%;padding:8px 10px;border-radius:8px;border:1px solid var(--line);
background:var(--bg);color:var(--fg)}
input:focus,button:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
details.finished{margin-top:18px}details.finished>summary{cursor:pointer;font-weight:600;margin-bottom:8px}
.error{background:var(--red-bg);color:var(--red);border-radius:8px;padding:8px 12px}
@media (max-width:640px){.wide{display:none}.top-in{gap:8px}main{padding:14px}}
"""

PILL = {"down": "Down", "ai_failing": "AI failing", "stuck": "Stuck", "working": "Working", "idle": "Idle",
        "unknown": "Health unknown"}
DOT = {"red": "\U0001f534", "yellow": "\U0001f7e1", "green": "\U0001f7e2", "grey": "⚪"}
NOTHING = "Nothing needed from you."
ANSWER_IN = "in Telegram"  # where David answers an agent's question (Codex, 12-04)
UNKNOWN = "This one runs an older version that doesn't report its health."


def esc(value):
    return escape("" if value is None else str(value), quote=True)


# ---- plain language (David, 12-04): no IDs, hashes, seqs, raw enums or raw timestamps in visible text ----------
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_ISO = re.compile(r"\b(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)(?::\d\d(?:\.\d+)?)?Z?")
_SCRUB = (
    re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"),  # UUID
    re.compile(r"\b[a-z]+-[0-9a-f]{8,}\b"),                                         # work-/run-/question-/... IDs
    re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,64}\b"),               # commit and file hashes
    re.compile(r"\bseqs? \d+(?:\s*-\s*\d+)?", re.I),                                 # audit sequence numbers
)


def _human_ts(m):
    return "%d %s %s:%s UTC" % (int(m.group(3)), _MONTHS[int(m.group(2)) - 1], m.group(4), m.group(5))


def plain(text):
    """Free text written by agents (titles, waiting-for) with IDs, hashes and seqs removed, timestamps readable."""
    if not text:
        return ""
    text = _ISO.sub(_human_ts, str(text))
    before = text
    for pattern in _SCRUB:
        text = pattern.sub("", text)
    if text != before:  # "run the kit on <hash>" -> "run the kit", not "run the kit on"
        text = re.sub(r"\s(?:on|at|in|for|of|to|from)\s*(?=[,;)]|$)", "", text)
    for _ in range(3):  # what removal leaves behind: "( , )", "(,", doubled separators
        text = re.sub(r"\(\s*[,;/]*\s*\)", "", text)
        text = re.sub(r"\(\s*[,;]\s*", "(", text)
        text = re.sub(r"\s*[,;]\s*\)", ")", text)
        text = re.sub(r"\s*,\s*,", ",", text)
    text = " ".join(text.split())
    text = re.sub(r"\s+([,;:)]|\.(?=\s|$))", r"\1", text)
    text = re.sub(r"\(\s+", "(", text)
    if text.startswith("(") and text.endswith(")") and text.count("(") == 1:
        text = text[1:-1]
    return text.strip(" ,;:-·")


def _name(who, names):
    """A person or agent as people know them; an unnamed ID becomes 'someone', a plain login stays as written."""
    if not who:
        return "someone"
    if who in names:
        return names[who]
    return plain(who) or "someone"


def _dur(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "under a minute"
    if seconds < 3600:
        return "%d min" % (seconds // 60)
    if seconds < 172800:
        return "%d h" % (seconds // 3600)
    return "%d days" % (seconds // 86400)


def _age(seconds):
    if seconds is None:
        return ""
    return "just now" if int(seconds) < 60 else "%s ago" % _dur(seconds)


def _usd(x):
    return "" if x is None else "$%.2f" % x


def _secs(as_of, ts):
    try:
        return (parse_ts(as_of) - parse_ts(ts)).total_seconds()
    except (TypeError, ValueError):
        return None


def _rel(ts, as_of):
    """'2 h ago' / 'in 20 min' as text; the exact time stays only in the hover title."""
    if not ts or not as_of:
        return ""
    s = _secs(as_of, ts)
    if s is None:
        return ""
    text = ("in %s" % _dur(-s)) if s < -59 else _age(s)
    return '<time datetime="%s" title="%s">%s</time>' % (esc(ts), esc(ts), esc(text))


def _when(ts):
    """Diagnostics only (operators): 2026-12-03T11:57:00.000000Z -> 2026-12-03 11:57Z."""
    if not ts:
        return ""
    return '<time datetime="%s" title="%s">%s %sZ</time>' % (esc(ts), esc(ts), esc(ts[:10]), esc(ts[11:16]))


def _for(as_of, since):
    """'for 3 min' from the view's as_of; '' when either is missing."""
    s = _secs(as_of, since) if since and as_of else None
    return "" if s is None else "for %s" % _dur(s)


NAV = (("/", "Status"), ("/assignments", "Results"))
FOOTER = '<footer class="foot-links"><a href="/diagnostics">Operator diagnostics</a></footer>'


def page(title, body, login=None, csrf=None, refresh=None, active=None):
    head = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<meta name="color-scheme" content="light dark">',
            '<title>%s · Telemetry</title><link rel="stylesheet" href="/static/app.css">' % esc(title)]
    if refresh:
        head.append('<meta http-equiv="refresh" content="%d">' % int(refresh))
    head.append("</head><body>")
    top = foot = ""
    if login is not None:
        links = "".join('<a href="%s"%s>%s</a>' % (href, ' class="on" aria-current="page"' if href == active else "",
                                                   name) for href, name in NAV)
        top = ('<header class="top"><div class="top-in"><div class="brand">Synthetics <span>Telemetry</span></div>'
               '<nav>%s</nav><div class="who"><span>%s</span><form class="inline" method="post" action="/logout">'
               '<input type="hidden" name="csrf" value="%s"><button>Log out</button></form></div></div></header>'
               % (links, esc(login), esc(csrf)))
        foot = FOOTER
    return "".join(head) + top + "<main><h1>%s</h1>" % esc(title) + body + foot + "</main></body></html>"


def _pill(health):
    return '<span class="pill %s">%s %s</span>' % (
        esc(health["level"]), DOT.get(health["level"], ""), esc(PILL.get(health["state"], "Health unknown")))


# what a failed session's cause means, and what (if anything) to do about it
FAILURE = {
    "provider_quota": ("the AI service's usage limit was reached", "It resumes when the limit resets. " + NOTHING),
    "provider_outage": ("the AI service had an outage", "It keeps retrying. " + NOTHING),
    "provider_auth": ("the AI service refused its sign-in", "Someone needs to sign it in to the AI service again."),
    "timeout": ("the sessions ran out of time", NOTHING + " Tell its manager if this keeps happening."),
}
PAUSE_KIND = {"quota": "its usage limit was reached", "outage": "the AI service is down",
              "auth": "its sign-in to the AI service failed", "slept": "its computer was asleep"}


def plain_health(health, as_of):
    """(what it means, what to do) for a red or yellow verdict; the JSON keeps the exact reason."""
    state, reason = health["state"], health.get("reason") or ""
    paused = (health.get("detail") or {}).get("paused") or {}
    until = paused.get("until")
    later = ""
    if until and as_of and (_secs(as_of, until) or 0) < 0:
        later = " in %s" % _dur(-_secs(as_of, until))
    if state == "down" and "not running" in reason:
        return "Not running, so it cannot pick up any work.", "Restart it on its computer, or ask its manager to."
    if state == "down":
        return ("It has stopped reporting. Its computer may be asleep, offline or switched off.",
                "If it should be working, check that its computer is on and online.")
    if state == "ai_failing":
        m = re.search(r"last (\d+) sessions failed \((\w+)\)", reason)
        if m:
            what, todo = FAILURE.get(m.group(2), ("the AI service failed", NOTHING))
            return "Its last %s sessions failed: %s." % (m.group(1), what), todo
        if "repeated failures" in reason:
            return "It stopped itself after repeated failures.", "It needs someone to look at it and restart it."
        if paused.get("kind") == "auth":
            return ("Paused: its sign-in to the AI service failed.",
                    "Someone needs to sign it in to the AI service again.")
        why = PAUSE_KIND.get(paused.get("kind") or "", "the AI service is unavailable")
        return "Paused because %s; it will retry%s." % (why, later), NOTHING
    if state == "stuck" and "session" in reason:
        return ("One session has been running much longer than usual.",
                "Nothing needed yet. If it lasts, ask its manager to check on it.")
    if state == "stuck":
        n = (health.get("detail") or {}).get("inbox_pending") or 0
        return ("%s waiting and not picked up." % ("1 message is" if n == 1 else "%d messages are" % n),
                "Check that it is still running on its computer.")
    if state == "idle" and (paused.get("reason") == "daily_limit" or "daily limit" in reason):
        return "Paused: it reached its daily usage limit. It resumes%s." % (later or " tomorrow"), NOTHING
    if state == "idle":
        return "Paused%s." % ((", resumes" + later) if later else ""), NOTHING
    return "Something needs a look.", "Ask its manager what is going on."


SYSTEM = {"working": "Running", "idle": "Running", "down": "Down", "ai_failing": "AI failing", "stuck": "Stuck",
          "unknown": "Health unknown"}


def system_word(health):
    """plain3 S1: one plain word for the System line; a yellow idle verdict is a pause (daily limit, paused)."""
    if health["state"] == "idle" and health["level"] == "yellow":
        return "Paused"
    return SYSTEM.get(health["state"], "Health unknown")


def _who(people, login, names):
    return " and ".join("you" if p == login else _name(p, names) for p in people)


def work_text(work, login, names, as_of):
    """plain3 S2: 'Working on <assignment> — <state>' or 'Idle — ...' (views.work_line picks the assignment)."""
    state = work["state"]
    if work["work_id"] is None:
        return "Working now" if state == "working" else "Idle — no open assignment"
    if state == "idle":
        return "Idle — no open assignment has moved for %s" % esc(_dur(_secs(as_of, work["since"]) or 0))
    title = esc(plain(work["title"]) or "an untitled assignment")
    if state == "working":
        tail = "working now"
    elif state == "ready":
        tail = "to do"
    elif state == "waiting_on":
        tail = "waiting on %s" % esc(_who(work["on"], login, names))
    elif state == "scheduled" and work["overdue"]:
        tail = "next step was due %s" % _rel(work["wake_at"], as_of)
    elif state == "scheduled":
        tail = "next step %s" % _rel(work["wake_at"], as_of)
    else:
        reason = plain(work["waiting_for"])
        tail = "waiting: %s" % esc(reason) if reason else "waiting"
    return "Working on %s — %s" % (title, tail)


def todo_text(todo, asker):
    """plain3 S3: what to do, what it unlocks, and whether it holds up the work shown above. No question body."""
    about = plain(todo.get("work_title"))
    about = about if len(about.split()) >= 3 else "an assignment it did not name"
    return "Answer %s's question %s — unlocks: %s — %s" % (  # Codex's wording, 12-04 13:56Z: no age, one line
        asker, ANSWER_IN, about,
        "holds up the work above" if todo["holds_up"] else "not holding up current work")


STATE = {"working": "Working on it now", "ready": "Has work to do", "idle": "Nothing assigned",
         "unknown": "Unclear: a session started over 2 h ago and never reported back"}
ON = {"human": "a person", "agent": "another agent"}


def now_page(view, login, csrf, names=None):
    names = names or {}
    as_of = view["as_of"]
    cards = []
    for c in view["employees"]:
        h = c["health"]
        who = _name(c["employee"], {c["employee"]: c["name"]} if c["name"] else names)
        head = ['<div class="head"><span class="name">%s</span></div>' % esc(who)]
        # plain3 S1: the System line is the health badge and one plain word, nothing about work or questions
        lines = ['<div class="system"><span class="label">System</span> <span class="pill %s">%s %s</span></div>' % (
            esc(h["level"]), DOT.get(h["level"], ""), esc(system_word(h)))]
        if h["level"] in ("red", "yellow"):
            what, todo = plain_health(h, as_of)
            lines.append('<p class="reason">%s <span class="muted">%s</span></p><p class="todo">%s</p>' % (
                esc(what), esc(_for(as_of, h["since"])), esc(todo)))
        elif h["state"] == "unknown":
            lines.append('<p class="reason">%s</p>' % esc(UNKNOWN))
        work = c["work"]
        slow = [q for q in c.get("agent_waits", []) if work["work_id"] and q.get("work_id") == work["work_id"]]
        late = work["overdue"] and work["state"] in ("waiting_on", "waiting")
        facts = [("Work", work_text(work, login, names, as_of) + (
            ' <span class="tag amber">slow reply</span>' if slow else "") + (
            ' <span class="tag">past its expected time</span>' if late else ""))]
        # plain3 S3: one to-do per open question to the viewer; it holds up the work above only when that work
        # waits on it. A health warning's own action line stands in for "nothing needed".
        mine = [t for t in c["todos"] if login is not None and t["to"] == login]
        if mine:
            facts.append(("Your to-dos", '<ul class="plain">%s</ul>' % "".join(
                "<li>%s</li>" % esc(todo_text(t, who)) for t in mine)))
        elif h["level"] not in ("red", "yellow"):
            facts.append(("Your to-dos", '<p class="todo">%s</p>' % NOTHING))
        body = "".join("<dt>%s</dt><dd>%s</dd>" % (k, v) for k, v in facts)
        foot = '<div class="foot muted">Last heard from %s</div>' % _rel(c["last_received_at"], as_of)
        cards.append('<article class="card %s">%s%s<dl class="facts">%s</dl>%s</article>' % (
            esc("yellow" if slow and h["level"] in ("green", "grey") else h["level"]), "".join(head), "".join(lines), body, foot))
    body = ('<p class="muted sub">Updates every minute.</p>'
            + ('<div class="cards">%s</div>' % "".join(cards) if cards else
               '<p class="empty muted">No employees yet.</p>'))
    if view.get("show_access"):
        body = '<p><a href="/access">Employee access</a></p>' + body
    return page("Status", body, login, csrf, refresh=60, active="/")


STATUS = {"ready": "To do", "waiting": "Waiting", "done": "Done", "cancelled": "Cancelled"}
LEVEL = {"verified": "confirmed by someone else", "observed": "checked", "attempted": "tried, not confirmed",
         "override": "accepted without proof"}


def _link_text(ref):
    return views.link_text(ref)


def about_usd(x):
    """ROI S1 (Codex Q2): money a human reads, whole dollars after "about"; the JSON keeps the exact value."""
    if x is None:
        return "an unknown amount"
    if x <= 0:
        return "nothing"
    if x < 1:
        return "under $1"
    return "about $%d" % int(x + 0.5)


def _n(count, word):
    return "%d %s%s" % (count, word, "" if count == 1 else "s")


DELIVERED_MAX = 5  # R12: a long list shows the first ones and "and N more"


def _delivered(items):
    parts = []
    for d in items[:DELIVERED_MAX]:
        if d["href"]:
            parts.append('<a href="%s" rel="noreferrer">%s</a>' % (esc(d["href"]), esc(d["text"])))
        else:
            parts.append(esc(d["text"]))
    if len(items) > DELIVERED_MAX:
        parts.append("and %d more" % (len(items) - DELIVERED_MAX))
    return ", ".join(parts)


def _proof_notes(r):
    dwe = r["flags"]["done_without_evidence"]
    if dwe == "missing":
        return '<p class="todo">Marked done with no proof attached. Check it before relying on it.</p>'
    if dwe == "override":
        return '<p class="todo">Marked done by an explicit exception. %s</p>' % NOTHING
    return ""


def assignments_page(view, login, csrf, names=None):
    """ROI S1 "Results" (Codex GO 12-05, rulings Q1-Q6, F1-F2): what each employee finished and what it cost, what
    is still spending without a result, and upkeep. Plain words, whole dollars, no IDs, no raw evidence notes."""
    names = names or {}
    as_of = view["as_of"]
    s = view["settings"]
    days = view["window_days"]
    open_rows, finished = [], []
    unspent = 0
    for r in view["assignments"]:
        who = esc(_name(r["employee"], names))
        title = esc(plain(r["title"]) or "An untitled assignment")
        if r["status"] in ("done", "cancelled"):
            age = _secs(as_of, r["status_since"])
            if age is None or age > days * 86400:
                continue
            if r["status"] == "done":
                line = "Done %s" % _rel(r["status_since"], as_of)
                if r["sessions"]:
                    line += ", took %s, %s" % (_n(r["sessions"], "session"), about_usd(r["cost_usd"]))
                line += "."
                got = r.get("delivered") or []
                if got:
                    line += " Delivered: %s." % _delivered(got)
            else:
                line = ("Dropped after %s." % about_usd(r["cost_usd"])) if r["cost_usd"] > 0 else "Dropped."
            finished.append((r["status_since"], '<li><strong>%s</strong> <span class="muted">%s</span><br>%s%s</li>'
                             % (title, who, line, _proof_notes(r))))
            continue
        if not r["cost_usd"] and not r["unknown_cost_sessions"]:
            unspent += 1  # R13: nothing used is not "spent"; counted in one line
            continue
        if r["cost_usd"]:
            line = "Open %s, %s so far" % (_dur(r["age_s"] or 0), about_usd(r["cost_usd"]))
            if r["unknown_cost_sessions"]:
                line += ", plus %s of unknown cost" % _n(r["unknown_cost_sessions"], "session")
        else:
            line = "Open %s, %s of unknown cost so far" % (_dur(r["age_s"] or 0),
                                                         _n(r["unknown_cost_sessions"], "session"))
        line += "."
        if r["flags"]["open_and_burning"]:
            # F1: a plain fact, no question to the reader
            line += " %s of it in the last %s h." % (about_usd(r.get("recent_usd")).capitalize(),
                                                      esc(s.get("burn_hours")))
        open_rows.append((-(r["cost_usd"] or 0), r["work_id"],
                          '<li><strong>%s</strong> <span class="muted">%s · %s</span><br>%s</li>'
                          % (title, who, esc(STATUS.get(r["status"], "Unclear")), line)))
    tops = []
    for e in view["employees"]:
        m = e.get("summary")
        if not m or (not m["sessions"] and not m["finished"] and not m["open"]):
            continue
        line = "%s: Finished %s, %d still open." % (esc(_name(e["employee"], names)), _n(m["finished"], "thing"),
                                                     m["open"])
        if m["sessions"]:
            line += " Used %s of plan usage (not billed) in %s" % (about_usd(m["total_usd"]),
                                                                  _n(m["sessions"], "session"))
            if m["unknown_cost_sessions"]:
                line += ", %d of them of unknown cost" % m["unknown_cost_sessions"]
            line += "."
        if m["upkeep_usd"] > 0 and m["upkeep_share"] is not None:
            line += " Of that, regular check-ins took %s (%d%%)." % (about_usd(m["upkeep_usd"]),
                                                                     int(m["upkeep_share"] * 100 + 0.5))
        tops.append("<li>%s</li>" % line)
    body = ('<p class="muted sub">Last %d days. Dollar amounts are plan usage measured as %s, not money billed.</p>'
            % (days, esc(s["cost_label"])))
    body += '<ul class="plain">%s</ul>' % "".join(tops) if tops else '<p class="empty muted">No sessions yet.</p>'
    open_rows.sort()
    body += '<h2>Spent without a result yet</h2>' + (
        '<ul class="plain">%s</ul>' % "".join(r[2] for r in open_rows) if open_rows
        else '<p class="empty muted">Nothing open.</p>' if not unspent else "")
    if unspent:
        body += '<p class="muted">%d more open assignment%s used nothing yet.</p>' % (
            unspent, " has" if unspent == 1 else "s have")
    finished.sort(key=lambda f: f[0], reverse=True)
    body += '<h2>Finished (last %d days)</h2>' % days + (
        '<ul class="plain">%s</ul>' % "".join(f[1] for f in finished) if finished
        else '<p class="empty muted">Nothing finished yet.</p>')
    return page("Results", body, login, csrf, active="/assignments")


def diagnostics_page(view, login, csrf, names=None):
    rows = "".join('<tr><td>%s</td><td class="num">%d</td><td class="num">%s</td><td>%s</td><td>%s</td>'
                   '<td class="num">%d</td><td class="num">%d</td></tr>' % (
                       esc(s["source"]), s["events"], esc(s["last_seq"]), _when(s["last_received_at"]),
                       esc(", ".join("%d-%d" % (g["from"], g["to"]) for g in s["gaps"]) or "none"), s["id_conflicts"],
                       s["clamped"]) for s in view["sources"])
    body = ('<div class="table"><table><thead><tr><th>Source</th><th class="num">Events</th><th class="num">Last seq'
            '</th><th>Last received</th><th>Gaps</th><th class="num">id conflicts</th><th class="num">Clamped</th>'
            '</tr></thead><tbody>%s</tbody></table></div>' % rows)
    return page("Diagnostics", body, login, csrf, active="/diagnostics")


def _form_page(title, inner):
    """Login and password: one centred card, no navigation."""
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta name="color-scheme" content="light dark">'
            '<title>%s · Telemetry</title><link rel="stylesheet" href="/static/app.css"></head><body>'
            '<main><div class="login"><div class="brand">Synthetics <span>Telemetry</span></div><h1>%s</h1>%s</div>'
            '</main></body></html>' % (esc(title), esc(title), inner))


def login_page(csrf, error=None):
    body = ("%s<form method=post action=/login><input type=hidden name=csrf value=\"%s\">"
            "<label for=login>Login</label><input id=login name=login autocomplete=username required autofocus>"
            "<label for=password>Password</label>"
            "<input id=password type=password name=password autocomplete=current-password required>"
            "<p><button class=primary>Log in</button></p></form>" % (
                '<p class="error">%s</p>' % esc(error) if error else "", esc(csrf)))
    return _form_page("Log in", body)


def password_page(login, csrf, must_change, error=None):
    note = '<p class="muted">Choose a new password before you continue.</p>' if must_change else ""
    body = ("%s%s<form method=post action=/password><input type=hidden name=csrf value=\"%s\">"
            "<label for=current>Current password</label>"
            "<input id=current type=password name=current autocomplete=current-password required>"
            "<label for=new>New password (at least 12 characters)</label>"
            "<input id=new type=password name=new autocomplete=new-password minlength=12 required>"
            "<p><button class=primary>Change password</button></p></form>" % (
                '<p class="error">%s</p>' % esc(error) if error else "", note, esc(csrf)))
    return _form_page("Password", body)
