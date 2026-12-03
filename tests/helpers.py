"""Shared test helpers: call the WSGI app in-process, load the edge fixture."""
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from urllib.parse import urlencode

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
        self.header_list = list(headers)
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


FORM = {"CONTENT_TYPE": "application/x-www-form-urlencoded"}


def form_cookie(resp, name):
    """The value a response sets for cookie `name` (headers may repeat Set-Cookie)."""
    for key, value in resp.header_list:
        if key == "Set-Cookie" and value.startswith(name + "="):
            return value.split(";")[0].split("=", 1)[1]
    raise AssertionError("no Set-Cookie %s" % name)


def csrf_of(resp):
    match = re.search(r'name="?csrf"? value="([^"]+)"', resp.body.decode("utf-8"))
    assert match, "no csrf field"
    return match.group(1)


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

    # ---- S2: viewers -----------------------------------------------------------------------
    def login(self, login, password, app=None, addr="127.0.0.1"):
        """The browser flow: GET /login (form token cookie), POST /login. Returns the response."""
        app = app or self.app
        form = call(app, "GET", "/login")
        pre = form_cookie(form, "tlm_login")
        body = urlencode({"csrf": pre, "login": login, "password": password})
        return call(app, "POST", "/login", body, headers={"Cookie": "tlm_login=" + pre},
                    environ_extra=dict(FORM, REMOTE_ADDR=addr))

    def viewer(self, tenant_id, login, new_password="a long new password 1"):
        """A viewer with a changed password and a live session; returns its Cookie header value."""
        one_time = self.control.add_viewer(tenant_id, login)
        resp = self.login(login, one_time)
        self.assertEqual(resp.code, 303, resp.body)
        cookie = "tlm_session=" + form_cookie(resp, "tlm_session")
        page = call(self.app, "GET", "/password", headers={"Cookie": cookie})
        body = urlencode({"csrf": csrf_of(page), "current": one_time, "new": new_password})
        done = call(self.app, "POST", "/password", body, headers={"Cookie": cookie}, environ_extra=FORM)
        self.assertEqual((done.code, done.headers.get("Location")), (303, "/"), done.body)
        return cookie

    def get_json(self, token, path):
        resp = call(self.app, "GET", path, headers=bearer(token))
        self.assertEqual(resp.code, 200, resp.body)
        return resp.json()
