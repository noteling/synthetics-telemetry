"""Server-rendered HTML for viewers: Now, Assignments, Diagnostics, login and password change.

One shared stylesheet (STYLESHEET, served at /static/app.css; system fonts, light and dark). No JavaScript, no
inline styles or handlers, nothing loaded from elsewhere. Every value from a tenant file or a request goes through
esc(). The pages render the same dicts as the JSON twin (views.py), so the two never disagree.
"""
from __future__ import annotations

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
.error{background:var(--red-bg);color:var(--red);border-radius:8px;padding:8px 12px}
@media (max-width:640px){.wide{display:none}.top-in{gap:8px}main{padding:14px}}
"""

PILL = {"down": "Down", "ai_failing": "AI failing", "stuck": "Stuck", "working": "Working", "idle": "Idle",
        "unknown": "Health unknown"}
DOT = {"red": "\U0001f534", "yellow": "\U0001f7e1", "green": "\U0001f7e2", "grey": "⚪"}


def esc(value):
    return escape("" if value is None else str(value), quote=True)


def _age(seconds):
    if seconds is None:
        return ""
    seconds = int(seconds)
    if seconds < 3600:
        return "%dm" % (seconds // 60)
    if seconds < 172800:
        return "%dh" % (seconds // 3600)
    return "%dd" % (seconds // 86400)


def _usd(x):
    return "" if x is None else "$%.2f" % x


def _when(ts):
    """2026-12-03T11:57:00.000000Z -> 2026-12-03 11:57Z (the full value stays in the title attribute)."""
    if not ts:
        return ""
    return '<time datetime="%s" title="%s">%s %sZ</time>' % (esc(ts), esc(ts), esc(ts[:10]), esc(ts[11:16]))


def _for(as_of, since):
    """'for 3m' from the view's as_of; '' when either is missing."""
    if not since or not as_of:
        return ""
    try:
        seconds = (parse_ts(as_of) - parse_ts(since)).total_seconds()
    except ValueError:
        return ""
    return "for %s" % _age(max(0, seconds))


NAV = (("/", "Now"), ("/assignments", "Assignments"), ("/diagnostics", "Diagnostics"))


def page(title, body, login=None, csrf=None, refresh=None, active=None):
    head = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<meta name="color-scheme" content="light dark">',
            '<title>%s · Telemetry</title><link rel="stylesheet" href="/static/app.css">' % esc(title)]
    if refresh:
        head.append('<meta http-equiv="refresh" content="%d">' % int(refresh))
    head.append("</head><body>")
    top = ""
    if login is not None:
        links = "".join('<a href="%s"%s>%s</a>' % (href, ' class="on" aria-current="page"' if href == active else "",
                                                   name) for href, name in NAV)
        top = ('<header class="top"><div class="top-in"><div class="brand">Synthetics <span>Telemetry</span></div>'
               '<nav>%s</nav><div class="who"><span>%s</span><form class="inline" method="post" action="/logout">'
               '<input type="hidden" name="csrf" value="%s"><button>Log out</button></form></div></div></header>'
               % (links, esc(login), esc(csrf)))
    return "".join(head) + top + "<main><h1>%s</h1>" % esc(title) + body + "</main></body></html>"


def _pill(health):
    return '<span class="pill %s">%s %s</span>' % (
        esc(health["level"]), DOT.get(health["level"], ""), esc(PILL.get(health["state"], health["state"])))


ON = {"human": "waiting on a human", "agent": "waiting on an agent"}


