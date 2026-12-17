"""WSGI app. Plain callable: tests call it in-process, the container runs it under waitress (cli serve).

Routes carry their auth kind: `ingest`/`read` (bearer token, JSON), `viewer` (session cookie, HTML), `public` (the
login form only). The tenant comes only from auth.scope_for; no handler reads a tenant from the request.
"""
from __future__ import annotations

import hmac
import json
import secrets
import threading
from collections import namedtuple
from datetime import datetime, timezone
from urllib.parse import parse_qs

from . import auth, pages, views
from .store import LOGIN_RE, Control

MAX_LINES = 500
MAX_BYTES = 512 * 1024
MAX_FORM_BYTES = 4096
LOGIN_RATE = (5.0 / 60.0, 5.0)  # 5 attempts per minute, per login and per client address
LOGIN_MAX_KEYS = 10000  # login-limiter buckets kept at once (L1: the form is public)

Route = namedtuple("Route", "method path handler auth shows_canary")


class HTTPError(Exception):
    def __init__(self, status, message, headers=None):
        Exception.__init__(self, message)
        self.status = status
        self.headers = headers or []


class Html(object):
    """An HTML (or redirect) response from a handler."""

    def __init__(self, text, status=200, headers=None):
        self.text = text
        self.status = status
        self.headers = headers or []


STATUS = {200: "200 OK", 303: "303 See Other", 400: "400 Bad Request", 401: "401 Unauthorized",
          403: "403 Forbidden", 404: "404 Not Found", 405: "405 Method Not Allowed", 411: "411 Length Required",
          413: "413 Payload Too Large", 415: "415 Unsupported Media Type", 429: "429 Too Many Requests",
          500: "500 Internal Server Error"}

# style-src 'self': the one stylesheet is served by this app (/static/app.css); no inline style is allowed.
HTML_HEADERS = [("Content-Security-Policy", "default-src 'none'; style-src 'self'; form-action 'self'; "
                                            "frame-ancestors 'none'; base-uri 'none'"),
                ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"),
                ("Referrer-Policy", "no-referrer")]


class Asset(Html):
    """A static text asset (the stylesheet): same security headers as HTML, its own content type."""

    def __init__(self, text, content_type):
        Html.__init__(self, text)
        self.content_type = content_type


def redirect(location, headers=None):
    return Html("", 303, [("Location", location)] + (headers or []))


def _length(environ, limit, what="body"):
    """The declared length, checked before anything is read (S1 r1: a negative length never reads)."""
    try:
        length = int(environ.get("CONTENT_LENGTH") or "")
    except ValueError:
        raise HTTPError(411, "content length required")
    if length < 0:
        raise HTTPError(400, "content length must not be negative")
    if length > limit:
        raise HTTPError(413, "%s larger than %d bytes" % (what, limit))
    return length


def _form(environ):
    ctype = (environ.get("CONTENT_TYPE") or "").split(";")[0].strip()
    if ctype != "application/x-www-form-urlencoded":
        raise HTTPError(415, "use a form")
    length = _length(environ, MAX_FORM_BYTES, "form")
    try:
        text = environ["wsgi.input"].read(length).decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPError(400, "form is not UTF-8")
    return {key: values[0] for key, values in parse_qs(text, keep_blank_values=True).items()}


def _same(a, b):
    return bool(a) and bool(b) and hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


# ---- bearer routes (JSON) ------------------------------------------------------------------
def _ingest(app, scope, environ):
    length = _length(environ, MAX_BYTES, "batch")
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


# ---- viewer routes (HTML) ------------------------------------------------------------------
def _viewer_page(render, view):
    def handler(app, scope, environ):
        if scope.token["must_change"]:
            return redirect("/password")
        model = view(scope.store, app.clock())
        if render is pages.now_page and _can_read(app, scope, environ):
            model["show_access"] = True
        return Html(render(model, scope.token["login"], scope.token["csrf"],
                           names=views.display_names(scope.store)))
    return handler


def _can_read(app, scope, environ):
    return (scope.token["access_reader"] and app.access_host and environ.get("HTTP_HOST") == app.access_host
             and environ.get("REMOTE_ADDR") == "127.0.0.1"
             and not any(k.startswith(("HTTP_FORWARDED", "HTTP_X_FORWARDED")) for k in environ))


