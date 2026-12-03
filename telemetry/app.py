"""WSGI app. Plain callable: tests call it in-process, the container runs it under waitress (S2)."""
from __future__ import annotations

import json
import threading
from collections import namedtuple
from datetime import datetime, timezone

from . import auth, views
from .store import Control

MAX_LINES = 500
MAX_BYTES = 512 * 1024

Route = namedtuple("Route", "method path handler auth shows_canary")


class HTTPError(Exception):
    def __init__(self, status, message, headers=None):
        Exception.__init__(self, message)
        self.status = status
        self.headers = headers or []


STATUS = {200: "200 OK", 400: "400 Bad Request", 401: "401 Unauthorized", 403: "403 Forbidden",
          404: "404 Not Found", 405: "405 Method Not Allowed", 411: "411 Length Required",
          413: "413 Payload Too Large", 415: "415 Unsupported Media Type", 429: "429 Too Many Requests",
          500: "500 Internal Server Error"}


def _ingest(app, scope, environ):
    try:
        length = int(environ.get("CONTENT_LENGTH") or "")
    except ValueError:
        raise HTTPError(411, "content length required")
    if length < 0:
        raise HTTPError(400, "content length must not be negative")
    if length > MAX_BYTES:
        raise HTTPError(413, "batch larger than %d bytes" % MAX_BYTES)
    ctype = (environ.get("CONTENT_TYPE") or "application/x-ndjson").split(";")[0].strip()
    if ctype not in ("application/x-ndjson", "application/json"):
        raise HTTPError(415, "use application/x-ndjson")
    raw = environ["wsgi.input"].read(length)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPError(400, "body is not UTF-8")
    lines = [line.rstrip("\r") for line in text.split("\n")]
    if sum(1 for line in lines if line.strip()) > MAX_LINES:
        raise HTTPError(413, "batch has more than %d lines" % MAX_LINES)
    return scope.store.ingest(lines, scope.token["label"], app.clock())


def _now(app, scope, environ):
    return views.now_view(scope.store, app.clock())


def _assignments(app, scope, environ):
    return views.assignments_view(scope.store, app.clock())


def _diagnostics(app, scope, environ):
    return views.diagnostics_view(scope.store, app.clock())


ROUTES = [
    Route("POST", "/v1/ingest", _ingest, "ingest", False),
    Route("GET", "/v1/now.json", _now, "read", True),
    Route("GET", "/v1/assignments.json", _assignments, "read", True),
    Route("GET", "/v1/diagnostics.json", _diagnostics, "read", False),
]


class RateLimiter(object):
    """Token bucket per token id, on the app clock."""

    def __init__(self, rate, burst):
        self.rate, self.burst = float(rate), float(burst)
        self.buckets = {}
        self.lock = threading.Lock()

    def take(self, key, now):
        with self.lock:
            level, last = self.buckets.get(key, (self.burst, now))
            level = min(self.burst, level + (now - last).total_seconds() * self.rate)
            if level < 1.0:
                self.buckets[key] = (level, now)
                return max(1, int((1.0 - level) / self.rate + 0.999))
            self.buckets[key] = (level - 1.0, now)
            return 0


class App(object):
    def __init__(self, data_dir, clock=None, rate_per_s=20.0, burst=20.0):
        self.data_dir = data_dir
        self.control = Control(data_dir)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.limiter = RateLimiter(rate_per_s, burst)

    def close(self):
        self.control.close()

    def __call__(self, environ, start_response):
        status, body, headers = self.handle(environ)
        data = json.dumps(body).encode("utf-8")
        headers = [("Content-Type", "application/json"), ("Content-Length", str(len(data))),
                   ("Cache-Control", "no-store")] + headers
        start_response(STATUS[status], headers)
        return [data]

    def handle(self, environ):
        path = environ.get("PATH_INFO") or "/"
        method = environ.get("REQUEST_METHOD", "GET")
        matches = [r for r in ROUTES if r.path == path]
        if not matches:
            return 404, {"error": "not found"}, []
        route = next((r for r in matches if r.method == method), None)
        if route is None:
            return 405, {"error": "method not allowed"}, [("Allow", ", ".join(r.method for r in matches))]
        try:
            scope = auth.scope_for(environ, self.control, self.data_dir, route.auth)
        except auth.AuthError as exc:
            headers = [("WWW-Authenticate", "Bearer")] if exc.status == 401 else []
            return exc.status, {"error": str(exc)}, headers
        try:
            now = self.clock()
            wait = self.limiter.take(scope.token["token_id"], now)
            if wait:
                return 429, {"error": "rate limited"}, [("Retry-After", str(wait))]
            self.control.touch(scope.token["token_id"], now)
            return 200, route.handler(self, scope, environ), []
        except HTTPError as exc:
            return exc.status, {"error": str(exc)}, exc.headers
        finally:
            scope.close()


def make_app(data_dir, clock=None, rate_per_s=20.0, burst=20.0):
    return App(data_dir, clock=clock, rate_per_s=rate_per_s, burst=burst)
