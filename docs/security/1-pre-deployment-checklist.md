# Pre-deployment security checklist

Legend: `[x]` fixed and verified, `[~]` partly done (see the note), `[ ]` not done.
Not done: SBOM, Dependabot, branch protection, key restriction/rotation, secret manager, TLS (deployment tasks, not code).

Gate before anything leaves a laptop. Finding IDs (H1, M1, ...) refer to the security audit.
Do not deploy beyond `127.0.0.1` until every **Blocker** is checked.

## Blockers (fix in code)

- [x] **H1** Auth on every `/api/*` route (per-run token header or session cookie)  
  *done: per-run token in `server/security.py`; `tests/test_http_security.py`*
- [x] **H1** `Origin` check on all state-changing routes (POST, PUT, DELETE), including multipart upload  
  *done, same tests*
- [x] **H1** `Host` header allow-list (`TrustedHostMiddleware`) to stop DNS rebinding  
  *done, same tests (421 on bad Host)*
- [x] **H3** `pickle` removed from `core/vector_store.py` and `core/bm25_store.py` (use JSON / `numpy.savez`)  
  *done: JSON in `core/vector_store.py`, `core/bm25_store.py`; legacy files read through a no-globals unpickler and migrated; `tests/test_storage.py`*
- [x] **H3** `diskcache` pickle storage replaced, or cache entries signed/HMAC-checked  
  *done: `JSONDisk` in `core/cache.py`. diskcache CVE-2025-69872 (PYSEC-2026-2447) has no upstream fix; this removes its pickle path*
- [~] **M5** Per-client rate limit and a daily Gemini spend cap on `/api/ask`, uploads and reindex  
  *done, but in memory per process and keyed on client IP, so it resets on restart and sees only the proxy IP behind one*
- [x] **M6** `friendly_error` no longer returns raw `str(exc)`; details logged server-side only  
  *done: details go to the log; `tests/test_uploads.py`*

## Should fix before release

- [~] **H2** Retrieved text wrapped as untrusted data in the prompt; model told to ignore instructions inside it  
  *done: `<retrieved_context>` block, tag neutralizing, rule appended to the system prompt. A mitigation, not a guarantee; real model behaviour not tested*
- [x] **H2** Answers rendered without arbitrary links (allow-list `urlTransform`) and without images (`disallowedElements=['img']`) (**M3**)  
  *done in `web/src/pages/Ask.jsx`: links shown as text, images removed*
- [x] **M4** Upload read is streamed with a hard size cap (not `await f.read()` first)  
  *done (`server/app.py`), `tests/test_uploads.py`*
- [x] **M4** Page-count limit on PDFs; max files per request; duplicate file names rejected or versioned  
  *done: 1000 pages, 10 files, 100 MB per request; same-name replace keeps the old file in `.kb/removed` (the UI supports replacing)*
- [x] **L3** Chunk ids use sha256, not `md5[:12]`  
  *done: sha256 over source, index and text*
- [x] **L5** `/api/docs` and `/api/openapi.json` disabled in production  
  *done (`KB_ENABLE_DOCS=1` turns them on)*
- [x] **L6** CSP, `X-Content-Type-Options: nosniff`, `Referrer-Policy` set on SPA responses  
  *done, tested*

## Dependencies and supply chain

- [x] **M1** Python deps locked with hashes (`pip-compile --generate-hashes` or `uv lock`)  
  *done: `requirements.in` -> hash-locked `requirements.txt`; installs in a clean venv*
- [x] **M1** `pip install --require-hashes` used; no auto `pip install` fallback in `run.sh`  
  *done in `run.sh` and README*
- [x] **M2** `sentence-transformers` removed from `requirements.txt`; dead `reranker_model` config key removed  
  *done: torch and transformers no longer installed*
- [x] `google-genai` pinned to an exact reviewed version  
  *done: 3.8.0*
- [~] `pip-audit` run, no unaccepted findings  
  *run: only diskcache PYSEC-2026-2447, accepted and mitigated (see H3)*
- [x] `npm audit --omit=dev` run, no unaccepted findings  
  *run: 0 vulnerabilities*
- [x] Every package version in `web/package.json` confirmed to exist on the registry and match the lockfile `integrity`  
  *done: all 8 exist on the registry; lockfile: 156 entries, all registry URLs with integrity*
- [x] `run.sh` / CI use `npm ci` (not `npm install`), with `--ignore-scripts` unless a package needs install scripts  
  *done in `run.sh`; builds with `--ignore-scripts`*
- [ ] SBOM generated (e.g. `cyclonedx-py`, `npm sbom`) and stored with the release
- [ ] Dependabot or Renovate enabled

## Repo hygiene

- [x] **L1** Tracked `.pyc` files removed: `git rm --cached -r $(git ls-files '*.pyc')`  
  *done (staged removal, not committed)*
- [x] **L2** `.playwright-mcp/` added to `.gitignore`  
  *done*
- [~] `git log --all -p -- .env` returns nothing; secret scan (`gitleaks` or `trufflehog`) is clean across full history  
  *history checked, `.env` was never committed. `gitleaks` not run*
- [x] `.index/`, `.cache/`, `.kb/` confirmed untracked  
  *done*
- [ ] Branch protection on `main`; signed commits or required reviews

## Secrets and config

- [ ] Gemini key restricted (API scope, quota, budget alert) in Google AI Studio
- [ ] Production key differs from the developer key; stored in a secret manager, not a file in the image
- [ ] No `.env` baked into any container image or build artifact
- [~] Server binds to the intended interface only; TLS terminates in front of it  
  *done by `run.sh` (127.0.0.1); TLS is a deployment task*

## Testing

- [x] Cross-site test: a page on another origin cannot upload, delete, reindex or clear the cache  
  *done: forged Origin (and `null`) rejected; tested at the HTTP level, not from a real browser*
- [x] Request with a forged `Host` header is rejected  
  *done*
- [~] Upload tests: path traversal name, double extension, 0 byte file, over-limit file, malformed PDF, PDF bomb, duplicate name  
  *done except double extension and a real PDF bomb (only a page-count limit is tested)*
- [~] Prompt-injection test document does not change answer behaviour or produce an external link  
  *prompt structure tested only; no live injection test*
- [x] Tampered `.index/metadata.pkl` replacement no longer executes code (confirms H3 fix)  
  *done, with a negative control showing default diskcache does execute it*
- [x] Rate limit returns 429 under load, and the spend cap stops further Gemini calls  
  *done*