def _access(app, scope, environ):
    user = scope.token
    if user["must_change"]:
        return redirect("/password")
    body = "<p>Access settings aren't set up for this login.</p>"
    if _can_read(app, scope, environ):
        from . import access
        body = access.render(app.data_dir, user["tenant_id"])
    return Html(pages.page("Employee access", body, user["login"], user["csrf"]))


def _check_csrf(scope, form):
    if not _same(form.get("csrf"), scope.token["csrf"]):
        raise HTTPError(403, "bad form token; reload the page")


def _logout(app, scope, environ):
    _check_csrf(scope, _form(environ))
    app.control.end_session(auth.cookies(environ).get(auth.SESSION_COOKIE))
    return redirect("/login", [("Set-Cookie", app.cookie(auth.SESSION_COOKIE, "", clear=True))])


def _password_form(app, scope, environ):
    return Html(pages.password_page(scope.token["login"], scope.token["csrf"], scope.token["must_change"]))


def _password_change(app, scope, environ):
    form = _form(environ)
    _check_csrf(scope, form)
    login = scope.token["login"]
    if app.login_limited(login, environ):
        return Html(pages.password_page(login, scope.token["csrf"], scope.token["must_change"], "Too many attempts; "
                                        "wait a minute."), 429)
    if app.control.check_login(login, form.get("current", "")) is None:
        return Html(pages.password_page(login, scope.token["csrf"], scope.token["must_change"],
                                        "The current password is wrong."), 400)
    try:
        app.control.set_password(scope.token["viewer_id"], form.get("new", ""),
                                 keep_session=auth.cookies(environ).get(auth.SESSION_COOKIE))
    except ValueError as exc:
        return Html(pages.password_page(login, scope.token["csrf"], scope.token["must_change"], str(exc)), 400)
    return redirect("/")


# ---- public: the login form -----------------------------------------------------------------
def _stylesheet(app, environ):
    return Asset(pages.STYLESHEET, "text/css; charset=utf-8")


def _login_form(app, environ):
    token = secrets.token_urlsafe(32)
    return Html(pages.login_page(token), headers=[("Set-Cookie", app.cookie(auth.LOGIN_COOKIE, token, max_age=3600))])


def _login(app, environ):
    form = _form(environ)
    if not _same(form.get("csrf"), auth.cookies(environ).get(auth.LOGIN_COOKIE)):
        raise HTTPError(403, "bad form token; reload the login page")
    login = form.get("login", "").strip().lower()
    if app.login_limited(login, environ):
        return Html(pages.login_page(form["csrf"], "Too many attempts; wait a minute."), 429)
    viewer = app.control.check_login(login, form.get("password", ""))
    if viewer is None:
        return Html(pages.login_page(form["csrf"], "Wrong login or password."), 401)
    cookie, _ = app.control.new_session(viewer["viewer_id"], app.clock())
    return redirect("/password" if viewer["must_change"] else "/", [
        ("Set-Cookie", app.cookie(auth.SESSION_COOKIE, cookie, max_age=14 * 86400)),
        ("Set-Cookie", app.cookie(auth.LOGIN_COOKIE, "", clear=True))])


ROUTES = [
    Route("POST", "/v1/ingest", _ingest, "ingest", False),
    Route("GET", "/v1/now.json", _now, "read", True),
    Route("GET", "/v1/assignments.json", _assignments, "read", True),
    Route("GET", "/v1/diagnostics.json", _diagnostics, "read", False),
    Route("GET", "/", _viewer_page(pages.now_page, views.now_view), "viewer", True),
    Route("GET", "/assignments", _viewer_page(pages.assignments_page, views.assignments_view), "viewer", True),
    Route("GET", "/diagnostics", _viewer_page(pages.diagnostics_page, views.diagnostics_view), "viewer", False),
    Route("GET", "/access", _access, "viewer", False),
    Route("GET", "/password", _password_form, "viewer", False),
    Route("POST", "/password", _password_change, "viewer", False),
    Route("POST", "/logout", _logout, "viewer", False),
    Route("GET", "/login", _login_form, "public", False),
    Route("GET", "/static/app.css", _stylesheet, "public", False),
    Route("POST", "/login", _login, "public", False),
]


