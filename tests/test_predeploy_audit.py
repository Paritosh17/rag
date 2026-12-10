"""The pre-deployment audit must pass on this repo and must actually catch regressions."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "predeploy_audit.py"


def run_audit(repo: Path):
    return subprocess.run([sys.executable, str(repo / "deploy" / "predeploy_audit.py")], capture_output=True, text=True, cwd=repo, check=False)


class PredeployAuditTest(unittest.TestCase):
    def test_passes_on_this_repo(self):
        r = run_audit(ROOT)
        self.assertEqual(r.returncode, 0, r.stdout)

    def _copy(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for d in ("core", "rag", "server", "deploy", ".github", "docs"):
            shutil.copytree(ROOT / d, tmp / d, ignore=shutil.ignore_patterns("__pycache__"))
        (tmp / "web" / "src").mkdir(parents=True)
        for f in ("web/package.json", "web/package-lock.json", "web/src/api.js"):
            shutil.copy(ROOT / f, tmp / f)
        for f in ("config.py", "main.py", "run.sh", "README.md", ".gitignore", "requirements.in", "requirements-server.in", "requirements.txt"):
            shutil.copy(ROOT / f, tmp / f)
        shutil.copytree(ROOT / "tests", tmp / "tests", ignore=shutil.ignore_patterns("__pycache__"))
        return tmp

    def _fails(self, tmp, check_id):
        r = run_audit(tmp)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(f"[FAIL] {check_id}", r.stdout)

    def test_catches_pickle_outside_safe_io(self):
        tmp = self._copy()
        (tmp / "server" / "evil.py").write_text("import pickle\nx = pickle.loads(b'')\n")
        self._fails(tmp, "A01")

    def test_catches_shell_true(self):
        tmp = self._copy()
        (tmp / "core" / "evil.py").write_text("import subprocess\nsubprocess.run('ls', shell=True)\n")
        self._fails(tmp, "A03")

    def test_catches_dropped_middleware(self):
        tmp = self._copy()
        app = tmp / "server" / "app.py"
        app.write_text(app.read_text().replace('app.middleware("http")(security_middleware)', "pass"))
        self._fails(tmp, "B01")

    def test_catches_unpinned_action(self):
        tmp = self._copy()
        wf = tmp / ".github" / "workflows" / "agent-ci.yaml"
        wf.write_text(wf.read_text().replace("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1", "actions/checkout@v4", 1))
        self._fails(tmp, "C03")

    def test_catches_weakened_service_unit(self):
        tmp = self._copy()
        u = tmp / "deploy" / "kb.service"
        u.write_text(u.read_text().replace("NoNewPrivileges=true", ""))
        self._fails(tmp, "D01")

    def test_catches_secret_shaped_string(self):
        tmp = self._copy()
        (tmp / "README.md").write_text("key: AIza" + "A" * 35 + "\n")
        r = run_audit(tmp)
        self.assertIn("[FAIL] A06", r.stdout)

    def test_release_mode_rejects_bad_tag(self):
        r = subprocess.run([sys.executable, str(SCRIPT), "--release", "main"], capture_output=True, text=True, cwd=ROOT, check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("[FAIL] R01", r.stdout)


if __name__ == "__main__":
    unittest.main()
