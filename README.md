# Production RAG: Hybrid Retrieval with BM25 + FAISS

Ask questions about your own PDF and text files and get answers that cite the exact passages they came from.
Retrieval combines dense vector search (FAISS over Gemini embeddings) and sparse keyword search (BM25) with
Reciprocal Rank Fusion, then re-scores the candidates before the Gemini model writes the answer.

It ships in two forms that share the same retrieval code:

- **CLI** (`main.py`): interactive chat in the terminal.
- **Web app** (`server/` + `web/`): FastAPI backend and React UI with citations, document management and settings.

---

## How it works

```mermaid
flowchart TD
    D["PDF / TXT files"] --> P["Document processor<br/>sentence-aware chunks, 512 words, 64 overlap"]
    P --> V["FAISS store<br/>Gemini embeddings, 3072 dims"]
    P --> B["BM25 store<br/>keyword index"]
    Q["Question"] --> V
    Q --> B
    V --> R["Hybrid search<br/>Reciprocal Rank Fusion"]
    B --> R
    R --> K["Reranker<br/>cosine re-score with Gemini embeddings"]
    K --> L["Gemini model<br/>context + conversation memory + query cache"]
    L --> A["Answer with citations"]
```

1. **Dense search**: the question is embedded and the top candidates are taken from FAISS by cosine similarity.
2. **Sparse search**: BM25 scores passages by keyword overlap.
3. **Fusion**: both ranked lists are merged with `score(d) = sum(1 / (k + rank(d)))`, `k = 60`.
4. **Rerank** (optional): the fused candidates are re-scored by cosine similarity between the question and each passage embedding, and the best few go to the model.
5. **Answer**: the model is told to answer only from those passages and to cite them as `[1]`, `[2]`. The web UI turns each number into a link to the passage and highlights the supporting sentence.

---

## Features

- Hybrid retrieval (FAISS + BM25 + RRF) with an optional reranker
- Multi-turn conversation memory (last 6 exchanges by default)
- Disk-backed query cache (1 hour by default)
- Persistent index in `.index/`, reloaded on the next start
- CLI compare mode: answers with and without the reranker side by side
- Web app: citations with highlighted evidence, per-document passage view, upload / re-index / remove, editable settings, streamed answers

---

## Requirements

