#!/usr/bin/env bash
# Install a release on the server. Runs as root (through kb-deploy-entry.sh and sudo), reads a .tgz on stdin.
#   usage: kb-deploy <sha256 of the tarball>
# Checks the tarball, backs up, swaps the code in place, restarts the service, checks it is healthy,
# and puts the previous version back if it is not. Data folders (.index .cache .kb files) are never touched.
# The KB_* variables exist so the script can be tested without root; production uses the defaults.
set -euo pipefail

ROOT="${KB_ROOT:-/opt/kb}"
RUN_USER="${KB_USER:-kb}"
SERVICE="${KB_SERVICE:-kb}"
SYSTEMCTL="${KB_SYSTEMCTL:-systemctl}"
HEALTH_URL="${KB_HEALTH_URL:-http://127.0.0.1:8000}"
BACKUPS="${KB_BACKUP_DIR:-/var/backups/kb}"
WORK="${KB_WORK_DIR:-/var/tmp/kb-deploy}"
DATA_BACKUP="${KB_BACKUP_SCRIPT:-/usr/local/sbin/kb-backup.sh}"
MAX_BYTES="${KB_MAX_BYTES:-209715200}"   # 200 MB
CODE_PATHS=(config.py main.py core rag server web requirements.txt VERSION)
KEEP_CODE_BACKUPS=5

