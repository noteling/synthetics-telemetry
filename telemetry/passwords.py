"""Viewer password hashes. Each stored hash names its scheme, so both kinds verify on any host.

scrypt (n=2^14, r=8, p=1) wherever hashlib has it (the container's Python 3.12). Some Python builds lack
hashlib.scrypt (macOS /usr/bin/python3 3.9, linked to LibreSSL); there new hashes use PBKDF2-HMAC-SHA256.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

SCRYPT = dict(n=2 ** 14, r=8, p=1)
PBKDF2_ITERATIONS = 600000
DKLEN = 32
MIN_LENGTH = 12


def has_scrypt():
    return hasattr(hashlib, "scrypt")


def hash_password(password, scheme=None):
    if not isinstance(password, str) or not password:
        raise ValueError("password must be text")
    scheme = scheme or ("scrypt" if has_scrypt() else "pbkdf2_sha256")
    salt = secrets.token_bytes(16)
    raw = password.encode("utf-8")
    if scheme == "scrypt":
        dk = hashlib.scrypt(raw, salt=salt, dklen=DKLEN, **SCRYPT)
        return "scrypt$%d$%d$%d$%s$%s" % (SCRYPT["n"], SCRYPT["r"], SCRYPT["p"], salt.hex(), dk.hex())
    if scheme == "pbkdf2_sha256":
        dk = hashlib.pbkdf2_hmac("sha256", raw, salt, PBKDF2_ITERATIONS, DKLEN)
        return "pbkdf2_sha256$%d$%s$%s" % (PBKDF2_ITERATIONS, salt.hex(), dk.hex())
    raise ValueError("unknown password scheme")


def verify_password(password, stored):
    """True only when the password matches. An unknown scheme or a malformed hash is False, never an error."""
    if not isinstance(password, str) or not isinstance(stored, str):
        return False
    parts = stored.split("$")
    raw = password.encode("utf-8")
    try:
        if parts[0] == "scrypt" and len(parts) == 6 and has_scrypt():
            n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
            salt, want = bytes.fromhex(parts[4]), bytes.fromhex(parts[5])
            got = hashlib.scrypt(raw, salt=salt, n=n, r=r, p=p, dklen=len(want), maxmem=64 * 1024 * 1024)
        elif parts[0] == "pbkdf2_sha256" and len(parts) == 4:
            iterations, salt, want = int(parts[1]), bytes.fromhex(parts[2]), bytes.fromhex(parts[3])
            got = hashlib.pbkdf2_hmac("sha256", raw, salt, iterations, len(want))
        else:
            return False
    except (ValueError, OverflowError, MemoryError):
        return False
    return hmac.compare_digest(got, want)


def one_time_password():
    return secrets.token_urlsafe(15)


def check_new_password(password):
    if not isinstance(password, str) or len(password) < MIN_LENGTH:
        raise ValueError("a password needs at least %d characters" % MIN_LENGTH)
    if len(password) > 256:
        raise ValueError("a password has at most 256 characters")
