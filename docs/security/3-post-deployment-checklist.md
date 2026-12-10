# Post-deployment security checklist

Verification and ongoing hygiene after release. Finding IDs refer to the security audit.

## First 24 hours

- [ ] Re-run the unauthenticated, wrong-`Origin` and wrong-`Host` probes against the live URL; all rejected (**H1**)
- [ ] External scan of the live host (`nmap`, TLS check such as `testssl.sh` or SSL Labs): only expected ports, no weak ciphers
- [ ] Confirm the app is not reachable on any unintended interface or port
- [ ] Confirm `/api/docs`, `/api/openapi.json` and any debug routes are closed (**L5**)
- [ ] Review the first day's logs for: 401/403 bursts, 413 or large uploads, repeated `/api/reindex`, stack traces
- [ ] Compare Gemini usage and cost to the baseline; alert thresholds confirmed working (**M5**)
- [ ] Confirm file ownership and permissions on `.index/`, `.cache/`, `.kb/`, `files/` (**H3**)
- [ ] Back up `.index/` and `files/`; test that a restore works

## Ongoing (weekly)

- [ ] `pip-audit` and `npm audit --omit=dev` against the deployed lockfiles (**M1**)
- [ ] Review and merge Dependabot or Renovate PRs; never auto-merge a major bump of `fastapi`, `pypdf`, `faiss-cpu`, `diskcache` or `google-genai`
- [ ] Image rescan (`trivy`, `grype`) for new CVEs in the deployed image
- [ ] Review the list of indexed documents: anything nobody recognises is treated as a poisoning attempt (**H2**)
- [ ] Spot check answers for external links or instruction-like text from documents (**H2, M3**)
- [ ] Check the Gemini spend trend and rate-limit hits

## Ongoing (monthly / quarterly)

- [ ] Rotate the Gemini API key; revoke the old one (**M6**)
- [ ] Review who has access to the secret manager, host, repo and Google AI Studio project
- [ ] Re-run the pre-deployment cross-site, upload-abuse and prompt-injection tests
- [ ] Restore test from backup
- [ ] Remove unused dependencies (confirm `sentence-transformers` has not returned) (**M2**)
- [ ] Re-run a full-history secret scan (`gitleaks`, `trufflehog`)
- [ ] Re-review this audit's open items; update severities if the deployment model changed (for example, from single-user to team use, where H1 and M5 become blockers)

## Monitoring and alerts to have in place

- [ ] Alert: Gemini spend above the daily threshold
- [ ] Alert: spike in 401/403/429 responses
- [ ] Alert: upload rejected for parse errors above normal (possible malformed-PDF probing)
- [ ] Alert: change to files in `.index/` or `.cache/` outside the indexing job window (**H3**)
- [ ] Alert: process crash loops or memory growth during indexing (**M4**)
- [ ] Logs retained for a set period and access to them restricted; no secrets or full document text logged

## Incident response

- [ ] Key suspected leaked: revoke in Google AI Studio, issue a new key, redeploy, review usage for the exposure window
- [ ] Suspected poisoned document: remove it (archived to `.kb/removed`), reindex, clear the cache, review the answers it influenced
- [ ] Suspected tampered index or cache: stop the service, restore from a known-good backup, find who or what had write access
- [ ] Suspected malicious dependency: freeze deploys, compare lockfile hashes to the last good release, rebuild from the last known-good tag
- [ ] Record each incident with the date, cause, fix and the checklist item that would have caught it

## Open risks to track after release

- [ ] Any item from the pre-deployment checklist accepted instead of fixed is recorded here with an owner and a review date:

| Finding | Reason accepted | Owner | Review date |
|---------|-----------------|-------|-------------|
|         |                 |       |             |
