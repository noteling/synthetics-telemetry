"""Owner-side only. Export the explicit home list, not an automatically discovered fleet."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from telemetry.store import TENANT_ID_RE


def saved_mode(home):
    from synthetics import brainconfig, runtime
    from synthetics.brain import executor_capabilities

    config, _ = runtime._read(home / runtime.CONFIG_FILE, None)
    if config is None:
        return "unknown"
    backend = config.get("brain", "claude")
    sandbox = None
    if backend == "configured":
        selection = brainconfig.load(config["brain_config"])
        if selection.fingerprint != config["brain_config_sha256"]:
            return "unknown"
        backend = "codex" if selection.adapter == "codex-cli" else "claude"
        sandbox = selection.sandbox
    return executor_capabilities(backend, sandbox=sandbox)["shell_sandbox"]


def reader(path):
    db = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA query_only=1")
    db.execute("PRAGMA trusted_schema=OFF")
    return closing(db)


def employee(home):
    with reader(home / "state.sqlite3") as db:
        db.execute("BEGIN")
        (eid, name), = db.execute("SELECT id, json_extract(data,'$.name') FROM identity")
        folders = {"read": [], "write": []}
        for mode, path in db.execute(
                "SELECT json_extract(data,'$.mode'), json_extract(data,'$.path') FROM access_grants "
                "WHERE json_extract(data,'$.revoked_at') IS NULL"):
            if mode not in folders or not isinstance(path, str) or not path.startswith("/"):
                raise ValueError("invalid grant")
            folders[mode].append(path)
    return dict(id=eid, name=name, mode=saved_mode(home), folders=folders)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("tenant")
    parser.add_argument("homes", type=Path, nargs="+")
    args = parser.parse_args(argv)
    if not TENANT_ID_RE.fullmatch(args.tenant):
        parser.error("invalid tenant")
    with reader(args.data / "control.sqlite3") as db:
        if not db.execute("SELECT 1 FROM access_reader a JOIN tenants t ON t.id=a.tenant_id "
                          "JOIN viewers v ON v.id=a.viewer_id AND v.tenant_id=t.id "
                          "WHERE t.id=? AND t.disabled_at IS NULL AND v.disabled_at IS NULL",
                          (args.tenant,)).fetchone():
            parser.error("no active access reader for this tenant")
    cards = [employee(home) for home in args.homes]
    if len({card["id"] for card in cards}) != len(cards):
        parser.error("duplicate employee")
    snapshot = dict(tenant=args.tenant, exported=datetime.now(timezone.utc).isoformat(), cards=cards)
    target = args.data / "tenants" / (args.tenant + ".access.json")
    fd, temp = tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(snapshot, stream)
        os.replace(temp, target)
    finally:
        Path(temp).unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, ValueError, TypeError, ImportError):
        raise SystemExit("Access export failed. Check owner environment, binding and home schemas; "
                         "previous snapshot not refreshed.") from None
