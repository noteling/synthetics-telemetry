"""Shared test helpers: call the WSGI app in-process, load the edge fixture."""
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone

from telemetry.app import make_app
from telemetry.store import Control, TenantStore

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")
CLOCK = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)


def fixture_lines(letter):
    with open(os.path.join(FIXTURES, "edge.ndjson"), encoding="utf-8") as fh:
        return [line.replace("{T}", letter) for line in fh.read().splitlines() if line.strip()]


def fixture_expected(letter):
    with open(os.path.join(FIXTURES, "edge.expected.json"), encoding="utf-8") as fh:
        text = fh.read().replace("{T}", letter)
    data = json.loads(text)
    data.pop("_comment", None)
    return data


def by_source(lines):
    out = {}
    for line in lines:
        out.setdefault(json.loads(line)["source"], []).append(line)
    return out


class Response(object):
    def __init__(self, status, headers, body):
        self.status = status
        self.code = int(status.split()[0])
        self.headers = dict(headers)
        self.body = body

    def json(self):
        return json.loads(self.body.decode("utf-8"))


def call(app, method, path, body=b"", headers=None, query="", environ_extra=None):
    if isinstance(body, str):
        body = body.encode("utf-8")
    environ = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "SERVER_NAME": "test",
        "SERVER_PORT": "80",
        "SERVER_PROTOCOL": "HTTP/1.1",
        "REMOTE_ADDR": "127.0.0.1",
        "wsgi.version": (1, 0),
        "wsgi.url_scheme": "http",
        "wsgi.input": io.BytesIO(body),
        "wsgi.errors": io.StringIO(),
        "wsgi.multithread": False,
        "wsgi.multiprocess": False,
        "wsgi.run_once": False,
        "CONTENT_LENGTH": str(len(body)),
    }
    if body:
        environ["CONTENT_TYPE"] = "application/x-ndjson"
    environ.update(environ_extra or {})
    for key, value in (headers or {}).items():
        environ["HTTP_" + key.upper().replace("-", "_")] = value
    captured = {}

    def start_response(status, response_headers, exc_info=None):
        captured["status"] = status
        captured["headers"] = response_headers

    chunks = app(environ, start_response)
    try:
        data = b"".join(chunks)
    finally:
        if hasattr(chunks, "close"):
            chunks.close()
    return Response(captured["status"], captured["headers"], data)


def bearer(token):
    return {"Authorization": "Bearer " + token}


class ServerCase(unittest.TestCase):
    """A fresh data dir and app per test, with a fixed clock."""

    rate = 1000.0

    def setUp(self):
        self.data_dir = tempfile.mkdtemp(prefix="telemetry-test-")
        self.addCleanup(shutil.rmtree, self.data_dir, True)
        self.control = Control(self.data_dir)
        self.addCleanup(self.control.close)
        self.app = make_app(self.data_dir, clock=lambda: CLOCK, rate_per_s=self.rate, burst=self.rate)
        self.addCleanup(self.app.close)

    def open_store(self, tenant_id):
        store = TenantStore(self.data_dir, tenant_id)
        self.addCleanup(store.close)
        return store

    def tenant(self, name, sources=("emp-a", "emp-b", "emp-c", "emp-d")):
        tenant_id = self.control.add_tenant(name)
        tokens = {"tenant": tenant_id}
        for source in sources:
            tokens[source] = self.control.issue_token(tenant_id, "ingest", source)
        tokens["read"] = self.control.issue_token(tenant_id, "read", "reader")
        return tokens

    def ingest(self, token, lines):
        return call(self.app, "POST", "/v1/ingest", "\n".join(lines) + "\n", bearer(token))

    def load_fixture(self, tokens, letter):
        results = {}
        for source, lines in by_source(fixture_lines(letter)).items():
            resp = self.ingest(tokens[source], lines)
            self.assertEqual(resp.code, 200, resp.body)
            results[source] = resp.json()
        return results

    def get_json(self, token, path):
        resp = call(self.app, "GET", path, headers=bearer(token))
        self.assertEqual(resp.code, 200, resp.body)
        return resp.json()
