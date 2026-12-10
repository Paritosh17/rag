#!/usr/bin/env bash
# One-shot: set up GitHub for the CD pipeline, push the code, wait for CI, tag a release, and watch it deploy.
#
#   KEY_DIR=/path/to/dir ./deploy/ship-to-prod.sh [vX.Y.Z]
#
# First run: KEY_DIR must hold deploy_key and known_hosts (made when the server side was set up); it is deleted once the
# secrets are stored. Later runs find the secrets already stored and need no KEY_DIR.
# Run it as the GitHub account that owns the repo (gh auth login). DRY_RUN=1 only prints what it would do.
# Every step is safe to re-run.
set -euo pipefail

REPO="${REPO:-Paritosh17/rag}"
REMOTE="${REMOTE:-rag}"
TAG="${1:-v1.0.0}"
KEY_DIR="${KEY_DIR:-}"   # only needed the first time, while the secrets are not stored yet
DEPLOY_HOST_VALUE="${DEPLOY_HOST_VALUE:-40.121.36.4}"
DEPLOY_USER_VALUE="${DEPLOY_USER_VALUE:-kbdeploy}"
PROD_URL_VALUE="${PROD_URL_VALUE:-https://40-121-36-4.sslip.io}"
DRY="${DRY_RUN:-}"

