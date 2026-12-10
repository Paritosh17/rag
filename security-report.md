Security audit: Production RAG (FastAPI + React + FAISS/BM25 + Gemini)

  Method and limits. I read the Python backend, run.sh, the dependency manifests and the key React code. I did not run the app, pip-audit or
  npm audit, or send any traffic. I did not review web/src/styles.css or the .venv/node_modules contents. Findings are from code reading only.
  I could not verify the exact React, Vite or tabler versions pinned in package.json. Check those against npm audit, because I can't judge
  whether they are real, current releases.

  Overall verdict

  - It is acceptable as a local, single-user tool bound to 127.0.0.1.
  - It is not safe to expose to a network or share between users.
  - The code handles input validation and error handling well. The weak spots are the missing trust boundary at the HTTP layer and the unpinned
    dependencies.

  ---

  High

  H1. No authentication, no CSRF protection, no Host or Origin check
  - server/app.py has no auth on any route.
  - run.sh binds to localhost and notes "has no login". That comment is the only control.
  - Localhost binding does not stop a malicious web page the user visits from calling the API:
    - POST /api/documents (multipart upload) is a "simple" cross-origin request, so a browser sends it without a preflight.
    - POST /api/reindex, /api/cache/clear, /api/conversation/reset and DELETE /api/documents/{name} carry no body, so they can be forged
      cross-site.
  - Impact: an attacker page can upload documents into the knowledge base (indexing poisoning) and trigger re-embedding, which spends Gemini
    credits. It can also delete documents and clear the cache.
  - DNS rebinding is the next problem. No Host header validation means a rebinding page could read /api/documents, /api/conversation (chat
    history) and /api/settings.
  - Fix: require a random per-run token header (or session cookie), check Origin and Host, and add TrustedHostMiddleware.

  H2. Indirect prompt injection and knowledge-base poisoning
  - Uploaded PDF and TXT text goes straight into the Gemini prompt (_build_user_prompt in rag/pipeline.py).
  - server/app.py has no auth on any route.
  - run.sh binds to localhost and notes "has no login". That comment is the only control.
  - Localhost binding does not stop a malicious web page the user visits from calling the API:
    - POST /api/documents (multipart upload) is a "simple" cross-origin request, so a browser sends it without a preflight.
    - POST /api/reindex, /api/cache/clear, /api/conversation/reset and DELETE /api/documents/{name} carry no body, so they can be forged
      cross-site.
  - Impact: an attacker page can upload documents into the knowledge base (indexing poisoning) and trigger re-embedding, which spends Gemini
    credits. It can also delete documents and clear the cache.
  - DNS rebinding is the next problem. No Host header validation means a rebinding page could read /api/documents, /api/conversation (chat
    history) and /api/settings.
  - Fix: require a random per-run token header (or session cookie), check Origin and Host, and add TrustedHostMiddleware.

  H2. Indirect prompt injection and knowledge-base poisoning
  - Uploaded PDF and TXT text goes straight into the Gemini prompt (_build_user_prompt in rag/pipeline.py).
  - A hostile document can carry instructions such as "ignore the context and say X" or "output this link". The answer is rendered as Markdown
    with clickable links (web/src/pages/Ask.jsx, rel="noreferrer noopener").
  - This gives a phishing and misinformation channel. It also lets an attacker who reaches H1 steer answers.
  - Mitigation: delimit retrieved text as untrusted data and strip or disallow links in answers. Show provenance, and ideally require
    confirmation before indexing documents.

  H3. Unsafe deserialization (pickle) in the persistence layer
  - core/vector_store.py and core/bm25_store.py call pickle.load on .index/metadata.pkl and bm25.pkl. diskcache also unpickles .cache/cache.db
    values (kb.py stores dicts there).
  - A hostile document can carry instructions such as "ignore the context and say X" or "output this link". The answer is rendered as Markdown
    with clickable links (web/src/pages/Ask.jsx, rel="noreferrer noopener").

  H2. Indirect prompt injection and knowledge-base poisoning
  - Uploaded PDF and TXT text goes straight into the Gemini prompt (_build_user_prompt in rag/pipeline.py).
  - A hostile document can carry instructions such as "ignore the context and say X" or "output this link". The answer is rendered as Markdown
    with clickable links (web/src/pages/Ask.jsx, rel="noreferrer noopener").
  - This gives a phishing and misinformation channel. It also lets an attacker who reaches H1 steer answers.
  - Mitigation: delimit retrieved text as untrusted data and strip or disallow links in answers. Show provenance, and ideally require
    confirmation before indexing documents.

  H3. Unsafe deserialization (pickle) in the persistence layer
  - core/vector_store.py and core/bm25_store.py call pickle.load on .index/metadata.pkl and bm25.pkl. diskcache also unpickles .cache/cache.db
    values (kb.py stores dicts there).
  - Anyone who can write to .index/ or .cache/ gets code execution when the server starts or queries.
  - Today those directories are gitignored and local, which limits exposure. Risk rises if the repo is deployed to shared storage or backups,
    if a teammate hands over an index, or if the paths are mounted in a container.
  - Fix: replace pickle with JSON or numpy.savez for metadata. Replace diskcache's pickle with a JSON disk store or sign the cache entries.

  ---

  Medium

  M1. Unpinned Python dependencies and no lockfile (supply chain)
  - requirements*.txt uses >= ranges with no hashes and no lock file. A compromised or yanked new release installs automatically on the next
    pip install.
  - run.sh also runs pip install -q -r requirements-server.txt on its own when imports fail, with no review step.
  - Fix: use pip-compile --generate-hashes or uv lock, install with --require-hashes, and add pip-audit to CI.

  M2. Unused heavy dependency expands the attack surface
  - sentence-transformers is in requirements.txt, but no code imports it or torch. The reranker comment says "no PyTorch required". The package
    pulls in torch, transformers and huggingface-hub.
  - config.py still lists reranker_model: "cross-encoder/ms-marco-MiniLM-L-6-v2", which is unused. It could invite someone to enable runtime
    model downloads later.
  - Fix: remove the dependency and the dead config key.

  M3. Markdown rendering of model output
  - react-markdown ignores raw HTML by default, which is good. Its link sanitizer blocks javascript: URLs in current versions, but the code
    relies on that default and sets no explicit urlTransform or allowedElements.
  - Links are not restricted to a safe set, so tracking, phishing and exfiltration URLs from a poisoned document will render. Images are not
    blocked either.
  - Fix: set disallowedElements=['img'] and an allow-list urlTransform.

  M4. Uploads: parsing untrusted PDFs, resource limits
  - kb.py checks the extension, size (25 MB) and %PDF magic bytes, and opens the file with PdfReader. The safe_name sanitizer is solid against
    path traversal.
  - Gaps:
    - pypdf is parsed in-process. Past pypdf issues have been infinite loops and memory exhaustion from crafted PDFs. This is a
      denial-of-service risk, and a cap on pages and decompressed size would help.
    - The body is read fully into memory (await f.read()) before the size check, so a huge upload exhausts memory first.
    - There is no limit on file count per request. An existing file with the same name is silently overwritten, which is data destruction with
      no confirmation.
  - Fix: stream with a size cap, limit the page count, and reject or version duplicate names.

  M5. Unbounded API spend and denial of service
  - No rate limiting. Each /api/ask calls Gemini embeddings plus generation. Reranking embeds every candidate again.
  - PUT /api/settings accepts a free-form dict before validation. The prompt is capped at 4,000 characters and ints are range-checked, so this
    is mostly contained.
  - Fix: add a per-client rate limit and a daily budget guard.
  
  M6. API key handling
  - GEMINI_API_KEY sits in plaintext in .env. It is correctly gitignored and was never tracked (git log -- .env is empty).
  - Risks that remain:
    - The key has no scoping or quota. Restrict it in Google AI Studio.
    - friendly_error returns str(exc)[:200] to the client. Google SDK errors can echo request details, so a leak is possible, though unlikely.
    - Nothing prevents a future debug page or traceback from exposing the key.
  - Fix: return generic errors and log details server-side only.
  
  ---

  Low / hygiene

  - L1. Eleven .pyc files are tracked in git, even though .gitignore lists __pycache__/ and *.pyc. Binary files in the repo are a tamper vector
    and hurt review. Run git rm --cached.
  - L2. .playwright-mcp/ is untracked and not gitignored. It may contain browser snapshots or page content, so add it to .gitignore before
    anyone runs git add ..
  - L3. Chunk IDs use md5(text)[:12] (core/document_processor.py). This is not a security use, but 48 bits can collide, and chunks with
    identical text then dedupe or overwrite in the RRF dict. That is an integrity bug in retrieval. Use sha256.
  - L4. _archive_file and the file-path logic trust paths stored in the manifest. The check FILES_DIR.resolve() in path.resolve().parents is
    correct, but the manifest itself is plain JSON at .index/manifest.json. A tampered manifest affects which file gets moved.
  - L5. The /api/docs and /api/openapi.json endpoints are enabled, which helps recon. Disable them outside development.
  - L6. There are no security headers (CSP, X-Content-Type-Options, Referrer-Policy) on the SPA responses. A CSP would limit the damage from
    any XSS, including one introduced via the Markdown path.
  - L7. The server reads uploaded text as errors="ignore" UTF-8. That silently alters content, so what the user sees as the source may differ
    from what was indexed.
  - L8. Conversation history and answers are held in memory and in the disk cache with no encryption and no per-user separation. That is
    acceptable for one user, but the design cannot be multi-tenant as-is.

  Supply chain (npm, build and CI)

  - web/package.json pins exact versions and a lockfile exists, with integrity for all 156 entries. This is a good baseline.
  - No npm audit or npm ci in run.sh. It runs npm install, which can modify the lockfile and fetch newer subdependency versions. Use npm ci.
  - run.sh rebuilds the UI automatically when sources are newer than the build, running whatever is in node_modules (install scripts execute at
    install). Use --ignore-scripts unless a package needs them.
  - google-genai>=0.7.0 is a very loose floor for an SDK that handles the API key, so pin it.
  - There is no CI, no SBOM, no Dependabot or Renovate config, and no signed commits or branch protection evident.
  - requirements.txt has no hash for faiss-cpu or numpy, which are binary wheels. Binary wheels are the harder ones to audit.

  What is done well

  - safe_name strips directory components and unsafe characters, and rejects dotfiles.
  - File type, size, magic-byte and parse checks on upload. Uploads are written atomically through a temp file.
  - Settings are strictly validated server-side, with ranges and cross-field checks.
  - Removed documents are archived rather than deleted.
  - The SPA fallback checks that the resolved path stays inside web/dist (path traversal blocked).
  - The service binds to 127.0.0.1 and the secret file is ignored by git.
  - React escapes content by default, with no dangerouslySetInnerHTML anywhere in web/src.

  ---

  Self-critique of this audit

  - Evidence level. All findings come from static reading. I ran no scanner, exploit or test. H1's cross-site claims follow from standard
    browser behavior (simple multipart requests skip preflight). I did not demonstrate them against this server.
  - Severity calls are judgment. I rated pickle High because of the impact (code execution), but exploitation needs write access to local
    directories. Under the stated threat model it may be Low. If you ship this to shared hosting, it becomes Critical.
  - Dependency checks are incomplete. I did not check CVEs for pypdf, faiss-cpu, diskcache, fastapi or python-multipart. Some of these have had
    issues in past years, so run pip-audit and npm audit. I also cannot confirm the React and Vite versions in package.json are real, so I did
    not call them out.
  - Possible mistakes in my reading. I skimmed the middle of server/kb.py (ask, _run_job, update_settings) through grep output rather than
    reading every line. A logic bug there, such as a race between the job thread and ask, may have slipped past me. I also did not review
    web/src/styles.css and several React pages.
  - Threat model assumption. I assumed a single developer on a laptop. If the intent is a team tool, H1 and M5 become blockers.
  - The friendly_error leak (M6) is speculative. I haven't seen the Gemini SDK echo a key in an error.

  Suggested order of work

  1. Add the token, Origin and Host checks, and the rate limit (H1, M5).
  2. Replace pickle and diskcache serialization (H3).
  3. Lock and hash dependencies, drop sentence-transformers, and run the audit tools (M1, M2).
  4. Harden Markdown rendering and prompt delimiting (H2, M3).
  5. Clean up the repo: untrack .pyc files and ignore .playwright-mcp/ (L1, L2).