class RateLimiter(object):
    """Token bucket per key, on the app clock. At most max_keys buckets: a new key first drops the buckets that have
    refilled (a full bucket is the same as none); if every bucket is still draining, the new key is refused."""

    def __init__(self, rate, burst, max_keys=None):
        self.rate, self.burst = float(rate), float(burst)
        self.max_keys = max_keys
        self.buckets = {}
        self.lock = threading.Lock()

    def _level(self, key, now):
        level, last = self.buckets.get(key, (self.burst, now))
        return min(self.burst, level + (now - last).total_seconds() * self.rate)

    def take(self, key, now):
        with self.lock:
            if self.max_keys is not None and key not in self.buckets and len(self.buckets) >= self.max_keys:
                for k in [k for k in self.buckets if self._level(k, now) >= self.burst]:
                    del self.buckets[k]
                if len(self.buckets) >= self.max_keys:
                    return max(1, int(1.0 / self.rate + 0.999))
            level = self._level(key, now)
            if level < 1.0:
                self.buckets[key] = (level, now)
                return max(1, int((1.0 - level) / self.rate + 0.999))
            self.buckets[key] = (level - 1.0, now)
            return 0


class App(object):
    def __init__(self, data_dir, clock=None, rate_per_s=20.0, burst=20.0, secure_cookies=True):
        self.data_dir = data_dir
        self.control = Control(data_dir)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.limiter = RateLimiter(rate_per_s, burst)
        self.login_limiter = RateLimiter(*LOGIN_RATE, max_keys=LOGIN_MAX_KEYS)
        self.access_host = None
        self.secure_cookies = secure_cookies

    def close(self):
        self.control.close()

    def cookie(self, name, value, max_age=None, clear=False):
        parts = ["%s=%s" % (name, value), "Path=/", "HttpOnly", "SameSite=Strict"]
        if self.secure_cookies:
            parts.append("Secure")
        if clear:
            parts.append("Max-Age=0")
        elif max_age is not None:
            parts.append("Max-Age=%d" % max_age)
        return "; ".join(parts)

    def login_limited(self, login, environ):
        """Every login or password attempt takes one token from the address's bucket, then (when the address may try)
        one from the login's bucket. Only a well-formed login gets a bucket: anything else can't name a viewer, so
        the caller refuses it without one (L1: the public form must not grow the table with arbitrary strings)."""
        now = self.clock()
        if self.login_limiter.take("addr:" + (environ.get("REMOTE_ADDR") or "?"), now):
            return True
        if not LOGIN_RE.match(login or ""):
            return False
        return bool(self.login_limiter.take("login:" + login, now))

    def __call__(self, environ, start_response):
        status, body, headers = self.handle(environ)
        if isinstance(body, Html):
            data = body.text.encode("utf-8")
            kind = getattr(body, "content_type", "text/html; charset=utf-8")
            headers = [("Content-Type", kind)] + HTML_HEADERS + headers
        else:
            data = json.dumps(body).encode("utf-8")
            headers = [("Content-Type", "application/json")] + headers
        headers = headers + [("Content-Length", str(len(data))), ("Cache-Control", "no-store")]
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
        html = route.auth in ("viewer", "public")
        if route.auth == "public":
            try:
                return self._result(route.handler(self, environ))
            except HTTPError as exc:
                return exc.status, Html(pages.page("Error", "<p>%s</p>" % pages.esc(exc))), exc.headers
        try:
            scope = auth.scope_for(environ, self.control, self.data_dir, route.auth, self.clock())
        except auth.AuthError as exc:
            if html:
                return self._result(redirect("/login"))
            headers = [("WWW-Authenticate", "Bearer")] if exc.status == 401 else []
            return exc.status, {"error": str(exc)}, headers
        try:
            now = self.clock()
            wait = self.limiter.take(scope.token["token_id"], now)
            if wait:
                return 429, {"error": "rate limited"}, [("Retry-After", str(wait))]
            if route.auth != "viewer":
                self.control.touch(scope.token["token_id"], now)
            return self._result(route.handler(self, scope, environ))
        except HTTPError as exc:
            if html:
                return exc.status, Html(pages.page("Error", "<p>%s</p>" % pages.esc(exc))), exc.headers
            return exc.status, {"error": str(exc)}, exc.headers
        finally:
            scope.close()

    @staticmethod
    def _result(result):
        if isinstance(result, Html):
            return result.status, result, result.headers
        return 200, result, []


def make_app(data_dir, clock=None, rate_per_s=20.0, burst=20.0, secure_cookies=True):
    return App(data_dir, clock=clock, rate_per_s=rate_per_s, burst=burst, secure_cookies=secure_cookies)
