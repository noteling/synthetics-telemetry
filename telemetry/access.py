"""Local access snapshot viewer. No dependency on the employee engine."""
import json
import os
from pathlib import Path
import stat

from .pages import esc
from .store import TENANT_ID_RE


def card(item):
    mode = {"host-account": "Full access", "workspace-write": "Restricted shell only"}.get(item["mode"], "Unknown")
    parts = ["<section><h2>%s · %s</h2><p>%s</p>" % (mode, esc(item["name"]), esc(item["id"]))]
    for key in ("read", "write"):
        paths = item["folders"][key]
        if not isinstance(paths, list):
            raise ValueError
        parts.append("<p>Declared %s: %s</p>" % (
            key, ", ".join("<code>%s</code>" % esc(path) for path in paths) or "none"))
    parts.append("<p>Secrets: assume on · Mail: assume on · Browser: assume on</p></section>")
    return "".join(parts)


def render(data, tenant):
    unavailable = "<p>No snapshot available.</p>"
    if not TENANT_ID_RE.fullmatch(tenant):
        return unavailable
    try:
        path = Path(data) / "tenants" / (tenant + ".access.json")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8") as stream:
            mode = os.fstat(fd).st_mode
            if not stat.S_ISREG(mode) or mode & 0o077:
                return unavailable
            snapshot = json.load(stream)
        if snapshot["tenant"] != tenant or not snapshot["cards"]:
            return unavailable
        return ("<h1>Employee access</h1><p>Saved settings exported %s. Not live verification.</p>"
                "<p>Folder grants are instructions, not guaranteed isolation. Treat Keychain as reachable; "
                "for a hard guarantee use a separate account or VM. Sensitive access is assumed, not tested. "
                "Host tools (launchctl, git push, job start, open -n, screen.lock) are outside shell limits.</p>"
                % esc(snapshot["exported"])) + "".join(card(item) for item in snapshot["cards"])
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return unavailable
