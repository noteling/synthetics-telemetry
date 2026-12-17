"""Operator CLI: `python -m telemetry --data DIR <command>`. The same image runs `serve`.

Secrets are printed once (token issue, viewer add) and read from stdin when given back (token revoke), so they
never appear in a process list or shell history.
"""
from __future__ import annotations

import argparse
import os
import sys

from .store import Control, TenantStore


def _control(args):
    return Control(args.data)


def cmd_tenant_add(args, out):
    control = _control(args)
    try:
        print(control.add_tenant(args.name), file=out)
    finally:
        control.close()


def cmd_tenant_list(args, out):
    control = _control(args)
    try:
        for t in control.tenants():
            print("%s\t%s\t%s%s" % (t["id"], t["name"], t["created_at"],
                                    "\tdisabled " + t["disabled_at"] if t["disabled_at"] else ""), file=out)
    finally:
        control.close()


def cmd_tenant_disable(args, out):
    control = _control(args)
    try:
        control.disable_tenant(args.tenant)
    finally:
        control.close()


def cmd_token_issue(args, out):
    control = _control(args)
    try:
        print(control.issue_token(args.tenant, args.kind, args.label), file=out)
    finally:
        control.close()


def cmd_token_revoke(args, out, stdin):
    token = stdin.readline().strip()
    if not token:
        raise SystemExit("token revoke: give the token on stdin")
    control = _control(args)
    try:
        control.revoke_token(token)
    finally:
        control.close()


def cmd_viewer_add(args, out):
    control = _control(args)
    try:
        password = control.add_viewer(args.tenant, args.login)
    finally:
        control.close()
    print("one-time password (shown once; changed at first login): %s" % password, file=out)


def cmd_viewer_list(args, out):
    control = _control(args)
    try:
        for viewer, login in control.active_viewers(args.tenant):
            print(viewer, login, file=out)
    finally:
        control.close()


def cmd_access_bind(args, out):
    control = _control(args)
    try:
        login = control.bind_reader(args.tenant, args.viewer)
        if login:
            print("Access reader:", args.tenant, args.viewer, login, file=out)
        else:
            print("Access reader cleared", file=out)
    finally:
        control.close()


def cmd_viewer_disable(args, out):
    control = _control(args)
    try:
        if not control.disable_viewer(args.login):
            raise SystemExit("viewer disable: no active viewer %s" % args.login)
    finally:
        control.close()


def cmd_rebuild(args, out):
    store = TenantStore(args.data, args.tenant)
    try:
        print("replayed %d events" % store.rebuild(), file=out)
    finally:
        store.close()


def cmd_setting(args, out):
    """Show the Now v2 health thresholds of a tenant, or set one (a positive integer)."""
    from .store import HEALTH_DEFAULTS
    store = TenantStore(args.data, args.tenant)
    try:
        if args.key is not None:
            if args.key not in HEALTH_DEFAULTS:
                raise SystemExit("setting: KEY must be one of %s" % ", ".join(sorted(HEALTH_DEFAULTS)))
            if args.value is None or not args.value.isdigit() or int(args.value) < 1:
                raise SystemExit("setting: VALUE must be a positive integer")
            store.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                               (args.key, str(int(args.value))))
        for key, value in sorted(store.health_settings().items()):
            print("%s %d" % (key, value), file=out)
    finally:
        store.close()


def cmd_export_tenant(args, out):
    store = TenantStore(args.data, args.tenant)
    try:
        fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        count = 0
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for body in store.export_events():
                fh.write(body + "\n")
                count += 1
    finally:
        store.close()
    print("exported %d events to %s" % (count, args.out), file=out)


def cmd_delete_tenant(args, out):
    if args.confirm != args.tenant:
        raise SystemExit("delete-tenant: repeat the tenant id with --confirm; nothing deleted")
    control = _control(args)
    try:
        control.delete_tenant(args.tenant)
    finally:
        control.close()
    print("deleted %s" % args.tenant, file=out)


def serve_check(public_url, insecure_dev):
    """The deploy rule: Secure cookies assume TLS, so a public URL that is not https is refused unless
    --insecure-dev. Returns secure_cookies."""
    if insecure_dev:
        return False
    if not public_url or not public_url.startswith("https://"):
        raise SystemExit("serve: --public-url must be an https:// URL (TLS terminated in front of this server); "
                         "use --insecure-dev only for local development")
    return True


