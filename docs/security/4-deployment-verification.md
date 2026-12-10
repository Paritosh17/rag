# Deployment verification (example run)

Target: a single Ubuntu 24.04 VM behind nginx (hostname and IP omitted). Checked live over SSH and HTTPS.
`[x]` verified, `[~]` partly or with a caveat, `[ ]` not done / failed.

## During deployment checklist

### Build and artifact integrity
- [x] Deployed code matches the tested local code: 30 of 30 files byte-identical (sha256)
- [x] Hash-locked install on the VM; `pip check` clean; no torch/transformers
- [~] Built from a working tree, not a tagged commit (nothing is committed), so the release is not reproducible from git
- [ ] Artifact checksum recorded/signed, image scan (trivy/grype): not done (no container; bare VM)
- [x] No `.env`, `.git`, caches or `.pyc` shipped; no `.env` in `/opt/kb`
- [x] Runs as non-root `kb`; read-only filesystem except `.index .cache .kb files` (`ProtectSystem=strict`, `NoNewPrivileges`, `PrivateTmp`)

### Configuration at rollout
- [x] Gemini key in `/etc/kb/kb.env` (640 root:kb), not on a command line or in logs (0 `AIza` hits in app and nginx logs)
- [x] No-token API calls return 401 (also behind nginx login)
- [x] Host and Origin checks live (421 wrong Host, 403 foreign Origin)
- [x] TLS 1.2 and 1.3 only (1.0/1.1 refused); HTTP redirects to HTTPS
- [x] `/api/docs`, `/api/openapi.json` closed (401 without login, 404 with)
- [x] Upload limit enforced at nginx (110 MB) and in the app
- [x] Data dirs 700 `kb:kb`; no pickle files; JSON index and cache
- [x] Rate limit active in the app and in nginx (5 req/s per client); nginx limiter returned 521 x 503 to scanners
- [~] HSTS header not set
- [~] Daily request cap is 1000 requests per process: counts requests, not Gemini spend; resets on restart

### Smoke tests
- [x] Status OK with valid credentials; real question answered with citations through Gemini
- [x] Invalid uploads rejected, nothing written to `files/` (test suite on the VM: 32 of 32 pass)
- [~] Browser (Playwright) test of the final HTTPS URL with login not done by me; UI verified earlier via tunnel, final URL verified with curl
- [~] Token-by-token streaming through nginx not confirmed

### Stop-and-roll-back conditions
- [x] No unauthenticated route returns data
- [x] No secret in logs, responses or image
- [x] Index/cache files owned by `kb`, unchanged outside indexing
- [~] Check the VM for services this deployment did not create (the check found one that needed confirming with its owner)

## Post-deployment checklist

### First 24 hours
- [x] Unauthenticated, wrong-Origin, wrong-Host probes against the live URL all rejected
- [~] External port check: 22, 80, 443 open to the internet; 8000 closed. 22 and 80 are not needed for users (80 only for certificate renewal)
- [x] Docs/debug routes closed
- [x] Logs reviewed: 0 errors or tracebacks in the app log; nginx shows 494 x 401 and 521 x 503 from internet scanners (common probe paths such as `/database.sql`, `/xmlrpc.php`, `/.git/HEAD`), none succeeded
- [ ] Gemini usage and cost vs baseline: cannot be checked from here (needs Google AI Studio / billing)
- [x] File ownership and permissions correct (`/opt/kb` 750 root:kb, data dirs 700 kb:kb, key 600 root:root)
- [ ] Backup and restore test: no backup of `.index` / `files/` exists on the VM (a copy of the pre-migration index is only on the local Mac)
- [x] Certificate valid to 2027-03-09; `certbot renew --dry-run` succeeded; timer active
- [x] No pending security updates (`apt` shows 0)

### Monitoring and alerts
- [ ] No alerting of any kind (spend, 401/403/429 spikes, index file changes, crash loops). Logs are only on the VM

### Ongoing (not yet due)
- [ ] Weekly pip-audit / npm audit, Dependabot, image rescan
- [ ] Key rotation, access review, restore test, full-history secret scan

## Findings
The live findings from this run (shared-VM services, SSH exposure, missing backups and alerts, scanner traffic, guardrail flags) are kept out of the public repo. The generic lessons are in the checklists: restrict SSH, back up and restore-test, add alerting, and review what else runs on a shared host.

## Fixes applied 2026-12-10 (verified from outside and on the VM)
- [x] SSH: password login off (`/etc/ssh/sshd_config.d/00-hardening.conf`, key-only, no root login, MaxAuthTries 6). Password attempt now gets `Permission denied (publickey)`; key login re-tested after the change
- [x] Firewall: `ufw` active, default deny inbound, allow 22/80/443 only
- [x] fail2ban: `sshd` and `nginx-http-auth` jails (5 failures in 10 min = 1 h ban; the deployer's IP is exempt)
- [x] Backups: daily 02:30 UTC to `/var/backups/kb` (root-only, 14 kept); first backup taken and restore-tested (1 document, 3 passages)
- [x] HSTS (6 months, no preload) on the HTTPS site
- [x] nginx rate limit now answers 429 instead of 503 (80-request burst: 52 x 401, 28 x 429)
- [x] Full test suite on the VM: 32 of 32

Still open after this run: network-level restriction of SSH and HTTP(S), off-box backups, alerting, spend visibility, per-person logins or SSO, and approval for sending document text to the Gemini API.
