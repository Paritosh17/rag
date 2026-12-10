"""Live smoke test: serves the built UI, reads the token from the page like the browser does, asks one real question, then again after a chat reset.

Uses the real GEMINI_API_KEY from .env (one question, a second answer comes from the cache). Run:
  .venv/bin/python tests/smoke_live.py
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tests.test_http_security import call, free_port  # noqa: E402

env = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "KB_API_TOKEN")}
port = free_port()
proc = subprocess.Popen([sys.executable, str(ROOT / "tests" / "_serve.py"), str(port)], env=env, cwd=ROOT)
try:
    for _ in range(120):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1)
            break
        except Exception:
            time.sleep(0.25)
    status, headers, body = call(port, "GET", "/")
    token = re.search(rb'name="kb-token" content="([^"]+)"', body).group(1).decode()
    print("page", status, "token length", len(token), "| script tag present:", b"<script" in body)
    h = {"X-KB-Token": token, "Content-Type": "application/json"}
    print("status", json.loads(call(port, "GET", "/api/status", h)[2])["passages"], "passages")
    q = json.dumps({"question": "What is machine learning?"}).encode()
    for attempt in (1, 2):
        if attempt == 2:
            call(port, "POST", "/api/conversation/reset", h)  # the cache key includes the chat history, so start clean
        events = [json.loads(l) for l in call(port, "POST", "/api/ask", h, q)[2].decode().splitlines() if l.strip()]
        done = [e for e in events if e["type"] == "done"]
        errs = [e for e in events if e["type"] == "error"]
        if errs:
            print("ask", attempt, "ERROR:", errs[0]["message"])
            break
        ex = done[0]["exchange"]
        print("ask", attempt, "| cached:", ex["cached"], "| cited:", ex["cited_count"], "| answer:", ex["answer"][:90].replace("\n", " "))
finally:
    proc.terminate()
    proc.wait(timeout=10)