def cmd_serve(args, out, runner=None):
    secure = serve_check(args.public_url or os.environ.get("TELEMETRY_PUBLIC_URL"), args.insecure_dev)
    from .app import make_app
    app = make_app(args.data, secure_cookies=secure)
    if getattr(args, "local_access", False):
        if args.host != "127.0.0.1" or not args.insecure_dev or args.public_url or os.getenv("TELEMETRY_PUBLIC_URL"):
            app.close()
            raise SystemExit("local access requires direct --host 127.0.0.1 --insecure-dev without public URL")
        app.access_host = "127.0.0.1:%d" % args.port
    try:
        if runner is not None:
            return runner(app, args.host, args.port)
        try:
            import waitress
        except ImportError:
            if not args.insecure_dev:
                raise SystemExit("serve: waitress is not installed (the container has it pinned by hash)")
            from wsgiref.simple_server import make_server
            print("insecure-dev: wsgiref on %s:%d" % (args.host, args.port), file=out)
            make_server(args.host, args.port, app).serve_forever()
            return None
        waitress.serve(app, host=args.host, port=args.port, threads=8, max_request_body_size=1024 * 1024,
                       channel_timeout=30, ident="telemetry")
        return None
    finally:
        app.close()


def parser():
    p = argparse.ArgumentParser(prog="telemetry")
    p.add_argument("--data", required=True, help="data directory (control.sqlite3, tenants/)")
    sub = p.add_subparsers(dest="command", required=True)
    tenant = sub.add_parser("tenant").add_subparsers(dest="action", required=True)
    t = tenant.add_parser("add")
    t.add_argument("name")
    t.set_defaults(func=cmd_tenant_add)
    tenant.add_parser("list").set_defaults(func=cmd_tenant_list)
    t = tenant.add_parser("disable")
    t.add_argument("tenant")
    t.set_defaults(func=cmd_tenant_disable)
    token = sub.add_parser("token").add_subparsers(dest="action", required=True)
    t = token.add_parser("issue")
    t.add_argument("tenant")
    t.add_argument("kind", choices=("ingest", "read"))
    t.add_argument("label", help="ingest: the source label the token may send as")
    t.set_defaults(func=cmd_token_issue)
    token.add_parser("revoke", help="reads the token from stdin").set_defaults(func=cmd_token_revoke, stdin=True)
    viewer = sub.add_parser("viewer").add_subparsers(dest="action", required=True)
    t = viewer.add_parser("add")
    t.add_argument("tenant")
    t.add_argument("login")
    t.set_defaults(func=cmd_viewer_add)
    t = viewer.add_parser("list")
    t.add_argument("tenant")
    t.set_defaults(func=cmd_viewer_list)
    t = sub.add_parser("access-bind", help="set sole access reader; ends affected tenant sessions")
    t.add_argument("tenant")
    t.add_argument("viewer")
    t.set_defaults(func=cmd_access_bind)
    sub.add_parser("access-unbind", help="end affected tenant sessions and clear access reader").set_defaults(
        func=cmd_access_bind, tenant=None, viewer=None)
    t = viewer.add_parser("disable")
    t.add_argument("login")
    t.set_defaults(func=cmd_viewer_disable)
    t = sub.add_parser("rebuild")
    t.add_argument("tenant")
    t.set_defaults(func=cmd_rebuild)
    t = sub.add_parser("setting", help="show or set a Now v2 health threshold")
    t.add_argument("tenant")
    t.add_argument("key", nargs="?")
    t.add_argument("value", nargs="?")
    t.set_defaults(func=cmd_setting)
    t = sub.add_parser("export-tenant")
    t.add_argument("tenant")
    t.add_argument("out", help="new NDJSON file (refused if it exists)")
    t.set_defaults(func=cmd_export_tenant)
    t = sub.add_parser("delete-tenant")
    t.add_argument("tenant")
    t.add_argument("--confirm", required=True, help="the tenant id again")
    t.set_defaults(func=cmd_delete_tenant)
    t = sub.add_parser("serve")
    t.add_argument("--local-access", action="store_true", help="direct loopback access cards; never proxy")
    t.add_argument("--host", default="0.0.0.0")
    t.add_argument("--port", type=int, default=8080)
    t.add_argument("--public-url", help="https URL viewers use (or TELEMETRY_PUBLIC_URL)")
    t.add_argument("--insecure-dev", action="store_true", help="plain HTTP, cookies without Secure; local only")
    t.set_defaults(func=cmd_serve)
    return p


def main(argv=None, out=None, stdin=None):
    args = parser().parse_args(argv)
    out = out or sys.stdout
    try:
        if getattr(args, "stdin", False):
            return args.func(args, out, stdin or sys.stdin)
        return args.func(args, out)
    except (ValueError, LookupError) as exc:
        raise SystemExit("%s: %s" % (args.command, exc))
