# Security journey and final architecture

## 1. The journey: every phase and change

```mermaid
flowchart TD
    A["START: existing project<br/>CLI RAG: BM25 + FAISS + RRF fusion<br/>Gemini embeddings and answers<br/>rerank, memory, query cache<br/>plus FastAPI + React web UI"]
    A --> B["SECURITY AUDIT<br/>read-only review of code, deps, build"]

    subgraph FINDINGS["Findings"]
        direction LR
        H["High<br/>H1 no auth / CSRF / Host check<br/>H2 prompt injection<br/>H3 pickle deserialization"]
        M["Medium<br/>M1 unpinned deps<br/>M2 unused torch stack<br/>M3 markdown links<br/>M4 uploads<br/>M5 no rate limit<br/>M6 error leakage"]
        L["Low<br/>tracked .pyc, md5 chunk ids<br/>docs open, no security headers"]
    end
    B --> FINDINGS
    FINDINGS --> C["3 CHECKLISTS<br/>pre-deployment<br/>during-deployment<br/>post-deployment"]

    C --> P1
    subgraph FIX["PRE-DEPLOYMENT FIXES, in phases"]
        direction TB
        P1["Phase 1: HTTP layer<br/>per-run API token in the page<br/>Host and Origin checks<br/>rate limits and daily cap<br/>API docs off<br/>CSP and security headers"]
        P2["Phase 2: storage<br/>pickle replaced by JSON<br/>legacy files read by a no-code unpickler and migrated<br/>cache stores JSON only<br/>sha256 chunk ids"]
        P3["Phase 3: prompt and UI<br/>retrieved text fenced as data<br/>rule appended to system prompt<br/>links and images not rendered<br/>errors logged, not shown"]
        P4["Phase 4: uploads<br/>streamed read with size cap<br/>10 files and 100 MB per request<br/>1000-page limit<br/>replaced file archived, not lost"]
        P5["Phase 5: supply chain<br/>hash-locked requirements<br/>google-genai pinned<br/>torch stack removed<br/>run.sh no auto-install, npm ci<br/>pyc untracked, playwright ignored"]
        P1 --> P2 --> P3 --> P4 --> P5
    end

    P5 --> V1["VALIDATION<br/>31 tests: HTTP, storage, uploads<br/>negative control: stock diskcache runs a planted pickle<br/>npm audit 0 vulns<br/>pip-audit: only diskcache CVE, mitigated<br/>live smoke test with real Gemini"]

    V1 --> D1["DEPLOY TO AZURE VM<br/>access via az ssh<br/>non-root kb user, systemd hardening<br/>hash-locked install, key placed root-only<br/>32 tests on the VM"]
    D1 --> BUG["BUG FOUND by Playwright<br/>my CSP blocked inlined fonts<br/>fixed, test added, redeployed"]:::bad
    BUG --> OB["PUBLIC ACCESS, Option B<br/>nginx TLS on 443, self-signed cert<br/>IP allowlist<br/>proxy headers for real client IP"]
    OB --> CERT["CERT WARNING problem<br/>Azure DNS change was blocked"]:::bad
    CERT --> SSL["sslip.io hostname<br/>Let's Encrypt cert, auto-renew<br/>nginx basic auth, 2 logins<br/>rate limit 5 req/s, bare IP dropped<br/>port 80 only for challenge and redirect"]

    SSL --> CHK["CHECKLIST VERIFICATION<br/>during and post deployment items<br/>checked live"]
    CHK --> F1["Findings<br/>unexpected service from another user<br/>SSH open with password login<br/>no backups or alerts<br/>scanners already probing"]:::bad
    CHK --> GR["GUARDRAIL FLAGS logged<br/>public exposure<br/>homegrown auth<br/>data to Gemini"]:::bad
    F1 --> FX["FIXES<br/>SSH key-only, ufw firewall<br/>fail2ban ssh and nginx<br/>daily backups, restore-tested<br/>HSTS, 429 on rate limit"]
    GR --> OPEN
    FX --> OPEN["STILL OPEN<br/>confirm other services on the VM<br/>NSG still open to all<br/>SSO decision, Gemini data approval<br/>alerting, spend view, off-box backup<br/>nothing committed to git"]:::warn

    classDef bad fill:#fde2e2,stroke:#c0392b,color:#000
    classDef warn fill:#fff3cd,stroke:#b8860b,color:#000
```

## 2. Final architecture, with the layer each change added

```mermaid
flowchart LR
    U["Client browser"] -->|"HTTPS, TLS 1.2/1.3<br/>HSTS"| NSG["Azure NSG<br/>22, 80, 443 open to all<br/>STILL OPEN"]:::warn
    NSG --> UFW["ufw firewall<br/>22, 80, 443 only"]
    UFW --> NG["nginx<br/>Let's Encrypt cert<br/>basic auth, 2 logins<br/>5 req/s limit, 429<br/>bare IP dropped"]
    NG -->|"X-Forwarded-For"| APP

    subgraph VM["Ubuntu VM"]
        direction TB
        F2B["fail2ban<br/>ssh and nginx jails"]
        APP["FastAPI app, user kb<br/>API token, Host and Origin checks<br/>app rate limit, daily cap<br/>CSP, no docs"]
        APP --> RAG["RAG core<br/>BM25 + FAISS + RRF + rerank<br/>prompt fenced as data"]
        RAG --> DATA[("JSON index, JSON cache, files<br/>no pickle<br/>700 kb:kb")]
        DATA --> BK["daily backup<br/>14 kept, restore-tested"]
        KEY["Gemini key<br/>/etc/kb/kb.env, 640"]
        APP -.-> KEY
        STG["other services on a shared VM<br/>review ownership"]:::warn
    end

    RAG -->|"questions and passages"| GEM["Google Gemini API<br/>data leaves your organization"]:::warn
    CERTB["certbot timer<br/>auto-renew"] -.-> NG
    SSH["SSH: key-only via az ssh"] -.-> VM

    classDef warn fill:#fff3cd,stroke:#b8860b,color:#000
```
