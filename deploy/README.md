# Deploying to production

Releases are built and shipped by GitHub Actions. Three workflows in `.github/workflows/`:

| Workflow | Runs when | Does |
|---|---|---|
| `agent-ci.yaml` | every pull request and push to `main` | tests (Python 3.12 and 3.13), frontend build, `npm audit`, `pip-audit`, lock-file check, secret scan, CodeQL, shellcheck and actionlint, dependency review. The `ci-ok` job is the one to require in branch protection |
| `agent-deploy.yaml` | a `vX.Y.Z` tag is pushed | checks the tag is on `main` and CI passed on that commit, builds the tarball with an SBOM and signed provenance, then (after approval) installs it on the server, health-checks it, runs an outside smoke test, and publishes a GitHub release |
| `agent-rollback.yaml` | started by hand | reinstalls an earlier published release, after verifying its checksum and provenance |

Nothing deploys until a tag is pushed or the rollback is started by hand.

## How a deploy works

1. `deploy/build-release.sh` packs code only (no tests, docs, `.env`, or data) into `kb-vX.Y.Z.tgz` plus a `.sha256`.
2. The workflow streams the tarball over SSH to the server with its checksum as the only command.
3. The SSH key can run only `deploy/kb-deploy-entry.sh` (a forced command). That runs `deploy/kb-deploy.sh` through sudo, which checks the checksum, rejects absolute or `..` paths and links, backs up data and the old code, swaps the code in place (data folders are never touched), rebuilds the virtualenv only when `requirements.txt` changed (`pip --require-hashes`), restarts the service, and checks that the app answers.
4. If the restart or health check fails, the script puts the old code back and restarts, and the job fails.

The script's safety branches are covered by `tests/test_deploy_script.py` (bad checksum, traversal, links, missing files, oversize, concurrent deploys, rollback).

## One-time server setup

Assumes the layout this project already uses: code in `/opt/kb`, service user `kb`, unit `kb.service`, key in `/etc/kb/kb.env`, nginx in front.

```bash
# 1. The deploy user: no password, no shell access beyond the forced command
sudo useradd --system --create-home --shell /bin/sh kbdeploy
sudo install -m 755 deploy/kb-deploy.sh        /usr/local/sbin/kb-deploy
sudo install -m 755 deploy/kb-deploy-entry.sh  /usr/local/sbin/kb-deploy-entry
echo 'kbdeploy ALL=(root) NOPASSWD: /usr/local/sbin/kb-deploy' | sudo tee /etc/sudoers.d/kb-deploy
sudo chmod 440 /etc/sudoers.d/kb-deploy && sudo visudo -c

# 2. Packages the script needs
sudo apt-get install -y rsync python3-venv

# 3. The deploy key (generate it anywhere, keep the private half only in GitHub)
ssh-keygen -t ed25519 -N "" -C "github-actions-deploy" -f ./deploy_key
sudo install -d -m 700 -o kbdeploy -g kbdeploy /home/kbdeploy/.ssh
echo "restrict,command=\"/usr/local/sbin/kb-deploy-entry\" $(cat ./deploy_key.pub)" \
  | sudo tee /home/kbdeploy/.ssh/authorized_keys
sudo chown kbdeploy:kbdeploy /home/kbdeploy/.ssh/authorized_keys && sudo chmod 600 /home/kbdeploy/.ssh/authorized_keys

# 4. Make the unit match deploy/kb.service (proxy headers, hardening), then reload
sudo install -m 644 deploy/kb.service /etc/systemd/system/kb.service && sudo systemctl daemon-reload
```

Check that the SSH server accepts the key for a local user (this VM's `AuthenticationMethods publickey` is fine; check
`AllowUsers`/`AllowGroups` if you use them), and that the key can do nothing else:

```bash
ssh -i ./deploy_key kbdeploy@HOST "$(printf 'a%.0s' {1..64})" < /dev/null   # runs the script: "expected ... checksum mismatch"
ssh -i ./deploy_key kbdeploy@HOST id                                         # must print "bad request"
```

## One-time GitHub setup

1. **Environment** `production` (Settings > Environments): required reviewers, and "Deployment branches and tags" limited to tags matching `v*`.
2. On that environment, **secrets** (not variables: in a public repo the Actions logs are public and secrets are masked): `DEPLOY_HOST`, `DEPLOY_USER` (`kbdeploy`), `PROD_URL` (the public https URL). Optional **variable**: `SMOKE_EXPECT_STATUS` (default `401`, the login prompt).
3. Also on that environment, **secrets**: `DEPLOY_SSH_KEY` (contents of `deploy_key`), `DEPLOY_KNOWN_HOSTS` (output of `ssh-keyscan -t ed25519 HOST`; compare its fingerprint with the server's console before saving it).
4. Delete the local `deploy_key` copy once it is stored.
5. Branch protection on `main`: require pull requests and the `ci-ok` check.
6. Turn on code scanning and the dependency graph (CodeQL and dependency review need them; private repos need GitHub Advanced Security).
7. Organization-owned repo: add a free `GITLEAKS_LICENSE` secret (see gitleaks.io).

## Releasing

```bash
git checkout main && git pull
git tag v1.0.0 && git push origin v1.0.0     # starts agent-deploy; a reviewer approves the "production" step
```

## Rolling back

Actions > agent-rollback > Run workflow: give a previously published version and a reason. Code only: data is not changed.

If GitHub Actions is unavailable, on the server: `ls -t /var/backups/kb/code-*.tgz`, then stop the service, extract the chosen archive into `/opt/kb` (it holds exactly the code paths) and start the service. For data, restore a `kb-*.tgz` from the same folder.

## Known limits

- The deploy swaps code in place, so there is a short restart gap (seconds) per deploy.
- The runner connects to the server's SSH port from GitHub's address ranges. If you restrict port 22 by IP, deploys need a self-hosted runner or a bastion.
- The deploy key is a long-lived secret (but limited to this one forced command). Rotate it on a schedule.
- Backups live on the same server. Copy them elsewhere for real disaster recovery.


## Pre-deployment checks

Run before every release (CI runs them on each push, and `agent-deploy` runs them again on the tagged commit):

```bash
python3 deploy/predeploy_audit.py                    # 26 project-specific security checks, no network
python3 deploy/predeploy_audit.py --release v1.2.3   # adds tag, clean-tree and built-UI checks
uvx ruff@0.14.10 check .                             # lint: bugs, unused code, security rules (ruff.toml)
uvx bandit@1.8.6 -q -r core rag server config.py main.py deploy -ll
```

`predeploy_audit.py` guards what the security work in `docs/security/` fixed, so it cannot quietly come back:
no pickle outside the sandboxed loader, no `shell=True`/`eval`, no HTML injection in the UI, the middleware,
CSP, token and upload limits still present, prompt fencing, hash-locked dependencies, every GitHub Action pinned
by SHA, least-privilege workflow tokens, the deploy gates, the systemd sandbox flags, the deploy script's
checksum/rollback/permission logic, and no secrets, real IPs or state files in git. A line that must break a
rule can carry `# audit: allow <check-id> <reason>`. `tests/test_predeploy_audit.py` plants each kind of
regression and proves the audit catches it.