def now_page(view, login, csrf):
    as_of = view["as_of"]
    cards = []
    for c in view["employees"]:
        h = c["health"]
        head = ['<div class="head"><span class="name">%s</span>%s' % (esc(c["name"] or c["employee"]), _pill(h))]
        if c["needs_human"]:
            head.append('<span class="tag">needs a human</span>')
        head.append("</div>")
        lines = []
        if h["level"] in ("red", "yellow"):  # green and grey: the pill says it all
            lines.append('<div class="reason">%s <span class="muted">%s</span></div>' % (
                esc(h["reason"]), esc(_for(as_of, h["since"]))))
        facts = []
        state = esc(c["state"])
        if c["state"] == "waiting" and c["waiting_on"]:
            state += " on %s" % esc(c["waiting_on"])
        if c["since"]:
            state += ' <span class="muted">since %s · %s</span>' % (_when(c["since"]), esc(_for(as_of, c["since"])))
        facts.append(("State", state))
        if c["current"]:
            facts.append(("Work", "; ".join(esc(w["title"] or w["work_id"]) for w in c["current"])))
        b = c["oldest_blocker"]
        if b and (b.get("on") or "unclassified") not in ON:
            # a free-text waiting_for with no question behind it: plain words, no chip (JSON keeps on=unclassified)
            facts.append(("Waiting for", '%s · %s <span class="muted">since %s · %s</span>%s' % (
                esc(b["waiting_for"] or "?"), esc(b["title"]), _when(b["since"]), esc(_for(as_of, b["since"])),
                ' <span class="tag">overdue</span>' if b["overdue"] else "")))
        elif b:
            on = b["on"]
            facts.append(("Blocker", '<span class="chip %s">%s</span> %s, waiting for %s <span class="muted">since '
                          '%s · %s</span>%s' % (
                              esc(on), esc(ON.get(on, on)), esc(b["title"]), esc(b["waiting_for"] or "?"),
                              _when(b["since"]), esc(_for(as_of, b["since"])),
                              ' <span class="tag">overdue</span>' if b["overdue"] else "")))
        for q in c["owner_questions"]:
            facts.append(("Question", "to %s, open %s" % (esc(q["to"]), esc(_age(q["age_s"])))))
        for q in c.get("agent_waits", []):
            facts.append(("Agent wait", '<span class="tag amber">%s</span> on %s' % (
                esc(_age(q["age_s"])), esc(q["to"]))))
        body = "".join("<dt>%s</dt><dd>%s</dd>" % (k, v) for k, v in facts)
        foot = '<div class="foot muted">last report %s</div>' % _when(c["last_received_at"])
        cards.append('<article class="card %s">%s%s<dl class="facts">%s</dl>%s</article>' % (
            esc(c.get("row_level", h["level"])), "".join(head), "".join(lines), body, foot))
    body = ('<p class="muted sub">as of %s · refreshes every minute</p>' % _when(as_of)
            + ('<div class="cards">%s</div>' % "".join(cards) if cards else
               '<p class="empty muted">No employees yet.</p>'))
    return page("Now", body, login, csrf, refresh=60, active="/")


def assignments_page(view, login, csrf):
    rows = []
    for r in view["assignments"]:
        flags = []
        if r["flags"]["open_and_burning"]:
            flags.append('<span class="tag">open and burning</span>')
        dwe = r["flags"]["done_without_evidence"]
        if dwe == "missing":
            flags.append('<span class="tag">done without evidence</span>')
        elif dwe == "override":
            flags.append('<span class="tag amber">override</span>')
        outcome = []
        for item in r["evidence"]:
            if item["link"]:
                outcome.append('<a href="%s" rel="noreferrer">%s</a>' % (esc(item["ref"]), esc(item["level"])))
            else:
                outcome.append("%s %s" % (esc(item["level"]), esc(item["ref"])))
        cost = _usd(r["cost_usd"])
        if r["unknown_cost_sessions"]:
            cost += ' <span class="muted">+%d unknown</span>' % r["unknown_cost_sessions"]
        rows.append('<tr><td>%s</td><td>%s %s</td><td class="num">%s</td><td><span class="chip">%s</span><br>'
                    '<span class="muted">since %s</span></td><td class="wide num">%s</td><td class="num">%s</td>'
                    '<td class="num">%d</td><td class="wide">%s</td></tr>' % (
                        esc(r["employee"]), esc(r["title"]), " ".join(flags), esc(r["priority"]), esc(r["status"]),
                        _when(r["status_since"]), esc(_age(r["age_s"])), cost, r["sessions"],
                        "; ".join(outcome)))
    table = ('<div class="table"><table><thead><tr><th>Employee</th><th>Assignment</th><th class="num">Prio</th>'
             '<th>Status</th><th class="wide num">Age</th><th class="num">Cost to date</th><th class="num">Sessions</th>'
             '<th class="wide">Outcome</th></tr></thead><tbody>%s</tbody></table></div>' % "".join(rows))
    emps = "".join('<tr><td>%s</td><td class="num">%s</td><td class="num">%s</td><td class="num">%s</td>'
                   '<td class="num">%d</td><td class="num">%d</td><td class="num">%s</td></tr>' % (
                       esc(e["employee"]), esc(_usd(e["total_usd"])), esc(_usd(e["attributed_usd"])),
                       esc(_usd(e["unattributed_usd"])), e["unknown_cost_sessions"], e["done"],
                       esc(_usd(e["cost_per_done_usd"]))) for e in view["employees"])
    per_emp = ('<h2>Last %d days</h2><div class="table"><table><thead><tr><th>Employee</th><th class="num">Total</th>'
               '<th class="num">Attributed</th><th class="num">Unattributed</th><th class="num">Cost unknown</th>'
               '<th class="num">Done</th><th class="num">Cost per done</th></tr></thead><tbody>%s</tbody></table></div>'
               % (view["window_days"], emps))
    upkeep = "".join("<li>%s: %d routines, %s, %d sessions</li>" % (
        esc(u["employee"]), u["works"], esc(_usd(u["cost_usd"])), u["sessions"]) for u in view["upkeep"])
    body = ('<p class="muted sub">as of %s · costs in %s</p>' % (_when(view["as_of"]),
                                                                esc(view["settings"]["cost_label"]))
            + table + per_emp + ('<h2>Upkeep</h2><ul class="plain">%s</ul>' % upkeep if upkeep else ""))
    return page("Assignments", body, login, csrf, active="/assignments")


def diagnostics_page(view, login, csrf):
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
