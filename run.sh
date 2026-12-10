#!/usr/bin/env bash
# Start the knowledge base web app on http://127.0.0.1:8000 (or $PORT).
# Uses the project's .venv; builds the web UI first when its sources changed.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  echo "No .venv found. Create it first: python3 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements.txt" >&2
  exit 1
fi
# Dependencies are never installed here: they come from the hash-locked requirements.txt, installed by hand.
if ! .venv/bin/python -c "import fastapi, uvicorn, multipart" 2>/dev/null; then
  echo "Missing Python packages. Install them: .venv/bin/pip install --require-hashes -r requirements.txt" >&2
  exit 1
fi

# npm ci installs exactly what package-lock.json says (and fails if it disagrees); install scripts are not run.
if [ ! -d web/node_modules ]; then
  (cd web && npm ci --ignore-scripts --no-audit --no-fund)
fi
if [ ! -f web/dist/index.html ] || [ -n "$(find web/src web/index.html web/public -newer web/dist/index.html -print -quit 2>/dev/null)" ]; then
  (cd web && npm run build)
fi

PORT="${PORT:-8000}"
echo "Knowledge base: http://127.0.0.1:${PORT}"
# Bound to localhost only. Every /api call needs the token the page is served with, and the Host and
# Origin headers are checked. To serve another hostname, set KB_ALLOWED_HOSTS (and put TLS in front).
exec .venv/bin/python -m uvicorn server.app:app --host 127.0.0.1 --port "${PORT}"