- Python 3.12 or newer (developed on 3.13, deployed on 3.12)
- Node.js and npm (web app only; the UI is built with Vite)
- A Gemini API key ([get one here](https://aistudio.google.com/app/apikey))

The questions and the passages used to answer them are sent to the Gemini API. Do not index documents you are not allowed to send to Google.

---

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.txt     # CLI and web app
echo "GEMINI_API_KEY=<your_api_key>" > .env                    # never commit this file
```

`requirements.txt` is generated and hash-locked. To change a dependency, edit `requirements.in` or
`requirements-server.in`, then run:

```bash
uv pip compile requirements.in requirements-server.in --generate-hashes --python-version 3.13 -o requirements.txt
```

Put PDF or `.txt` files in `files/` (one sample PDF is included).

---

## Run the web app

```bash
./run.sh            # http://127.0.0.1:8000   (PORT=9000 ./run.sh to change it)
```

`run.sh` installs the web dependencies with `npm ci`, builds the UI when its sources changed, and starts uvicorn bound to `127.0.0.1`.
It never installs Python packages for you: install them as shown above.

Pages: **Ask** (chat with citations), **Documents** (upload, re-index, remove, inspect passages), **Settings** (models, chunking, retrieval, prompt, cache).

For UI development run `npm run dev` in `web/`. The Vite dev server has no API token, so the API answers 401; use `./run.sh` for a working app.

### Web app security

The app has no user accounts. It is built for one trusted user on a local machine. If you expose it, put real authentication and TLS in front of it.

- Every `/api` call needs a per-run token that the server embeds in the page it serves, and the `Host` and `Origin` headers are checked.
- Requests are rate limited, with a daily cap. Uploads are limited by size, count and page count.
- Index and cache files are stored as JSON, not pickle, so loading them cannot run code. Indexes written by older versions are migrated on first load.
- Retrieved text is fenced as data in the prompt; links and images in answers are not rendered.
- Security headers (CSP, nosniff, no-referrer) are set; API docs are off by default.

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | required | Gemini API key (read from `.env`) |
| `KB_ALLOWED_HOSTS` | `127.0.0.1,localhost,::1` | Accepted `Host` values; add your hostname when serving elsewhere |
| `KB_API_TOKEN` | random per start | Fixed API token, for non-browser clients |
| `KB_RATE_ASK_PER_MIN` | `20` | Questions per minute per client |
| `KB_RATE_INDEX_PER_MIN` | `6` | Upload / re-index / settings changes per minute per client |
| `KB_DAILY_REQUEST_CAP` | `1000` | Rate-limited requests per day (counts requests, not Gemini spend) |
| `KB_ENABLE_DOCS` | off | Set to `1` to enable `/api/docs` |

Behind a reverse proxy on the same machine, start uvicorn with `--proxy-headers --forwarded-allow-ips 127.0.0.1` so rate limits see the real client address.

Audit notes and deployment checklists are in [`docs/security/`](docs/security/).

---

## Run the CLI

```bash
python main.py                          # index files/ and start chatting
python main.py doc1.pdf doc2.txt        # index specific files
python main.py --force-reindex          # ignore the existing index
python main.py --no-reranker            # disable the reranker
python main.py --compare                # compare reranker on/off for every question
```

| In-chat command | Description |
|---|---|
| `quit` / `exit` | Leave the CLI |
| `clear` | Clear conversation memory |
| `cache` | Show cache statistics |
| `compare <question>` | Answer with and without the reranker |
| `reranker on` / `reranker off` | Toggle the reranker |

---

## Configuration

Defaults live in `config.py`. The web app can override most of them in Settings (saved in `.kb/settings.json`).

| Parameter | Default | Description |
|---|---|---|
| `embedding_model` | `models/gemini-embedding-001` | Embedding model |
| `embedding_dim` | `3072` | Embedding dimensions |
| `chunk_size` | `512` | Words per passage |
| `chunk_overlap` | `64` | Words shared between passages |
| `top_k_dense` | `10` | FAISS candidates |
| `top_k_sparse` | `10` | BM25 candidates |
| `top_k_hybrid` | `10` | Kept after fusion |
| `top_k_final` | `5` | Sent to the model |
| `rrf_k` | `60` | RRF constant |
| `llm_model` | `gemini-3.8-flash` | Answer model |
| `max_tokens` | `1024` | Answer length limit |
| `memory_window` | `6` | Exchanges kept in memory |
| `cache_ttl` | `3600` | Cache lifetime in seconds |

Changing the embedding model, chunk size or overlap requires re-indexing.

---

## Project structure

```
.
├── core/                  # retrieval building blocks
│   ├── document_processor.py   # PDF/TXT loading and chunking
│   ├── embeddings.py           # Gemini embedding wrapper
│   ├── vector_store.py         # FAISS dense store
│   ├── bm25_store.py           # BM25 sparse store
│   ├── hybrid_search.py        # RRF fusion
│   ├── reranker.py             # cosine reranker
│   ├── cache.py                # JSON disk cache
│   ├── memory.py               # sliding-window conversation memory
│   └── safe_io.py              # JSON index files, safe legacy loading
├── rag/pipeline.py        # CLI pipeline and prompt building
├── server/                # web API
│   ├── app.py                  # FastAPI routes and static UI
│   ├── kb.py                   # knowledge base service (indexing jobs, ask, settings)
│   ├── security.py             # token, Host/Origin checks, rate limits, headers
│   ├── settings.py             # validated settings
│   └── evidence.py             # citations and evidence highlighting
├── web/                   # React UI (Vite)
├── tests/                 # unit, HTTP security and deploy-script tests
├── deploy/                # release builder, server-side deploy script, systemd unit, setup guide
├── .github/               # CI/CD workflows (agent-ci, agent-deploy, agent-rollback) and Dependabot
├── docs/security/         # audit checklists and deployment notes
├── files/                 # your documents
├── config.py  main.py  run.sh
└── requirements.in / requirements-server.in / requirements.txt
```

---

## Tests

```bash
python -m unittest discover -s tests -t .
```

The tests start the real app on a free port with a fake Gemini key and never call Gemini. They cover the HTTP security layer, storage safety (no code runs from index or cache files), upload limits and prompt fencing.
`tests/smoke_live.py` is a separate manual check that asks one real question, so it uses your key and bills a request.

---

## CI/CD

GitHub Actions in `.github/workflows/`:

- `agent-ci.yaml`: on every pull request and push to `main`. Tests on Python 3.12 and 3.13, frontend build, `npm audit`, `pip-audit`, lock-file check, secret scan, CodeQL, shellcheck/actionlint, ruff/bandit, and the project-specific pre-deployment audit (`deploy/predeploy_audit.py`). Require the `ci-ok` check in branch protection.
- `agent-deploy.yaml`: on a `vX.Y.Z` tag. Builds a release with an SBOM and signed provenance, then installs it on the server after approval, with a health check and automatic rollback.
- `agent-rollback.yaml`: started by hand to reinstall an earlier release.

Server and GitHub setup, the release steps and the limits are in [`deploy/README.md`](deploy/README.md). Nothing deploys until a tag is pushed.

---

## Limitations

- One shared conversation history for everyone using a running web app.
- Scanned PDFs without a text layer produce no passages (there is no OCR).
- Chunking is word-based, so passage size is approximate in model tokens.
- Prompt-injection protection is a mitigation, not a guarantee: only index documents you trust.