cd "$(dirname "$0")/.."
step() { printf '\n== %s\n' "$*"; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
run()  { if [ -n "$DRY" ]; then printf '   [dry-run] %s\n' "$*"; else "$@"; fi; }
quiet() { if [ -n "$DRY" ]; then printf '   [dry-run] %s\n' "$*"; else "$@" >/dev/null; fi; }

[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "tag must look like v1.2.3"
command -v gh >/dev/null || die "gh is not installed"

step "1. GitHub login"
account=$(gh api user --jq .login) || die "gh is not logged in"
echo "   active account: $account"
[ "$account" = "${REPO%%/*}" ] || die "active account is $account but $REPO belongs to ${REPO%%/*}: run 'gh auth switch'"
gh api "repos/$REPO" --jq '.permissions.push' | grep -q true || die "$account cannot push to $REPO"
if ! gh auth status 2>/dev/null | awk -v a="$account" '$0 ~ a {f=1} f && /Token scopes/ {print; exit}' | grep -q workflow; then
  echo "   the token has no 'workflow' scope, which GitHub requires to push workflow files"
  run gh auth refresh -s workflow -h github.com    # opens the browser device login
fi

step "2. Environment 'production' (deploys only from v* tags)"
quiet gh api -X PUT "repos/$REPO/environments/production" \
  -F 'deployment_branch_policy[protected_branches]=false' -F 'deployment_branch_policy[custom_branch_policies]=true'
if ! gh api "repos/$REPO/environments/production/deployment-branch-policies" --jq '.branch_policies[].name' 2>/dev/null | grep -qx 'v\*'; then
  quiet gh api -X POST "repos/$REPO/environments/production/deployment-branch-policies" -f name='v*' -f type=tag
fi
echo "   a required reviewer approves each deploy: approve it at the run link below (Review deployments), or the watch will wait."

step "3. Environment secrets (values are never printed)"
have=$(gh secret list --env production --repo "$REPO" 2>/dev/null | awk '{print $1}' | sort | tr '\n' ' ')
if [[ "$have" == "DEPLOY_HOST DEPLOY_KNOWN_HOSTS DEPLOY_SSH_KEY DEPLOY_USER PROD_URL " ]]; then
  echo "   all five secrets are already stored, leaving them as they are"
  SKIP_SECRETS=1
fi
if [ -z "${SKIP_SECRETS:-}" ] && [ -z "$DRY" ]; then
  [ -f "$KEY_DIR/deploy_key" ] && [ -f "$KEY_DIR/known_hosts" ] || die "set KEY_DIR to the folder holding deploy_key and known_hosts"
fi
setsecret() { [ -n "${SKIP_SECRETS:-}" ] && return 0; run gh secret set "$1" --env production --repo "$REPO" --body "$2"; [ -n "$DRY" ] || echo "   set $1"; }
if [ -z "${SKIP_SECRETS:-}" ] && [ -z "$DRY" ]; then
  gh secret set DEPLOY_SSH_KEY     --env production --repo "$REPO" < "$KEY_DIR/deploy_key";  echo "   set DEPLOY_SSH_KEY"
  gh secret set DEPLOY_KNOWN_HOSTS --env production --repo "$REPO" < "$KEY_DIR/known_hosts"; echo "   set DEPLOY_KNOWN_HOSTS"
fi
setsecret DEPLOY_HOST "$DEPLOY_HOST_VALUE"
setsecret DEPLOY_USER "$DEPLOY_USER_VALUE"
setsecret PROD_URL    "$PROD_URL_VALUE"
if [ -z "${SKIP_SECRETS:-}" ] && [ -z "$DRY" ]; then
  gh secret list --env production --repo "$REPO" | awk '{print "   stored: " $1}'
  rm -rf "$KEY_DIR" && echo "   deleted the local key folder"
fi

step "4. Commit and push main"
git remote get-url "$REMOTE" >/dev/null 2>&1 || run git remote add "$REMOTE" "https://github.com/$REPO.git"
git add -A
if git diff --cached --name-only | grep -E '(^|/)(\.env|.*\.pem|id_[a-z0-9]+|deploy_key|guardrail-log\.md)$|(^|/)\.(index|kb|cache)/'; then
  die "sensitive-looking files are staged (listed above): unstage them first"
fi
if ! git diff --cached --quiet; then
  git diff --cached --stat | tail -3
  run git commit -q -F - <<'MSG'
Add CI/CD workflows, release and deploy scripts, and fix indexing permissions

- agent-ci, agent-deploy and agent-rollback GitHub Actions workflows
- deploy/: release builder, server-side deploy script with rollback, systemd unit, setup guide
- Fix: indexing built its scratch folder beside .index, which the service user cannot write to
- Tests for the deploy script and for indexing with a read-only app directory

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>
MSG
else
  echo "   nothing new to commit"
fi
sha=$(git rev-parse HEAD)
run git -c credential.helper= -c credential.helper='!gh auth git-credential' push -u "$REMOTE" main
[ -n "$DRY" ] || echo "   pushed $sha"

waitrun() {  # waitrun <workflow file> <git ref or sha filter args...>: follow the newest matching run, fail if it fails
  local wf="$1" id=""; shift
  for _ in $(seq 1 24); do
    id=$(gh run list --repo "$REPO" --workflow "$wf" "$@" --limit 1 --json databaseId --jq '.[0].databaseId // empty') || true
    [ -n "$id" ] && break; sleep 5
  done
  [ -n "$id" ] || die "no $wf run appeared"
  echo "   following run $id: https://github.com/$REPO/actions/runs/$id"
  gh run watch "$id" --repo "$REPO" --exit-status --interval 10 || {
    echo "--- failed steps:"; gh run view "$id" --repo "$REPO" --log-failed 2>&1 | tail -60
    die "$wf run $id failed"
  }
}

step "5. Wait for agent-ci on that commit"
if [ -z "$DRY" ]; then waitrun agent-ci.yaml --commit "$sha"; else echo "   [dry-run] wait for agent-ci"; fi

step "6. Tag $TAG and watch agent-deploy"
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  [ "$(git rev-list -n1 "$TAG")" = "$sha" ] || die "tag $TAG exists on another commit: pick a new version"
else
  run git tag -a "$TAG" -m "Release $TAG"
fi
run git -c credential.helper= -c credential.helper='!gh auth git-credential' push "$REMOTE" "$TAG"
if [ -z "$DRY" ]; then waitrun agent-deploy.yaml --branch "$TAG"; else echo "   [dry-run] wait for agent-deploy"; fi

step "7. Check the live site from here"
if [ -z "$DRY" ]; then
  code=$(curl -sS --max-time 20 -o /dev/null -w '%{http_code}' "$PROD_URL_VALUE") || die "could not reach $PROD_URL_VALUE"
  echo "   GET $PROD_URL_VALUE -> $code (401 = login prompt, certificate accepted without -k)"
  gh release view "$TAG" --repo "$REPO" --json tagName,url --jq '"   release: " + .url'
fi
echo
if [ -n "$DRY" ]; then echo "Dry run finished: nothing was changed (except staging files with git add)."; else echo "Done: $TAG is deployed."; fi