log() { printf '[deploy] %s\n' "$*"; }
die() { printf '[deploy] ERROR: %s\n' "$*" >&2; exit 1; }
sha256() { if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

expected="${1:-}"
[[ "$expected" =~ ^[0-9a-f]{64}$ ]] || die "expected the tarball's sha256 as the only argument"

mkdir -p "$WORK"
chmod 700 "$WORK"
mkdir "$WORK/lock.d" 2>/dev/null || die "another deploy is running (or crashed: remove $WORK/lock.d)"
trap 'rm -rf "$WORK/lock.d" "$WORK/release.tgz" "$WORK/release"' EXIT

# 1. Receive and verify
head -c $((MAX_BYTES + 1)) > "$WORK/release.tgz"
size=$(wc -c < "$WORK/release.tgz" | tr -d ' ')
[ "$size" -gt 0 ] || die "empty upload"
[ "$size" -le "$MAX_BYTES" ] || die "upload is larger than $MAX_BYTES bytes"
actual=$(sha256 "$WORK/release.tgz")
[ "$actual" = "$expected" ] || die "checksum mismatch (got $actual)"
log "received $size bytes, checksum ok"

# 2. Inspect before extracting: no absolute paths, no .., no links
tar -tzf "$WORK/release.tgz" > "$WORK/list.txt" || die "not a readable tar.gz"
if grep -qE '^/|(^|/)\.\.(/|$)' "$WORK/list.txt"; then die "tarball has an absolute or parent path"; fi
if tar -tvzf "$WORK/release.tgz" | grep -qE '^[lh]'; then die "tarball contains a link"; fi
rm -rf "$WORK/release" "$WORK/list.txt"
mkdir "$WORK/release"
tar -xzf "$WORK/release.tgz" -C "$WORK/release" --no-same-owner
for f in server/app.py core/vector_store.py config.py requirements.txt VERSION web/dist/index.html; do
  [ -f "$WORK/release/$f" ] || die "release is missing $f"
done
version=$(tr -d '\n' < "$WORK/release/VERSION")
log "release $version looks complete"

# 3. Back up: data (if a backup script is installed) and the code being replaced
ts="$(date +%Y%m%d-%H%M%S)-$$"   # pid: two deploys in the same second must not share a backup
mkdir -p "$BACKUPS"
chmod 700 "$BACKUPS"
if [ -x "$DATA_BACKUP" ]; then "$DATA_BACKUP"; log "data backed up"; fi
present=()
for p in "${CODE_PATHS[@]}"; do [ -e "$ROOT/$p" ] && present+=("$p"); done
if [ ${#present[@]} -gt 0 ]; then
  tar -czf "$BACKUPS/code-$ts.tgz" -C "$ROOT" "${present[@]}"
  log "previous code saved to $BACKUPS/code-$ts.tgz"
fi
n=0
while IFS= read -r f; do
  n=$((n + 1))
  if [ "$n" -gt "$KEEP_CODE_BACKUPS" ]; then rm -f "$f"; fi
done < <(ls -1t "$BACKUPS"/code-*.tgz 2>/dev/null || true)

# 4. Python environment, rebuilt only when the lock file changed (hash-checked install)
new_lock=$(sha256 "$WORK/release/requirements.txt")
old_lock=$(cat "$ROOT/.venv/.lock.sha" 2>/dev/null || true)
venv_swapped=0
if [ -z "${KB_SKIP_VENV:-}" ] && [ "$new_lock" != "$old_lock" ]; then
  log "requirements changed, building a new virtualenv"
  rm -rf "$ROOT/.venv.new"
  python3 -m venv "$ROOT/.venv.new"
  "$ROOT/.venv.new/bin/pip" install --require-hashes --no-cache-dir -q -r "$WORK/release/requirements.txt"
  echo "$new_lock" > "$ROOT/.venv.new/.lock.sha"
fi

rollback() {
  log "rolling back"
  if [ "$(id -u)" = 0 ]; then chown "root:$RUN_USER" "$ROOT" && chmod 750 "$ROOT"; fi
  if [ ${#present[@]} -gt 0 ]; then
    for p in "${CODE_PATHS[@]}"; do rm -rf "${ROOT:?}/$p"; done
    tar -xzf "$BACKUPS/code-$ts.tgz" -C "$ROOT"
  fi
  if [ "$venv_swapped" = 1 ]; then rm -rf "$ROOT/.venv"; mv "$ROOT/.venv.prev" "$ROOT/.venv"; fi
  "$SYSTEMCTL" restart "$SERVICE" || true
  die "release $version failed its health check and was rolled back"
}

# 5. Swap the code in, keep the data
# -rlt, not -a: -a would copy the staging folder's owner and mode onto $ROOT itself and lock the service user out.
rsync -rlt --delete \
  --exclude=/.venv --exclude=/.venv.new --exclude=/.venv.prev \
  --exclude=/.index --exclude=/.cache --exclude=/.kb --exclude=/files --exclude=/.env \
  "$WORK/release/" "$ROOT/"
if [ "$(id -u)" = 0 ]; then
  chown "root:$RUN_USER" "$ROOT" && chmod 750 "$ROOT"
  for p in "${CODE_PATHS[@]}"; do
    [ -e "$ROOT/$p" ] && chown -R "root:$RUN_USER" "$ROOT/$p" && chmod -R g+rX,g-w,o-rwx "$ROOT/$p"
  done
fi
if [ -d "$ROOT/.venv.new" ]; then
  [ -d "$ROOT/.venv" ] && mv "$ROOT/.venv" "$ROOT/.venv.prev"
  mv "$ROOT/.venv.new" "$ROOT/.venv"
  [ "$(id -u)" = 0 ] && chown -R "root:$RUN_USER" "$ROOT/.venv" && chmod -R g+rX,g-w,o-rwx "$ROOT/.venv"
  venv_swapped=1
fi

# 6. The service user must still be able to enter and read the app, then restart and check
if [ "$(id -u)" = 0 ] && command -v runuser >/dev/null; then
  if ! runuser -u "$RUN_USER" -- test -x "$ROOT" || ! runuser -u "$RUN_USER" -- test -r "$ROOT/server/app.py"; then
    log "$RUN_USER cannot read $ROOT"
    rollback
  fi
fi
"$SYSTEMCTL" restart "$SERVICE" || rollback
healthy=0
for _ in $(seq 1 30); do
  if [ -n "${KB_HEALTH_CMD:-}" ]; then
    if eval "$KB_HEALTH_CMD"; then healthy=1; break; fi
  elif curl -fsS -m 5 "$HEALTH_URL/" 2>/dev/null | grep -q 'name="kb-token"' &&
       [ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$HEALTH_URL/api/status")" = "401" ]; then
    healthy=1; break
  fi
  sleep 1
done
[ "$healthy" = 1 ] || rollback

rm -rf "$ROOT/.venv.prev"
log "release $version is live"
