"""Optional password login with a signed session cookie (no browser pop-up).

Credentials come from GD_AUTH_B64 = base64("user:password") (written by the installer, so any
characters in the password are safe), or GD_BASIC_AUTH = "user:password" for local runs.
Sessions are HMAC-signed with GD_SESSION_SECRET and last SESSION_DAYS.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import secrets
import threading
import time

COOKIE = "gd_session"
SESSION_DAYS = 30
FAIL_WINDOW_S = 300
FAIL_LIMIT = 10


def _load_credentials() -> tuple[bytes, bytes] | None:
    raw = ""
    b64 = os.environ.get("GD_AUTH_B64", "").strip()
    if b64:
        try:
            raw = base64.b64decode(b64, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            raise SystemExit("GD_AUTH_B64 is not valid base64 of user:password")
    else:
        raw = os.environ.get("GD_BASIC_AUTH", "")
    if not raw:
        return None
    user, sep, password = raw.partition(":")
    if not sep or not user or not password:
        raise SystemExit("login must be user:password")
    return user.encode(), password.encode()


CREDS = _load_credentials()
ENABLED = CREDS is not None
_SECRET = (os.environ.get("GD_SESSION_SECRET", "").encode() or secrets.token_bytes(32))
# Changing the password logs everyone out: the password is part of the signing key.
_KEY = hashlib.sha256(_SECRET + b"|" + (b":".join(CREDS) if CREDS else b"")).digest()

_fails: dict[str, list[float]] = {}
_lock = threading.Lock()


def check_password(user: str, password: str) -> bool:
    if not CREDS:
        return True
    ok_u = hmac.compare_digest(user.encode(), CREDS[0])
    ok_p = hmac.compare_digest(password.encode(), CREDS[1])
    return ok_u and ok_p


def make_session() -> str:
    exp = str(int(time.time()) + SESSION_DAYS * 86400)
    sig = hmac.new(_KEY, exp.encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def valid_session(value: str | None) -> bool:
    if not ENABLED:
        return True
    if not value or "." not in value or len(value) > 200:
        return False
    exp, _, sig = value.partition(".")
    if not exp.isdigit() or int(exp) < time.time():
        return False
    good = hmac.new(_KEY, exp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, good)


def too_many_failures(client: str) -> bool:
    now = time.time()
    with _lock:
        recent = [t for t in _fails.get(client, []) if now - t < FAIL_WINDOW_S]
        _fails[client] = recent
        return len(recent) >= FAIL_LIMIT


def record_failure(client: str) -> None:
    with _lock:
        _fails.setdefault(client, []).append(time.time())
        if len(_fails) > 10000:  # bound memory
            _fails.clear()
