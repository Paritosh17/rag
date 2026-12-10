#!/bin/sh
# Forced command for the CI deploy key (see authorized_keys in deploy/README.md).
# The key can do nothing except this: the client sends a sha256, the tarball goes in on stdin,
# and the real work is done by kb-deploy under sudo.
set -eu
sha="${SSH_ORIGINAL_COMMAND:-}"
case "$sha" in
  ""|*[!0-9a-f]*) echo "bad request" >&2; exit 2 ;;
esac
[ "${#sha}" -eq 64 ] || { echo "bad request" >&2; exit 2; }
exec sudo -n /usr/local/sbin/kb-deploy "$sha"
