"""Server-rendered HTML for viewers: Now, Assignments, Diagnostics, login and password change.

No JavaScript. Every value from a tenant file or a request goes through esc(). The pages render the same dicts as
the JSON twin (views.py), so the two never disagree.
"""
from __future__ import annotations

from html import escape

STYLE = ("body{font-family:system-ui,sans-serif;margin:0 auto;max-width:960px;padding:12px;color:#111}"
         "nav a{margin-right:12px}.card{border:1px solid #ccc;border-radius:6px;padding:8px 10px;margin:8px 0}"
         ".tag{background:#b00020;color:#fff;border-radius:4px;padding:1px 6px;font-size:.85em}"
         ".amber{background:#b26a00}.muted{color:#666;font-size:.9em}"
         "table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #ddd;padding:4px;text-align:left;"
         "vertical-align:top}form.inline{display:inline}@media(max-width:640px){.wide{display:none}}")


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


def page(title, body, login=None, csrf=None, refresh=None):
    head = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<title>%s</title><style>%s</style>' % (esc(title), STYLE)]
    if refresh:
        head.append('<meta http-equiv="refresh" content="%d">' % int(refresh))
    head.append("</head><body>")
    nav = ""
    if login is not None:
        nav = ('<nav><a href="/">Now</a><a href="/assignments">Assignments</a><a href="/diagnostics">Diagnostics</a>'
               '<span class="muted">%s</span> <form class="inline" method="post" action="/logout">'
               '<input type="hidden" name="csrf" value="%s"><button>Log out</button></form></nav>'
               % (esc(login), esc(csrf)))
    return "".join(head) + nav + "<h1>%s</h1>" % esc(title) + body + "</body></html>"


def now_page(view, login, csrf):
    cards = []
    for c in view["employees"]:
        state = esc(c["state"])
        if c["state"] == "waiting" and c["waiting_on"]:
            state += " on %s" % esc(c["waiting_on"])
        if c["since"]:
            state += ' <span class="muted">since %s</span>' % esc(c["since"])
        parts = ['<div class="card"><b>%s</b> %s<br>%s' % (
            esc(c["name"] or c["employee"]), '<span class="tag">needs a human</span>' if c["needs_human"] else "",
            state)]
        if c["current"]:
            parts.append("<br>Work: " + "; ".join(esc(w["title"] or w["work_id"]) for w in c["current"]))
        b = c["oldest_blocker"]
        if b:
            parts.append("<br>Oldest blocker: %s, waiting for %s since %s%s" % (
                esc(b["title"]), esc(b["waiting_for"] or "?"), esc(b["since"]),
                ' <span class="tag">overdue</span>' if b["overdue"] else ""))
        for q in c["owner_questions"]:
            parts.append("<br>Question to %s, open %s" % (esc(q["to"]), esc(_age(q["age_s"]))))
        parts.append('<br><span class="muted">last report %s</span></div>' % esc(c["last_received_at"]))
        cards.append("".join(parts))
    body = '<p class="muted">as of %s</p>' % esc(view["as_of"]) + ("".join(cards) or "<p>No employees yet.</p>")
    return page("Now", body, login, csrf, refresh=60)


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
            cost += " +%d sessions cost unknown" % r["unknown_cost_sessions"]
        rows.append("<tr><td>%s</td><td>%s %s</td><td>%s</td><td>%s<br><span class=muted>since %s</span></td>"
                    "<td class=wide>%s</td><td>%s</td><td>%d</td><td class=wide>%s</td></tr>" % (
                        esc(r["employee"]), esc(r["title"]), " ".join(flags), esc(r["priority"]), esc(r["status"]),
                        esc(r["status_since"]), esc(_age(r["age_s"])), esc(cost), r["sessions"],
                        "; ".join(outcome)))
    table = ("<table><tr><th>Employee</th><th>Assignment</th><th>Prio</th><th>Status</th><th class=wide>Age</th>"
             "<th>Cost to date</th><th>Sessions</th><th class=wide>Outcome</th></tr>%s</table>" % "".join(rows))
    emps = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%d</td><td>%d</td><td>%s</td></tr>" % (
        esc(e["employee"]), esc(_usd(e["total_usd"])), esc(_usd(e["attributed_usd"])),
        esc(_usd(e["unattributed_usd"])), e["unknown_cost_sessions"], e["done"], esc(_usd(e["cost_per_done_usd"])))
        for e in view["employees"])
    per_emp = ("<h2>Last %d days</h2><table><tr><th>Employee</th><th>Total</th><th>Attributed</th>"
               "<th>Unattributed</th><th>Cost unknown</th><th>Done</th><th>Cost per done</th></tr>%s</table>"
               % (view["window_days"], emps))
    upkeep = "".join("<li>%s: %d routines, %s, %d sessions</li>" % (
        esc(u["employee"]), u["works"], esc(_usd(u["cost_usd"])), u["sessions"]) for u in view["upkeep"])
    body = ('<p class="muted">as of %s; costs in %s</p>' % (esc(view["as_of"]), esc(view["settings"]["cost_label"]))
            + table + per_emp + ("<h2>Upkeep</h2><ul>%s</ul>" % upkeep if upkeep else ""))
    return page("Assignments", body, login, csrf)


def diagnostics_page(view, login, csrf):
    rows = "".join("<tr><td>%s</td><td>%d</td><td>%s</td><td>%s</td><td>%s</td><td>%d</td><td>%d</td></tr>" % (
        esc(s["source"]), s["events"], esc(s["last_seq"]), esc(s["last_received_at"]),
        esc(", ".join("%d-%d" % (g["from"], g["to"]) for g in s["gaps"]) or "none"), s["id_conflicts"], s["clamped"])
        for s in view["sources"])
    body = ("<table><tr><th>Source</th><th>Events</th><th>Last seq</th><th>Last received</th><th>Gaps</th>"
            "<th>id conflicts</th><th>Clamped</th></tr>%s</table>" % rows)
    return page("Diagnostics", body, login, csrf)


def login_page(csrf, error=None):
    body = ("%s<form method=post action=/login><input type=hidden name=csrf value=\"%s\">"
            "<p><label>Login <input name=login autocomplete=username required></label></p>"
            "<p><label>Password <input type=password name=password autocomplete=current-password required></label></p>"
            "<p><button>Log in</button></p></form>" % (
                '<p class="tag">%s</p>' % esc(error) if error else "", esc(csrf)))
    return page("Log in", body)


def password_page(login, csrf, must_change, error=None):
    note = "<p>Choose a new password before you continue.</p>" if must_change else ""
    body = ("%s%s<form method=post action=/password><input type=hidden name=csrf value=\"%s\">"
            "<p><label>Current password <input type=password name=current autocomplete=current-password required>"
            "</label></p><p><label>New password <input type=password name=new autocomplete=new-password minlength=12 "
            "required></label></p><p><button>Change password</button></p></form>" % (
                '<p class="tag">%s</p>' % esc(error) if error else "", note, esc(csrf)))
    return page("Password", body, login, csrf)
