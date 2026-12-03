"""Storage: control.sqlite3 (tenants, tokens) and one tenants/<id>.sqlite3 per tenant.

Every accepted event goes into the append-only `events` log, then into the projections in the
same transaction. Projections are order-independent (last-writer-wins on explicit keys, history
rows sorted at read time), so `rebuild()` in any order gives the same views.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

from .contract import ContractError, format_ts, payload_sha256, validate_line

TENANT_ID_RE = re.compile(r"^t_[0-9a-f]{16}$")
TOKEN_KINDS = ("ingest", "read")
FUTURE_SKEW = timedelta(minutes=5)

CONTROL_SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL, disabled_at TEXT);
CREATE TABLE IF NOT EXISTS tokens (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id), kind TEXT NOT NULL,
  source_label TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
  revoked_at TEXT, last_used_at TEXT);
"""

TENANT_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, type TEXT NOT NULL, source TEXT NOT NULL, seq INTEGER,
  employee TEXT NOT NULL, occurred_at TEXT NOT NULL, received_at TEXT NOT NULL,
  clamped INTEGER NOT NULL DEFAULT 0, payload_sha256 TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_source_seq ON events(source, seq);
CREATE TABLE IF NOT EXISTS diag_counters (
  source TEXT NOT NULL, name TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (source, name));
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS employees (
  id TEXT PRIMARY KEY, name TEXT, role TEXT, kind TEXT NOT NULL DEFAULT 'employee',
  seen_key TEXT, last_received_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS works (
  id TEXT PRIMARY KEY, employee TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL,
  kind TEXT NOT NULL, priority INTEGER, waiting_for TEXT, wake_at TEXT, waiting_on TEXT,
  assigned_by TEXT, updated_at TEXT NOT NULL, lww_key TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS work_status_history (
  work_id TEXT NOT NULL, status TEXT NOT NULL, at TEXT NOT NULL, sort_key TEXT NOT NULL,
  event_id TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS wsh_work ON work_status_history(work_id, sort_key);
CREATE TABLE IF NOT EXISTS evidence (
  work_id TEXT NOT NULL, level TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, note TEXT,
  event_id TEXT NOT NULL, idx INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS run_starts (
  run_id TEXT PRIMARY KEY, employee TEXT NOT NULL, started_at TEXT NOT NULL, work_ids TEXT NOT NULL,
  lww_key TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, employee TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT NOT NULL,
  outcome TEXT NOT NULL, cost_usd REAL, attribution TEXT NOT NULL, lww_key TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS run_works (run_id TEXT NOT NULL, work_id TEXT NOT NULL, share REAL NOT NULL);
CREATE INDEX IF NOT EXISTS run_works_work ON run_works(work_id);
CREATE TABLE IF NOT EXISTS questions (
  id TEXT PRIMARY KEY, employee TEXT NOT NULL, to_id TEXT, to_kind TEXT, work_id TEXT,
  asked_at TEXT, opened_key TEXT, closed_at TEXT, outcome TEXT, closed_key TEXT);
"""

PROJECTION_TABLES = ("employees", "works", "work_status_history", "evidence", "run_starts", "runs",
                     "run_works", "questions")

DEFAULT_SETTINGS = {"burn_hours": "24", "burn_usd": "10.0", "cost_label": "API-equivalent USD"}


def _now():
    return datetime.now(timezone.utc)


def _connect(path):
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def token_sha(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Control(object):
    """Tenants and tokens. Only auth.py and the operator CLI use this."""

    def __init__(self, data_dir):
        self.data_dir = data_dir
        os.makedirs(os.path.join(data_dir, "tenants"), exist_ok=True)
        self.path = os.path.join(data_dir, "control.sqlite3")
        self._local = threading.local()
        self.conn.executescript(CONTROL_SCHEMA)

    @property
    def conn(self):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = _connect(self.path)
            self._local.conn = conn
        return conn

    def close(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    def add_tenant(self, name):
        tenant_id = "t_" + secrets.token_hex(8)
        self.conn.execute("INSERT INTO tenants (id, name, created_at) VALUES (?, ?, ?)",
                          (tenant_id, name, format_ts(_now())))
        TenantStore(self.data_dir, tenant_id, create=True).close()
        return tenant_id

    def disable_tenant(self, tenant_id):
        self.conn.execute("UPDATE tenants SET disabled_at = ? WHERE id = ? AND disabled_at IS NULL",
                          (format_ts(_now()), tenant_id))

    def issue_token(self, tenant_id, kind, label):
        if kind not in TOKEN_KINDS:
            raise ValueError("token kind must be one of %s" % ", ".join(TOKEN_KINDS))
        if not self.conn.execute("SELECT 1 FROM tenants WHERE id = ?", (tenant_id,)).fetchone():
            raise ValueError("no such tenant")
        token = "tlm_%s_%s" % (kind, secrets.token_urlsafe(32))
        self.conn.execute(
            "INSERT INTO tokens (id, tenant_id, kind, source_label, sha256, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("k_" + secrets.token_hex(8), tenant_id, kind, label, token_sha(token), format_ts(_now())))
        return token

    def revoke_token(self, token):
        self.conn.execute("UPDATE tokens SET revoked_at = ? WHERE sha256 = ? AND revoked_at IS NULL",
                          (format_ts(_now()), token_sha(token)))

    def lookup(self, token):
        """Active token -> {token_id, tenant_id, kind, label}; None when unknown, revoked or tenant disabled."""
        row = self.conn.execute(
            "SELECT k.id, k.tenant_id, k.kind, k.source_label FROM tokens k JOIN tenants t ON t.id = k.tenant_id "
            "WHERE k.sha256 = ? AND k.revoked_at IS NULL AND t.disabled_at IS NULL",
            (token_sha(token),)).fetchone()
        if row is None:
            return None
        return {"token_id": row[0], "tenant_id": row[1], "kind": row[2], "label": row[3]}

    def touch(self, token_id, at):
        self.conn.execute("UPDATE tokens SET last_used_at = ? WHERE id = ?", (format_ts(at), token_id))


def _pad(seq):
    return "" if seq is None else "%020d" % seq


class TenantStore(object):
    """One tenant's file. The only object that holds a connection to it."""

    def __init__(self, data_dir, tenant_id, create=False):
        if not TENANT_ID_RE.match(tenant_id or ""):
            raise ValueError("bad tenant id")
        self.tenant_id = tenant_id
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, "tenants", tenant_id + ".sqlite3")
        if not create and not os.path.exists(self.path):
            raise LookupError("tenant file missing")
        self.conn = _connect(self.path)
        if create:
            self.conn.executescript(TENANT_SCHEMA)
            for key, value in DEFAULT_SETTINGS.items():
                self.conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value))

    def close(self):
        self.conn.close()

    # ---- ingest -------------------------------------------------------------------------
    def ingest(self, lines, source_label, received_at):
        """lines: list of str (physical lines). Returns the per-batch result dict."""
        received = format_ts(received_at)
        clamp_limit = format_ts(received_at + FUTURE_SKEW)
        result = {"accepted": 0, "duplicate": 0, "rejected": []}
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            for number, text in enumerate(lines, 1):
                if not text.strip():
                    continue
                try:
                    env = validate_line(text)
                except ContractError as exc:
                    result["rejected"].append(
                        {"line": number, "id": exc.event_id, "error": str(exc), "retry": False})
                    continue
                if env["source"] != source_label:
                    result["rejected"].append(
                        {"line": number, "id": env["id"], "error": "source_mismatch", "retry": False})
                    continue
                sha = payload_sha256(env)
                row = conn.execute("SELECT payload_sha256 FROM events WHERE id = ?", (env["id"],)).fetchone()
                if row is not None:
                    if row[0] == sha:
                        result["duplicate"] += 1
                    else:
                        self._count(source_label, "id_conflicts")
                        result["rejected"].append(
                            {"line": number, "id": env["id"], "error": "id_conflict", "retry": False})
                    continue
                occurred = env["occurred_at"]
                clamped = 0
                if occurred > clamp_limit:
                    occurred, clamped = received, 1
                conn.execute(
                    "INSERT INTO events (id, type, source, seq, employee, occurred_at, received_at, clamped, "
                    "payload_sha256, body) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (env["id"], env["type"], env["source"], env["seq"], env["employee"], occurred, received,
                     clamped, sha, json.dumps(env, sort_keys=True)))
                self._apply(env, occurred, received)
                result["accepted"] += 1
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return result

    def _count(self, source, name):
        self.conn.execute(
            "INSERT INTO diag_counters (source, name, n) VALUES (?, ?, 1) "
            "ON CONFLICT(source, name) DO UPDATE SET n = n + 1", (source, name))

    # ---- projections ----------------------------------------------------------------------
    def _apply(self, env, occurred, received):
        conn = self.conn
        data = env["data"]
        employee = env["employee"]
        key = "|".join((occurred, env["source"], _pad(env["seq"]), env["id"]))
        conn.execute(
            "INSERT INTO employees (id, name, kind, last_received_at) VALUES (?, ?, 'employee', ?) "
            "ON CONFLICT(id) DO UPDATE SET last_received_at = MAX(last_received_at, excluded.last_received_at)",
            (employee, employee, received))
        kind = env["type"]
        if kind == "employee.seen":
            conn.execute(
                "UPDATE employees SET name = ?, role = ?, kind = ?, seen_key = ? "
                "WHERE id = ? AND (seen_key IS NULL OR seen_key < ?)",
                (data["name"], data.get("role"), data["kind"], key, employee, key))
        elif kind == "work.upsert":
            wkey = data["updated_at"] + "|" + key
            conn.execute(
                "INSERT INTO work_status_history (work_id, status, at, sort_key, event_id) VALUES (?, ?, ?, ?, ?)",
                (data["work_id"], data["status"], data["updated_at"], wkey, env["id"]))
            values = (data["work_id"], employee, data["title"], data["status"], data["kind"], data.get("priority"),
                      data.get("waiting_for"), data.get("wake_at"),
                      None if data.get("waiting_on") is None else json.dumps(data["waiting_on"]),
                      data.get("assigned_by"), data["updated_at"], wkey)
            conn.execute(
                "INSERT INTO works (id, employee, title, status, kind, priority, waiting_for, wake_at, waiting_on, "
                "assigned_by, updated_at, lww_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET employee = excluded.employee, title = excluded.title, "
                "status = excluded.status, kind = excluded.kind, priority = excluded.priority, "
                "waiting_for = excluded.waiting_for, wake_at = excluded.wake_at, waiting_on = excluded.waiting_on, "
                "assigned_by = excluded.assigned_by, updated_at = excluded.updated_at, lww_key = excluded.lww_key "
                "WHERE excluded.lww_key > works.lww_key", values)
        elif kind == "work.evidence":
            for idx, item in enumerate(data["items"]):
                conn.execute(
                    "INSERT INTO evidence (work_id, level, kind, ref, note, event_id, idx) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (data["work_id"], item["level"], item["kind"], item["ref"], item.get("note"), env["id"], idx))
        elif kind == "run.started":
            conn.execute(
                "INSERT INTO run_starts (run_id, employee, started_at, work_ids, lww_key) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(run_id) DO UPDATE SET employee = excluded.employee, started_at = excluded.started_at, "
                "work_ids = excluded.work_ids, lww_key = excluded.lww_key WHERE excluded.lww_key > run_starts.lww_key",
                (data["run_id"], employee, data["started_at"], json.dumps(data.get("work_ids") or []), key))
        elif kind == "run.ended":
            cur = conn.execute(
                "INSERT INTO runs (id, employee, started_at, ended_at, outcome, cost_usd, attribution, lww_key) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET employee = excluded.employee, started_at = excluded.started_at, "
                "ended_at = excluded.ended_at, outcome = excluded.outcome, cost_usd = excluded.cost_usd, "
                "attribution = excluded.attribution, lww_key = excluded.lww_key WHERE excluded.lww_key > runs.lww_key",
                (data["run_id"], employee, data["started_at"], data["ended_at"], data["outcome"],
                 data.get("cost_usd"), data["attribution"], key))
            if cur.rowcount:
                conn.execute("DELETE FROM run_works WHERE run_id = ?", (data["run_id"],))
                work_ids = sorted(set(data["work_ids"]))
                for work_id in work_ids:
                    conn.execute("INSERT INTO run_works (run_id, work_id, share) VALUES (?, ?, ?)",
                                 (data["run_id"], work_id, 1.0 / len(work_ids)))
        elif kind == "question.opened":
            conn.execute(
                "INSERT INTO questions (id, employee, to_id, to_kind, work_id, asked_at, opened_key) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET employee = excluded.employee, "
                "to_id = excluded.to_id, to_kind = excluded.to_kind, work_id = excluded.work_id, "
                "asked_at = excluded.asked_at, opened_key = excluded.opened_key "
                "WHERE questions.opened_key IS NULL OR excluded.opened_key > questions.opened_key",
                (data["question_id"], employee, data["to"], data["to_kind"], data.get("work_id"),
                 data["asked_at"], key))
        elif kind == "question.closed":
            conn.execute(
                "INSERT INTO questions (id, employee, closed_at, outcome, closed_key) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET closed_at = excluded.closed_at, outcome = excluded.outcome, "
                "closed_key = excluded.closed_key "
                "WHERE questions.closed_key IS NULL OR excluded.closed_key > questions.closed_key",
                (data["question_id"], employee, data["closed_at"], data["outcome"], key))
        else:
            raise AssertionError(kind)

    def rebuild(self, order=None):
        """Drop every projection and replay the raw log. `order` (tests) permutes the event ids."""
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            for table in PROJECTION_TABLES:
                conn.execute("DELETE FROM %s" % table)
            ids = [r[0] for r in conn.execute("SELECT id FROM events ORDER BY rowid")]
            if order is not None:
                ids = list(order(ids))
            for event_id in ids:
                body, occurred, received = conn.execute(
                    "SELECT body, occurred_at, received_at FROM events WHERE id = ?", (event_id,)).fetchone()
                self._apply(json.loads(body), occurred, received)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return len(ids)

    def settings(self):
        out = dict(DEFAULT_SETTINGS)
        out.update(dict(self.conn.execute("SELECT key, value FROM settings").fetchall()))
        return {"burn_hours": int(out["burn_hours"]), "burn_usd": float(out["burn_usd"]),
                "cost_label": out["cost_label"]}
