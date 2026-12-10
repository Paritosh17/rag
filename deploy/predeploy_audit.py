#!/usr/bin/env python3
"""Pre-deployment security audit for this project (standard library only, no network).

Unlike a generic scanner, every check here guards a promise this app makes: the hardening done in the
audit (docs/security/) must not quietly regress. Run it from the repo root:

    python3 deploy/predeploy_audit.py                 # all checks
    python3 deploy/predeploy_audit.py --release v1.2.3  # also checks the release tag (used by agent-deploy)
    python3 deploy/predeploy_audit.py --json          # machine-readable

Exit code 0 = every check passed, 1 = at least one failed. A line that really must break a rule can carry
`# audit: allow <check-id> <reason>` and is then skipped by that check.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY_DIRS = ["core", "rag", "server"]
PY_FILES = ["config.py", "main.py"]
RESULTS: list[dict] = []


def rel(p: Path) -> str:
    return str(p.relative_to(ROOT))


def py_sources() -> list[Path]:
    out = [ROOT / f for f in PY_FILES if (ROOT / f).exists()]
    for d in PY_DIRS:
        out += sorted((ROOT / d).rglob("*.py"))
    return out


def text(path: str) -> str:
    p = ROOT / path
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


def tracked_files() -> list[str]:
    try:
        r = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
        return [x for x in r.stdout.splitlines() if x]
    except (OSError, subprocess.CalledProcessError):
        return [rel(p) for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts and "node_modules" not in p.parts]


def check(check_id: str, title: str):
    """Register a check. The function returns a list of problem strings (empty = pass)."""
    def deco(fn):
        try:
            problems = fn()
        except Exception as exc:  # a crashing check must fail loudly, never pass silently
            problems = [f"check crashed: {type(exc).__name__}: {exc}"]
        RESULTS.append({"id": check_id, "title": title, "problems": problems})
        return fn
    return deco


def grep_lines(files: list[Path], pattern: str, check_id: str) -> list[str]:
    rx = re.compile(pattern)
    hits = []
    for f in files:
        for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if rx.search(line) and f"audit: allow {check_id}" not in line:
                hits.append(f"{rel(f)}:{n}: {line.strip()[:100]}")
    return hits


# ---------------------------------------------------------------- code: dangerous constructs

@check("A01", "No pickle outside the sandboxed legacy loader (core/safe_io.py)")
def _():
    others = [f for f in py_sources() if rel(f) != "core/safe_io.py"]
    return grep_lines(others, r"^\s*(import pickle|from pickle import)|pickle\.loads?\(|joblib\.load|marshal\.loads?", "A01")


@check("A02", "safe_io's unpickler refuses every global")
def _():
    src = text("core/safe_io.py")
    if "find_class" not in src:
        return ["core/safe_io.py has no find_class override: legacy pickles could run code"]
    block = src.split("def find_class", 1)[1].split("\n    def ", 1)[0]
    return [] if "raise" in block else ["find_class does not raise: it would allow globals"]


@check("A03", "No shell=True, eval, exec or os.system in application code")
def _():
    return grep_lines(py_sources(), r"shell\s*=\s*True|(?<![\w.])eval\(|(?<![\w.])exec\(|os\.system\(|os\.popen\(", "A03")


@check("A04", "No unsafe YAML / XML / archive extraction in application code")
def _():
    return grep_lines(py_sources(), r"yaml\.load\(|yaml\.unsafe_load|\.extractall\(|xml\.etree|xml\.dom\.minidom", "A04")


@check("A05", "No TLS verification switched off, no debug mode, no wildcard CORS")
def _():
    return grep_lines(py_sources(), r"verify\s*=\s*False|debug\s*=\s*True|allow_origins\s*=\s*\[\s*[\"']\*|CERT_NONE|reload\s*=\s*True", "A05")


@check("A06", "No hard-coded secrets or key-shaped strings in tracked files")
def _():
    rx = re.compile(r"AIza[0-9A-Za-z_\-]{30,}|-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----|ghp_[0-9A-Za-z]{30,}|github_pat_[0-9A-Za-z_]{30,}|AKIA[0-9A-Z]{16}|xox[baprs]-[0-9A-Za-z-]{10,}")
    hits = []
    for f in tracked_files():
        p = ROOT / f
        if not p.is_file() or p.stat().st_size > 2_000_000 or f.endswith((".png", ".pdf", ".woff2", ".ico")):
            continue
        if f in ("deploy/predeploy_audit.py", ".gitleaks.toml"):
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if rx.search(line):
                hits.append(f"{f}:{n}: secret-shaped string")
    return hits


@check("A07", "No .env, key, index, cache or runtime-state file is tracked by git")
def _():
    bad = re.compile(r"(^|/)(\.env(\..*)?|.*\.pem|.*\.key|id_(rsa|ed25519|ecdsa)|deploy_key|guardrail-log\.md|kb\.htpasswd)$|(^|/)\.(index|kb|cache)/")
    return [f for f in tracked_files() if bad.search(f) and f != ".env.example"]


# ---------------------------------------------------------------- web app guarantees

@check("B01", "The API security middleware is registered, and docs are off unless KB_ENABLE_DOCS=1")
def _():
    src = text("server/app.py")
    out = []
    if 'app.middleware("http")(security_middleware)' not in src:
        out.append("security_middleware is not registered in server/app.py")
    if not re.search(r'docs_url="/api/docs" if _docs else None', src):
        out.append("API docs are no longer disabled by default")
    return out


@check("B02", "The security middleware still enforces Host, Origin, token and rate limits")
def _():
    src = text("server/security.py")
    needs = {"421": "bad Host", "403": "foreign Origin", "401": "missing token", "429": "rate limit", "compare_digest": "constant-time token compare"}
    return [f"server/security.py no longer has {what} ({needle})" for needle, what in needs.items() if needle not in src]


@check("B03", "Security headers: CSP without unsafe-eval, nosniff, no-referrer, frame blocking")
def _():
    src = text("server/security.py")
    out = [f"missing header: {h}" for h in ("Content-Security-Policy", "X-Content-Type-Options", "Referrer-Policy") if h not in src]
    if "frame-ancestors" not in src and "X-Frame-Options" not in src:
        out.append("no clickjacking protection (frame-ancestors or X-Frame-Options)")
    csp = re.search(r'CSP\s*=\s*\(?(.*?)\n\n', src, re.S)
    if csp and ("unsafe-eval" in csp.group(1) or "script-src" in csp.group(1) and "unsafe-inline" in csp.group(1).split("script-src", 1)[1].split(";", 1)[0]):
        out.append("CSP allows unsafe-eval or inline scripts")
    return out


@check("B04", "The API token is embedded in the served page and sent by the UI")
def _():
    out = []
    if 'name="kb-token"' not in text("server/app.py"):
        out.append("server/app.py no longer injects the kb-token meta tag")
    if "X-KB-Token" not in text("web/src/api.js"):
        out.append("web/src/api.js no longer sends X-KB-Token")
    return out


@check("B05", "Upload limits exist and are enforced while streaming")
def _():
    src = text("server/kb.py") + text("server/app.py")
    return [f"{c} not found" for c in ("MAX_UPLOAD_BYTES", "MAX_UPLOAD_TOTAL_BYTES", "MAX_FILES_PER_UPLOAD", "MAX_PDF_PAGES") if c not in src]


@check("B06", "Retrieved text stays fenced as data in the prompt")
def _():
    src = text("rag/pipeline.py") + text("server/kb.py")
    return [f"{c} missing from the prompt code" for c in ("UNTRUSTED_RULE", "<retrieved_context>", "_neutralize") if c not in src]


@check("B07", "The UI cannot inject HTML or run strings as code")
def _():
    files = [p for p in (ROOT / "web" / "src").rglob("*") if p.suffix in (".js", ".jsx")]
    return grep_lines(files, r"dangerouslySetInnerHTML|\.innerHTML\s*=|insertAdjacentHTML|document\.write\(|(?<![\w.])eval\(|new Function\(|rehype-raw|allowDangerousHtml", "B07")


@check("B08", "Gemini API keys are never sent to the browser or logged")
def _():
    src = [f for f in py_sources() if "server" in f.parts]
    out = grep_lines(src, r"(print|log\w*\.\w+)\(.*(api_key|GEMINI_API_KEY)", "B08")
    out += grep_lines([p for p in (ROOT / "web" / "src").rglob("*") if p.suffix in (".js", ".jsx")], r"GEMINI_API_KEY|api_key", "B08")
    return out


# ---------------------------------------------------------------- supply chain

@check("C01", "Python dependencies are hash-locked and the lock covers every .in file")
def _():
    lock = text("requirements.txt")
    out = []
    names = [m.group(1).lower().replace("_", "-") for m in re.finditer(r"^([A-Za-z0-9_.\-]+)==", lock, re.M)]
    hashes = len(re.findall(r"--hash=sha256:", lock))
    if len(names) < 10 or hashes < len(names):
        out.append(f"requirements.txt looks incomplete: {len(names)} pins, {hashes} hashes")
    for src in ("requirements.in", "requirements-server.in"):
        for line in text(src).splitlines():
            req = re.split(r"[<>=!~\[; ]", line.strip(), maxsplit=1)[0].lower().replace("_", "-")
            if req and not req.startswith(("#", "-")) and req not in names:
                out.append(f"{src}: '{req}' is not in requirements.txt: recompile the lock")
    if "--index-url" in lock or "--extra-index-url" in lock or "git+" in lock or "http://" in lock:
        out.append("requirements.txt uses a custom index, git source or plain http")
    return out


@check("C02", "Install commands require hashes and never run package scripts")
def _():
    files = [ROOT / "run.sh", *sorted((ROOT / ".github").rglob("*.y*ml")), *sorted((ROOT / "deploy").glob("*.sh"))]
    out = []
    for f in files:
        if not f.exists():
            continue
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if "audit: allow C02" in line or line.lstrip().startswith("#"):
                continue
            if re.search(r"pip install", line) and "--require-hashes" not in line and "-r " not in line and "pip install --upgrade pip" not in line:
                out.append(f"{rel(f)}:{n}: pip install without --require-hashes: {line.strip()[:90]}")
            if re.search(r"\bnpm (ci|install)\b", line) and "--ignore-scripts" not in line:
                out.append(f"{rel(f)}:{n}: npm install without --ignore-scripts: {line.strip()[:90]}")
            if re.search(r"curl[^|]*\|\s*(sudo )?(ba)?sh", line):
                out.append(f"{rel(f)}:{n}: pipes a download into a shell")
    return out


@check("C03", "Every GitHub Action is pinned to a full commit SHA")
def _():
    out = []
    for f in sorted((ROOT / ".github").rglob("*.y*ml")):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            m = re.match(r"\s*-?\s*uses:\s*([^\s#]+)", line)
            if m and not m.group(1).startswith("./") and not re.search(r"@[0-9a-f]{40}$", m.group(1)):
                out.append(f"{rel(f)}:{n}: '{m.group(1)}' is not pinned to a commit SHA")
    return out


def _in_run_block(src: str, line_no: int) -> bool:
    """True when the 1-based line sits inside a `run:` block scalar or one-line run."""
    lines = src.splitlines()
    i = line_no - 1
    if re.match(r"\s*(-\s*)?run:\s*\S", lines[i]):
        return True
    indent = len(lines[i]) - len(lines[i].lstrip())
    for j in range(i - 1, -1, -1):
        ln = lines[j]
        if not ln.strip():
            continue
        ind = len(ln) - len(ln.lstrip())
        if ind < indent:
            return bool(re.match(r"\s*(-\s*)?run:\s*[|>]", ln))
    return False


@check("C04", "Workflows: least-privilege token, no pull_request_target, no untrusted input in run:")
def _():
    out = []
    for f in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        s = f.read_text()
        if not re.search(r"^permissions:", s, re.M):
            out.append(f"{rel(f)}: no top-level permissions block (token would default to broad rights)")
        if "pull_request_target" in s:
            out.append(f"{rel(f)}: uses pull_request_target")
        for n, line in enumerate(s.splitlines(), 1):
            if re.search(r"\$\{\{\s*(github\.event\.(issue|pull_request|comment|head_commit|commits)|github\.head_ref|inputs\.)", line) \
                    and "audit: allow C04" not in line and _in_run_block(s, n):
                out.append(f"{rel(f)}:{n}: untrusted value expanded inside a run: script (pass it through env:)")
    return out


@check("C05", "Deploy gates: deploy needs a tag on main, a green CI run, and the production environment")
def _():
    s = text(".github/workflows/agent-deploy.yaml")
    out = []
    for needle, why in [("is-ancestor", "tag must be on main"), ("agent-ci.yaml", "CI must have passed"),
                        ("environment:", "production environment"), ("attest-build-provenance", "signed provenance"),
                        ("sha256sum --check", "checksum verification"), ("StrictHostKeyChecking=yes", "pinned SSH host key")]:
        if needle not in s:
            out.append(f"agent-deploy.yaml lost: {why}")
    return out


@check("C06", "Package scripts and lockfile: no install hooks, no git/URL dependencies in the UI")
def _():
    pkg = json.loads(text("web/package.json") or "{}")
    out = [f"web/package.json defines '{k}' script" for k in ("preinstall", "install", "postinstall", "prepare") if k in pkg.get("scripts", {})]
    for sect in ("dependencies", "devDependencies"):
        for name, ver in pkg.get(sect, {}).items():
            if re.match(r"(git|http|github:|file:)", ver):
                out.append(f"web/package.json: {name} comes from {ver}")
    if not (ROOT / "web" / "package-lock.json").exists():
        out.append("web/package-lock.json is missing")
    return out


# ---------------------------------------------------------------- deployment hardening

@check("D01", "systemd unit keeps its sandboxing and runs as an unprivileged user")
def _():
    s = text("deploy/kb.service")
    need = ["NoNewPrivileges=true", "ProtectSystem=strict", "ProtectHome=true", "PrivateTmp=true", "PrivateDevices=true",
            "ProtectKernelTunables=true", "ProtectKernelModules=true", "ProtectControlGroups=true", "RestrictSUIDSGID=true",
            "LockPersonality=true", "UMask=0077", "User=kb"]
    out = [f"deploy/kb.service lost {n}" for n in need if n not in s]
    if "--host 127.0.0.1" not in s:
        out.append("the app must bind 127.0.0.1 only (nginx is the public side)")
    if re.search(r"--host\s+0\.0\.0\.0|User=root", s):
        out.append("the app is configured to listen publicly or run as root")
    return out


@check("D02", "Deploy script verifies checksum, rejects unsafe archive paths, keeps rollback and dir permissions")
def _():
    s = text("deploy/kb-deploy.sh")
    need = {"sha256sum": "checksum verification", "rollback": "automatic rollback", "chmod 750": "app dir stays 750",
            "--exclude=/.env": "never overwrites .env", "--exclude=/.index": "never deletes the index", "flock": ""}
    out = [f"deploy/kb-deploy.sh lost: {why}" for k, why in need.items() if why and k not in s]
    if not re.search(r"\.\./|\.\.", s):
        out.append("deploy/kb-deploy.sh no longer checks for '..' paths")
    entry = text("deploy/kb-deploy-entry.sh")
    if "[!0-9a-f]" not in entry or "-eq 64" not in entry:
        out.append("deploy/kb-deploy-entry.sh no longer restricts its argument to a sha256")
    return out


@check("D03", "Deploy docs and workflows hold no real host, IP, key or password")
def _():
    rx = re.compile(r"\b(?!10\.|127\.|0\.|192\.168\.|169\.254\.)(?:\d{1,3}\.){3}\d{1,3}\b")
    out = []
    for f in ["README.md", "deploy/README.md", *[rel(p) for p in (ROOT / "docs").rglob("*.md")],
              *[rel(p) for p in (ROOT / ".github").rglob("*.y*ml")], "deploy/kb-deploy.sh", "deploy/kb.service"]:
        for n, line in enumerate(text(f).splitlines(), 1):
            for m in rx.finditer(line):
                ip = m.group(0)
                if all(0 <= int(x) <= 255 for x in ip.split(".")) and not ip.startswith(("1.1.", "8.8.")) and "version" not in line.lower() and "==" not in line \
                        and "audit: allow D03" not in line and not re.search(r"\d\.\d+\.\d+\.\d+\s*[<>=]", line):
                    out.append(f"{f}:{n}: public-looking IP {ip}")
    return out


@check("D04", "Release hygiene: .gitignore covers secrets and state; the CI and audit lists are intact")
def _():
    gi = text(".gitignore")
    out = [f".gitignore lacks {p}" for p in (".env", ".index", ".cache", ".kb", "guardrail-log.md", "node_modules") if p not in gi]
    ci = text(".github/workflows/agent-ci.yaml")
    for job in ("audit:", "secrets:", "codeql:", "lint:", "predeploy:", "ci-ok:"):
        if job not in ci:
            out.append(f"agent-ci.yaml has no '{job}' job")
    return out


@check("D05", "Tests exist for the security layer")
def _():
    need = ["tests/test_http_security.py", "tests/test_storage.py", "tests/test_uploads.py", "tests/test_deploy_script.py"]
    return [f"{n} is missing" for n in need if not (ROOT / n).exists()]


# ---------------------------------------------------------------- release

def release_checks(tag: str) -> None:
    @check("R01", f"Release tag {tag} is a plain vX.Y.Z version")
    def _():
        return [] if re.fullmatch(r"v\d+\.\d+\.\d+", tag) else [f"'{tag}' is not vX.Y.Z"]

    @check("R02", "Working tree is clean and the tag points at HEAD")
    def _():
        out = []
        st = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()
        if st:
            out.append("uncommitted changes: " + st.splitlines()[0])
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()
        tg = subprocess.run(["git", "rev-list", "-n1", tag], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()
        if tg and tg != head:
            out.append("the tag does not point at the checked-out commit")
        return out

    @check("R03", "The built UI (if present) contains no secrets and no dev-server code")
    def _():
        dist = ROOT / "web" / "dist"
        if not dist.exists():
            return []
        rx = re.compile(r"AIza[0-9A-Za-z_\-]{30,}|GEMINI_API_KEY|sourceMappingURL=.*\.map|localhost:5173")
        return [f"{rel(p)}: matches {rx.search(p.read_text(errors='ignore')).group(0)[:30]}"
                for p in dist.rglob("*") if p.is_file() and p.suffix in (".js", ".css", ".html") and rx.search(p.read_text(errors="ignore"))]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--release", metavar="TAG", help="also run release checks for this tag")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if args.release:
        release_checks(args.release)
    failed = [r for r in RESULTS if r["problems"]]
    if args.json:
        print(json.dumps(RESULTS, indent=2))
    else:
        for r in RESULTS:
            print(f"[{'FAIL' if r['problems'] else ' ok '}] {r['id']} {r['title']}")
            for p in r["problems"]:
                print(f"         - {p}")
        print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
