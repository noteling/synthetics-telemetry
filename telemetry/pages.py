"""Server-rendered HTML for viewers: Now, Assignments, Diagnostics, login and password change.

One shared stylesheet (STYLESHEET, served at /static/app.css; system fonts, light and dark). No JavaScript, no
inline styles or handlers, nothing loaded from elsewhere. Every value from a tenant file or a request goes through
esc(). The pages render the same dicts as the JSON twin (views.py), so the two never disagree.
"""
from __future__ import annotations

import re
from html import escape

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


def _asked(q):
    """One question to the viewer as plain words: what it is about (its assignment's cleaned title; under 3 words
    left after cleaning reads 'a question') and how long ago it was asked. The question's own text is never here:
    the contract does not carry it (no message bodies)."""
    about = plain(q.get("work_title"))
    about = "about " + about if len(about.split()) >= 3 else "a question"
    return "%s, asked %s" % (about, _age(q["age_s"]))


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


NAV = (("/", "Status"), ("/assignments", "Assignments"))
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
        head = ['<div class="head"><span class="name">%s</span>%s' % (esc(who), _pill(h))]
        if c["needs_human"]:
            head.append('<span class="tag">needs a person</span>')
        head.append("</div>")
        lines = []
        if h["level"] in ("red", "yellow"):  # green: the pill says it all
            what, todo = plain_health(h, as_of)
            lines.append('<div class="reason">%s <span class="muted">%s</span></div><p class="todo">%s</p>' % (
                esc(what), esc(_for(as_of, h["since"])), esc(todo)))
        elif h["state"] == "unknown":  # grey: not a warning, but David should know what the pill means
            lines.append('<div class="reason">%s</div><p class="todo">%s</p>' % (esc(UNKNOWN), esc(NOTHING)))
        facts = []
        b = c.get("blocked")
        # one waiting statement per card, the most specific one: Blocked (the card's own assignment, what, on whom)
        # wins over Doing's "Waiting for ..." and over an agent wait on the same assignment
        waits = c.get("agent_waits", [])
        folded = [q for q in waits if b and q.get("work_id") == b.get("work_id")]
        mine = [q for q in c["owner_questions"] if login is not None and q["to"] == login]
        if c["state"] == "waiting":
            state = "Waiting"
            if c["waiting_on"] and not b:
                state += " for %s" % esc(_name(c["waiting_on"], names) if c["waiting_on"] in names else
                                         plain(c["waiting_on"]))
        else:
            state = esc(STATE.get(c["state"], "Unclear"))
        if c["since"]:
            state += ' <span class="muted">since %s</span>' % _rel(c["since"], as_of)
        facts.append(("Doing", state))
        if c["current"]:
            facts.append(("Assignment", "; ".join(esc(plain(w["title"]) or "an untitled assignment")
                                                  for w in c["current"])))
        if b:
            on = ON.get(b.get("on"))
            text = "%s, waiting for %s" % (esc(plain(b["title"]) or "An untitled assignment"),
                                           esc(plain(b["waiting_for"]) or "something it did not say"))
            if on:
                text = '<span class="chip %s">on %s</span> %s' % (esc(b["on"]), on, text)
            text += ' <span class="muted">since %s</span>' % _rel(b["since"], as_of)
            if b["overdue"]:
                text += ' <span class="tag">past its expected time</span>'
            if folded:
                text += ' <span class="tag amber">slow reply</span>'
            others = [t for t in b.get("to", []) if t != login]
            todo = None
            if b["overdue"]:
                todo = "It expected to move on by now. Ask its manager whether it is stuck."
            elif b.get("on") == "human" and others:
                todo = "It needs an answer from %s." % " and ".join(_name(t, names) for t in others)
            facts.append(("Blocked", text + ('<p class="todo">%s</p>' % esc(todo) if todo else "")))
        for q in c["owner_questions"]:
            if q in mine:
                continue
            facts.append(("Question", "asked %s a question %s" % (esc(_name(q["to"], names)), esc(_age(q["age_s"])))))
        for q in waits:
            if q in folded:
                continue
            facts.append(("Agent wait", 'waiting %s for a reply from %s <span class="tag amber">slow reply</span>' % (
                esc(_dur(q["age_s"])), esc(_name(q["to"], names)))))
        # One line works out whether the viewer is needed: an open question to them, else "Nothing needed from you."
        # A health warning or a past-due wait already says what to do, so it stands in for the "nothing" line.
        if len(mine) == 1:
            facts.append(("For you", '<p class="todo">Needs your answer (%s): %s.</p>' % (ANSWER_IN, esc(_asked(mine[0])))))
        elif mine:
            facts.append(("For you", '<p class="todo">%d questions need your answer (%s):</p><ul class="plain">%s</ul>' % (
                len(mine), ANSWER_IN, "".join("<li>%s</li>" % esc(_asked(q)) for q in mine))))
        if not mine and not lines and not (b and b["overdue"]):
            facts.append(("For you", '<p class="todo">%s</p>' % NOTHING))
        body = "".join("<dt>%s</dt><dd>%s</dd>" % (k, v) for k, v in facts)
        foot = '<div class="foot muted">Last heard from %s</div>' % _rel(c["last_received_at"], as_of)
        cards.append('<article class="card %s">%s%s<dl class="facts">%s</dl>%s</article>' % (
            esc(c.get("row_level", h["level"])), "".join(head), "".join(lines), body, foot))
    body = ('<p class="muted sub">Updates every minute.</p>'
            + ('<div class="cards">%s</div>' % "".join(cards) if cards else
               '<p class="empty muted">No employees yet.</p>'))
    return page("Status", body, login, csrf, refresh=60, active="/")


