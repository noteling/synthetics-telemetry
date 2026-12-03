"""Request -> tenant scope. The tenant comes only from the bearer token (ingest, read) or the viewer's session
cookie (viewer), never from the URL, query or body. Route handlers receive a TenantScope.

A bearer route never looks at cookies and a viewer route never looks at the Authorization header, so a viewer
cookie cannot ingest or read the JSON twin, and a token cannot open the HTML pages (C2).
"""
from __future__ import annotations

from http.cookies import CookieError, SimpleCookie

from .store import TenantStore

SESSION_COOKIE = "tlm_session"
LOGIN_COOKIE = "tlm_login"


class AuthError(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status


class TenantScope(object):
    """Holds the only connection to one tenant's file for one request."""

    def __init__(self, store, token):
        self.store = store
        self.token = token

    @property
    def tenant_id(self):
        return self.store.tenant_id

    def close(self):
        self.store.close()


def bearer_token(environ):
    header = environ.get("HTTP_AUTHORIZATION", "")
    if not header.startswith("Bearer "):
        return None
    token = header[len("Bearer "):].strip()
    return token or None


def cookies(environ):
    jar = SimpleCookie()
    try:
        jar.load(environ.get("HTTP_COOKIE", ""))
    except CookieError:
        return {}
    return {key: morsel.value for key, morsel in jar.items()}


def viewer_scope(environ, control, data_dir, now):
    """The viewer's tenant from the session cookie; 401 without a live session."""
    session = control.session(cookies(environ).get(SESSION_COOKIE), now)
    if session is None:
        raise AuthError(401, "login required")
    try:
        store = TenantStore(data_dir, session["tenant_id"])
    except (LookupError, ValueError):
        raise AuthError(401, "login required")
    info = dict(session, token_id=session["session_id"], kind="viewer", label=session["login"])
    return TenantScope(store, info)


def scope_for(environ, control, data_dir, need, now=None):
    """need: 'ingest', 'read' (bearer) or 'viewer' (cookie). 401 = no valid credential, 403 = valid credential of
    the wrong type."""
    if need == "viewer":
        return viewer_scope(environ, control, data_dir, now)
    token = bearer_token(environ)
    if token is None:
        raise AuthError(401, "missing bearer token")
    info = control.lookup(token)
    if info is None:
        raise AuthError(401, "invalid or revoked token")
    if info["kind"] != need:
        raise AuthError(403, "token type not allowed here")
    try:
        store = TenantStore(data_dir, info["tenant_id"])
    except (LookupError, ValueError):
        raise AuthError(401, "invalid or revoked token")
    return TenantScope(store, info)
