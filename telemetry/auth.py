"""Request -> tenant scope. The tenant comes only from the bearer token (S2 adds the viewer cookie).

Route handlers receive a TenantScope and never a tenant id from the URL, query or body.
"""
from __future__ import annotations

from .store import TenantStore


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


def scope_for(environ, control, data_dir, need):
    """need: 'ingest' or 'read'. 401 = no valid credential, 403 = valid credential of the wrong type."""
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
