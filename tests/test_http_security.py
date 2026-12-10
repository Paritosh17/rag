"""HTTP security checks (H1, M5, L5, L6). Starts the real app on a free port with a fake Gemini key.

Run: .venv/bin/python -m unittest tests.test_http_security -v
Nothing here reaches Gemini or changes files/ or .index/.
"""
import json
import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "test-token-123"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def call(port, method, path, headers=None, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


class Server:
    def __init__(self, **env):
        self.port = free_port()
        e = {**os.environ, "GEMINI_API_KEY": "fake-key", "KB_API_TOKEN": TOKEN, **env}
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "tests" / "_serve.py"), str(self.port)], env=e, cwd=ROOT)
        for _ in range(120):
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                return
            except OSError:
                time.sleep(0.25)
        raise RuntimeError("server did not start")

    def stop(self):
        self.proc.terminate()
        self.proc.wait(timeout=10)


class HttpSecurity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Server(KB_RATE_ASK_PER_MIN="3", KB_RATE_INDEX_PER_MIN="2", KB_DAILY_REQUEST_CAP="5")
        cls.p = cls.srv.port
        cls.ok = {"X-KB-Token": TOKEN}

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def test_01_no_token_is_rejected(self):
        for method, path in [("GET", "/api/status"), ("GET", "/api/documents"), ("GET", "/api/conversation"),
                             ("GET", "/api/settings"), ("POST", "/api/cache/clear"), ("POST", "/api/reindex"),
                             ("DELETE", "/api/documents/x.pdf"), ("GET", "/api/nope")]:
            status, _, _ = call(self.p, method, path)
            self.assertEqual(status, 401, f"{method} {path}")

    def test_02_wrong_token_is_rejected(self):
        status, _, _ = call(self.p, "GET", "/api/status", {"X-KB-Token": "nope"})
        self.assertEqual(status, 401)

    def test_03_valid_token_works(self):
        status, _, body = call(self.p, "GET", "/api/status", self.ok)
        self.assertEqual(status, 200)
        self.assertIn("kb_name", json.loads(body))

    def test_04_cross_origin_is_rejected_even_with_token(self):
        for origin in ("http://evil.example", "null", "http://127.0.0.1:1"):
            status, _, _ = call(self.p, "POST", "/api/cache/clear", {**self.ok, "Origin": origin})
            self.assertEqual(status, 403, origin)

    def test_05_same_origin_is_allowed(self):
        status, _, _ = call(self.p, "GET", "/api/status", {**self.ok, "Origin": f"http://127.0.0.1:{self.p}"})
        self.assertEqual(status, 200)

    def test_06_bad_host_is_rejected(self):
        status, _, _ = call(self.p, "GET", "/api/status", {**self.ok, "Host": "evil.example"})
        self.assertEqual(status, 421)
        status, _, _ = call(self.p, "GET", "/", {"Host": "rebind.example:8000"})
        self.assertEqual(status, 421)

    def test_07_docs_are_closed(self):
        for path in ("/api/docs", "/api/openapi.json"):
            status, _, _ = call(self.p, "GET", path, self.ok)
            self.assertEqual(status, 404, path)

    def test_08_page_carries_token_and_headers(self):
        status, headers, body = call(self.p, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(f'<meta name="kb-token" content="{TOKEN}">'.encode(), body)
        h = {k.lower(): v for k, v in headers.items()}
        self.assertIn("default-src 'self'", h["content-security-policy"])
        self.assertIn("font-src 'self' data:", h["content-security-policy"])  # the build inlines small fonts as data: URIs
        self.assertEqual(h["x-content-type-options"], "nosniff")
        self.assertEqual(h["referrer-policy"], "no-referrer")
        self.assertEqual(h["cache-control"], "no-store")

    def test_09_api_responses_have_headers(self):
        _, headers, _ = call(self.p, "GET", "/api/status", self.ok)
        self.assertEqual({k.lower(): v for k, v in headers.items()}["x-content-type-options"], "nosniff")

    def test_99_rate_limits(self):
        # Empty questions return an error event without calling Gemini, so they only exercise the limiter.
        body = json.dumps({"question": ""}).encode()
        hdr = {**self.ok, "Content-Type": "application/json"}
        codes = [call(self.p, "POST", "/api/ask", hdr, body)[0] for _ in range(5)]
        self.assertEqual(codes[:3], [200, 200, 200])
        self.assertEqual(codes[3], 429)
        status, headers, _ = call(self.p, "POST", "/api/ask", hdr, body)
        self.assertEqual(status, 429)
        self.assertIn("retry-after", {k.lower() for k in headers})


class BehindProxy(unittest.TestCase):
    def test_rate_limit_is_per_forwarded_client(self):
        """The reverse proxy sets X-Forwarded-For; the limit must count each real client separately."""
        srv = Server(KB_RATE_ASK_PER_MIN="2", KB_DAILY_REQUEST_CAP="100")
        try:
            body = json.dumps({"question": ""}).encode()
            hdr = {"X-KB-Token": TOKEN, "Content-Type": "application/json"}

            def ask(ip):
                return call(srv.port, "POST", "/api/ask", {**hdr, "X-Forwarded-For": ip}, body)[0]

            self.assertEqual([ask("203.0.113.5"), ask("203.0.113.5"), ask("203.0.113.5")], [200, 200, 429])
            self.assertEqual(ask("203.0.113.6"), 200)  # another client has its own allowance
        finally:
            srv.stop()


class DailyCap(unittest.TestCase):
    def test_daily_cap(self):
        srv = Server(KB_RATE_ASK_PER_MIN="100", KB_DAILY_REQUEST_CAP="3")
        try:
            hdr = {"X-KB-Token": TOKEN, "Content-Type": "application/json"}
            body = json.dumps({"question": ""}).encode()
            codes = [call(srv.port, "POST", "/api/ask", hdr, body)[0] for _ in range(5)]
            self.assertEqual(codes, [200, 200, 200, 429, 429])
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main()