STATUS = {"ready": "To do", "waiting": "Waiting", "done": "Done", "cancelled": "Cancelled"}
LEVEL = {"verified": "confirmed by someone else", "observed": "checked", "attempted": "tried, not confirmed",
         "override": "accepted without proof"}


def _link_text(ref):
    m = re.match(r"https://github\.com/[^/]+/[^/]+/(pull|issues|commit)/(\w+)", ref)
    if m:
        return {"pull": "Pull request %s", "issues": "Issue %s"}.get(m.group(1), "Commit") % m.group(2) \
            if m.group(1) != "commit" else "Commit"
    m = re.match(r"https://([^/]+)", ref)
    return "Link on %s" % m.group(1) if m else "Link"


def assignments_page(view, login, csrf, names=None):
    names = names or {}
    as_of = view["as_of"]
    s = view["settings"]
    rows, finished = [], []
    for r in view["assignments"]:
        notes = []
        if r["flags"]["open_and_burning"]:
            notes.append('<span class="tag">still spending</span><p class="todo">Open for over %s h and still '
                         'spending (at least %s in that time). Worth asking whether it is stuck.</p>'
                         % (esc(s.get("burn_hours")), esc(_usd(float(s.get("burn_usd") or 0)))))
        dwe = r["flags"]["done_without_evidence"]
        if dwe == "missing":
            notes.append('<span class="tag">no proof</span><p class="todo">Marked done with no proof attached. '
                         'Check it before relying on it.</p>')
        elif dwe == "override":
            notes.append('<span class="tag amber">accepted without proof</span><p class="todo">Marked done by an '
                         'explicit exception. %s</p>' % NOTHING)
        outcome, hidden = [], 0
        for item in r["evidence"]:
            if item["link"]:
                outcome.append('<a href="%s" rel="noreferrer">%s</a> <span class="muted">%s</span>' % (
                    esc(item["ref"]), esc(_link_text(item["ref"])), esc(LEVEL.get(item["level"], ""))))
            else:
                hidden += 1
        if hidden:
            outcome.append('<span class="muted">Proof recorded%s</span>' % (" (%d items)" % hidden if hidden > 1 else ""))
        cost = _usd(r["cost_usd"])
        if r["unknown_cost_sessions"]:
            n = r["unknown_cost_sessions"]
            cost += ' <span class="muted">plus %d session%s of unknown cost</span>' % (n, "" if n == 1 else "s")
        rows.append('<tr><td>%s</td><td>%s%s</td><td><span class="chip">%s</span><br><span class="muted">since %s'
                    '</span></td><td class="wide num">%s</td><td class="num">%s</td><td class="wide">%s</td></tr>' % (
                        esc(_name(r["employee"], names)), esc(plain(r["title"]) or "An untitled assignment"),
                        "".join(notes), esc(STATUS.get(r["status"], "Unclear")), _rel(r["status_since"], as_of),
                        esc(_age(r["age_s"])), cost, "; ".join(outcome)))
        if r["status"] in ("done", "cancelled"):
            row = rows.pop()
            age = _secs(as_of, r["status_since"])
            if age is not None and age <= view["window_days"] * 86400:
                finished.append((r["status_since"], row))
    head = ('<div class="table"><table><thead><tr><th>Employee</th><th>Assignment</th><th>Status</th>'
            '<th class="wide num">Started</th><th class="num">Cost so far</th><th class="wide">Result</th></tr>'
            '</thead><tbody>%s</tbody></table></div>')
    # open work first; finished work of the window collapsed below it, newest first; older finished work is left out
    table = head % "".join(rows) if rows else '<p class="empty muted">Nothing open.</p>'
    if finished:
        finished.sort(key=lambda f: f[0], reverse=True)
        table += ('<details class="finished"><summary>Finished (last %d days)</summary>%s</details>'
                  % (view["window_days"], head % "".join(row for _, row in finished)))
    emps = "".join('<tr><td>%s</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td>'
                   '<td class="num">%d</td><td class="num">%s</td></tr>' % (
                       esc(_name(e["employee"], names)), esc(_usd(e["total_usd"])), esc(_usd(e["unattributed_usd"])),
                       e["unknown_cost_sessions"] or "", e["done"], esc(_usd(e["cost_per_done_usd"])))
                   for e in view["employees"])
    per_emp = ('<h2>Last %d days</h2><div class="table"><table><thead><tr><th>Employee</th><th class="num">Spent</th>'
               '<th class="num">Not tied to an assignment</th><th class="num">Unknown-cost sessions</th>'
               '<th class="num">Finished</th><th class="num">Average per finished assignment</th></tr></thead>'
               '<tbody>%s</tbody></table></div>' % (view["window_days"], emps))
    upkeep = "".join("<li>%s: %s on %d regular check-in%s</li>" % (
        esc(_name(u["employee"], names)), esc(_usd(u["cost_usd"])), u["works"], "" if u["works"] == 1 else "s")
        for u in view["upkeep"])
    body = ('<p class="muted sub">Costs are in %s.</p>' % esc(s["cost_label"])
            + table + per_emp + ('<h2>Regular check-ins</h2><ul class="plain">%s</ul>' % upkeep if upkeep else ""))
    return page("Assignments", body, login, csrf, active="/assignments")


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
