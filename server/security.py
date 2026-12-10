"""HTTP hardening for the API: Host/Origin checks, an API token, rate limits and response headers.

The browser UI is served by the same app, so it receives the token in a <meta> tag of index.html.
A page on another origin cannot read that file, and the Host check stops DNS rebinding, so only
the real UI (or a client that was given the token) can call /api.
"""
from __future__ import annotations

import hmac
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Deque, Dict, Optional, Tuple
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

TOKEN_HEADER = "x-kb-token"  # noqa: S105  header name, not a secret
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


def _hostname(netloc: str) -> str:
    """Host without port: 'localhost:8000' -> 'localhost', '[::1]:8000' -> '::1'."""
    netloc = netloc.strip().lower()
    if netloc.startswith("["):
        return netloc[1:].split("]", 1)[0]
    return netloc.rsplit(":", 1)[0] if netloc.count(":") == 1 else netloc


class SlidingWindow:
    def __init__(self, limit: int, seconds: int) -> None:
        self.limit, self.seconds = limit, seconds
        self.hits: Dict[str, Deque[float]] = defaultdict(deque)

    def check(self, key: str, now: float) -> Optional[int]:
        """None if allowed (and recorded), else seconds until a slot frees up."""
        q = self.hits[key]
        while q and now - q[0] >= self.seconds:
            q.popleft()
        if len(q) >= self.limit:
            return max(1, int(self.seconds - (now - q[0])) + 1)
        q.append(now)
        return None


class Guard:
    def __init__(self) -> None:
        self.token = os.environ.get("KB_API_TOKEN") or secrets.token_urlsafe(32)
        hosts = os.environ.get("KB_ALLOWED_HOSTS", "127.0.0.1,localhost,::1")
        self.allowed_hosts = {h.strip().lower() for h in hosts.split(",") if h.strip()}
        self.ask = SlidingWindow(_int_env("KB_RATE_ASK_PER_MIN", 20), 60)
        self.heavy = SlidingWindow(_int_env("KB_RATE_INDEX_PER_MIN", 6), 60)
        self.daily_cap = _int_env("KB_DAILY_REQUEST_CAP", 1000)
        self._day: Tuple[str, int] = ("", 0)
        self._lock = threading.Lock()

    # --- checks, each returns an error message or None

    def check_host(self, request: Request) -> Optional[str]:
        host = request.headers.get("host", "")
        return None if _hostname(host) in self.allowed_hosts else "Unexpected Host header."

    def check_origin(self, request: Request) -> Optional[str]:
        origin = request.headers.get("origin")
        if origin is None:
            # Browsers always send Origin on cross-site POST/PUT/DELETE; its absence means a non-browser client,
            # which still needs the token.
            return None
        if origin == "null":
            return "Cross-origin requests are not allowed."
        if urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower():
            return "Cross-origin requests are not allowed."
        return None

    def check_token(self, request: Request) -> Optional[str]:
        supplied = request.headers.get(TOKEN_HEADER, "")
        return None if hmac.compare_digest(supplied.encode(), self.token.encode()) else "Missing or invalid API token."

    def bucket(self, request: Request) -> Optional[SlidingWindow]:
        path, method = request.url.path, request.method
        if path == "/api/ask":
            return self.ask
        if method in ("POST", "DELETE", "PUT") and (
            path in ("/api/documents", "/api/reindex", "/api/settings") or path.startswith("/api/documents/")
        ):
            return self.heavy
        return None

    def check_rate(self, request: Request) -> Optional[Tuple[int, str, int]]:
        """(status, message, retry_after) when the request must be refused."""
        window = self.bucket(request)
        if window is None:
            return None
        now = time.time()
        # Behind the local reverse proxy this is the real client: uvicorn (--proxy-headers, trusted only
        # from 127.0.0.1) replaces request.client with the address the proxy put in X-Forwarded-For.
        client = request.client.host if request.client else "unknown"
        with self._lock:
            wait = window.check(client, now)
            if wait is not None:
                return 429, "Too many requests. Wait a moment, then try again.", wait
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            day, count = self._day
            count = count + 1 if day == today else 1
            if count > self.daily_cap:
                return 429, "The daily request limit for this knowledge base was reached.", 3600
            self._day = (today, count)
        return None


guard = Guard()


def _refuse(status: int, message: str, retry_after: Optional[int] = None) -> JSONResponse:
    headers = dict(SECURITY_HEADERS)
    if retry_after:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse({"detail": {"message": message}}, status_code=status, headers=headers)


async def security_middleware(request: Request, call_next):
    err = guard.check_host(request)
    if err:
        return _refuse(421, err)
    is_api = request.url.path.startswith("/api/")
    if request.method not in SAFE_METHODS or is_api:
        err = guard.check_origin(request)
        if err:
            return _refuse(403, err)
    if is_api:
        err = guard.check_token(request)
        if err:
            return _refuse(401, err)
        refused = guard.check_rate(request)
        if refused:
            return _refuse(refused[0], refused[1], refused[2])
    response = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    return response
