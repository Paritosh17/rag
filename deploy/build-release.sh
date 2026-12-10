#!/usr/bin/env bash
# Build the release tarball that kb-deploy installs. Needs web/dist (run `npm run build` in web/ first).
#   usage: deploy/build-release.sh <version-tag> [git-sha]     -> dist/kb-<tag>.tgz and dist/kb-<tag>.tgz.sha256
# The tarball holds code only: no tests, docs, .git, .env, or data folders (.index .cache .kb files).
set -euo pipefail
cd "$(dirname "$0")/.."

tag="${1:?usage: build-release.sh <version-tag> [git-sha]}"
sha="${2:-$(git rev-parse HEAD 2>/dev/null || echo unknown)}"
[[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "tag must look like v1.2.3" >&2; exit 1; }
[ -f web/dist/index.html ] || { echo "web/dist is missing: build the UI first" >&2; exit 1; }

out="$(pwd)/dist"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
mkdir -p "$out" "$stage/web"

cp -R config.py main.py core rag server requirements.txt "$stage/"
cp -R web/dist "$stage/web/dist"
find "$stage" \( -name __pycache__ -o -name '*.pyc' -o -name .DS_Store \) -prune -exec rm -rf {} +
printf '%s (%s)\n' "$tag" "$sha" > "$stage/VERSION"

file="$out/kb-$tag.tgz"
export COPYFILE_DISABLE=1   # no macOS ._ files
if tar --version 2>/dev/null | grep -q GNU; then
  # Same input gives the same bytes: sorted names, fixed owner and time, no gzip timestamp.
  epoch="$(git log -1 --format=%ct 2>/dev/null || echo 0)"
  tar --sort=name --mtime="@$epoch" --owner=0 --group=0 --numeric-owner -cf - -C "$stage" . | gzip -n > "$file"
else
  tar -cf - -C "$stage" . | gzip -n > "$file"
fi

if command -v sha256sum >/dev/null; then digest=$(sha256sum "$file" | cut -d' ' -f1); else digest=$(shasum -a 256 "$file" | cut -d' ' -f1); fi
printf '%s  kb-%s.tgz\n' "$digest" "$tag" > "$file.sha256"
echo "built $file ($(wc -c < "$file" | tr -d ' ') bytes) sha256 $digest"
