"""Minimal, safe HTTP GET helper for public exchange REST endpoints."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from urllib.parse import urlparse

import requests

from .config import ALLOWED_HOSTS, HTTP_TIMEOUT, MAX_RESPONSE_BYTES

_local = threading.local()


class VenueError(Exception):
    state = "DISCONNECTED"


class RateLimited(VenueError):
    state = "RATE_LIMITED"


def _session() -> requests.Session:
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": "GoldDetector/0.1 (read-only public scanner)",
                          "Accept": "application/json"})
        _local.session = s
    return s


def get_json(url: str, params: dict | None = None, skip_digest: str | None = None):
    """GET and decode JSON. With skip_digest, returns (payload_or_None, digest): the payload
    is None when the body is byte-identical to the previous one, so callers can skip parsing.
    Without skip_digest, returns the payload only."""
    host = urlparse(url).hostname
    if host not in ALLOWED_HOSTS:
        raise VenueError(f"host not allowlisted: {host}")

    for attempt in range(2):
        try:
            r = _session().get(url, params=params, timeout=HTTP_TIMEOUT)  # TLS verify on
        except requests.RequestException as exc:
            raise VenueError(f"network error: {type(exc).__name__}") from exc

        if r.status_code == 429:
            reset = r.headers.get("X-RATE-LIMIT-RESET") or r.headers.get("X-Bapi-Limit-Reset-Timestamp")
            wait_s = 1.0
            try:
                v = float(reset)
                # Delta sends ms-until-reset; Bybit sends an absolute epoch-ms timestamp.
                wait_s = (v - time.time() * 1000) / 1000 if v > 1e12 else v / 1000
            except (TypeError, ValueError):
                pass
            if attempt == 0 and 0 < wait_s <= 2:
                time.sleep(wait_s)
                continue
            raise RateLimited(f"HTTP 429 rate limited (reset in ~{max(wait_s, 0):.0f}s)")
        if r.status_code == 403:
            raise VenueError("HTTP 403 forbidden - this server's region may be blocked by the venue")
        if r.status_code >= 400:
            raise VenueError(f"HTTP {r.status_code}")
        body = r.content
        if len(body) > MAX_RESPONSE_BYTES:
            raise VenueError("response too large")
        digest = None
        if skip_digest is not None:
            digest = hashlib.blake2b(body, digest_size=16).hexdigest()
            if digest == skip_digest:
                return None, digest
        try:
            payload = json.loads(body)
        except ValueError as exc:
            raise VenueError("non-JSON response") from exc
        return (payload, digest) if skip_digest is not None else payload
    raise VenueError("request failed")
