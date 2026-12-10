# During-deployment security checklist

Run these while the release is being rolled out. Stop and roll back on any failed **Stop** item.

## Before starting

- [ ] Pre-deployment checklist fully signed off (blockers all checked)
- [ ] Release built from a tagged commit; commit hash recorded
- [ ] Rollback plan ready: previous image or tag, plus a backup of `.index/`, `.kb/`, `files/`
- [ ] Change window announced; someone watching Gemini usage during the rollout

## Build and artifact integrity

- [ ] Build in a clean environment (fresh venv, `npm ci`), never reusing a developer's `.venv` or `node_modules`
- [ ] Python install used `--require-hashes`; build fails if any hash is missing
- [ ] Lockfiles unchanged by the build (`git diff --exit-code requirements*.txt web/package-lock.json`)
- [ ] Artifact checksum recorded (and signed if tooling allows)
- [ ] Image or bundle scanned (`trivy`, `grype`) with no unaccepted High/Critical results
- [ ] Image contains no `.env`, `.git`, `.index/`, `.cache/`, `.kb/`, `.playwright-mcp/` or `.pyc` files from the repo
- [ ] Runs as a non-root user with a read-only filesystem, except the data directories

## Configuration at rollout

- [ ] Secrets injected at runtime from the secret manager, not on the command line or in logs
- [ ] Auth token or session setup working (**H1**); `/api/status` without credentials returns 401/403 (**Stop** if 200)
- [ ] `Host` and `Origin` allow-lists set to the real production hostname
- [ ] TLS in place; HTTP redirects to HTTPS; HSTS set
- [ ] `/api/docs` and `/api/openapi.json` return 404 (**L5**)
- [ ] Upload size limit enforced at the reverse proxy as well as in the app
- [ ] Data directories mounted with permissions limited to the service user only (**H3**: nobody else can write `.index/` or `.cache/`)
- [ ] Rate limit and Gemini spend cap configured and active

## Smoke tests during rollout

- [ ] `/api/status` OK with valid credentials
- [ ] Ask one known question; answer cites a passage, no errors in logs
- [ ] Upload a small valid PDF; indexing job completes; removing it archives it
- [ ] Upload an invalid file; rejected with a clear message and nothing written to `files/`
- [ ] Request from a foreign `Origin` is rejected (**Stop** if it succeeds)
- [ ] Request with a wrong `Host` is rejected (**Stop** if it succeeds)
- [ ] Response headers present: CSP, `X-Content-Type-Options`, `Referrer-Policy` (**L6**)

## Watch during the first minutes

- [ ] Gemini request volume and cost in line with the baseline
- [ ] No spike in 4xx/5xx or in 401/403
- [ ] No stack traces or key material in logs or HTTP error bodies (**M6**)
- [ ] CPU and memory stable while indexing a PDF (**M4**)

## Stop and roll back if

- [ ] Any unauthenticated route returns data
- [ ] Any secret appears in logs, responses or the image
- [ ] Gemini spend rises abnormally without matching traffic
- [ ] Index or cache files unexpectedly modified or owned by another user
- [ ] Scan shows a new High/Critical vulnerability after the build
