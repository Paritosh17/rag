"""The server-side deploy script (deploy/kb-deploy.sh), run against a temp directory with a fake systemctl.

Run: python -m unittest tests.test_deploy_script -v
Needs bash and rsync. Nothing outside the temp directory is touched.
"""
import hashlib
import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "kb-deploy.sh"
ENTRY = ROOT / "deploy" / "kb-deploy-entry.sh"

REQUIRED = ["server/app.py", "core/vector_store.py", "config.py", "requirements.txt", "web/dist/index.html"]


def release(version="v2", drop=(), extra=()):
    """A release tarball as bytes. extra: (name, data) or (name, 'symlink:target') entries."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        files = {p: f"# {p} {version}\n".encode() for p in REQUIRED}
        files["VERSION"] = version.encode()
        files["core/new_module.py"] = b"x = 1\n"
        for name, data in files.items():
            if name in drop:
                continue
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
        for name, data in extra:
            info = tarfile.TarInfo(name)
            if isinstance(data, str) and data.startswith("symlink:"):
                info.type, info.linkname = tarfile.SYMTYPE, data.split(":", 1)[1]
                t.addfile(info)
            else:
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class DeployScript(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.app = self.tmp / "app"
        for p in REQUIRED:
            (self.app / p).parent.mkdir(parents=True, exist_ok=True)
            (self.app / p).write_text(f"# {p} v1\n")
        (self.app / "VERSION").write_text("v1")
        os.chmod(self.app, 0o750)  # like /opt/kb: the deploy must leave the directory's own mode alone
        (self.app / "core" / "stale.py").write_text("old\n")  # removed by the release
        for d in (".index", "files", ".kb", ".cache"):
            (self.app / d).mkdir()
            (self.app / d / "keep.txt").write_text("user data")
        self.calls = self.tmp / "systemctl.log"
        fake = self.tmp / "systemctl"
        fake.write_text(f'#!/bin/sh\necho "$@" >> "{self.calls}"\n')
        fake.chmod(0o755)

    def run_deploy(self, tarball, sha=None, **env):
        sha = sha if sha is not None else hashlib.sha256(tarball).hexdigest()
        e = {
            **os.environ, "KB_ROOT": str(self.app), "KB_SYSTEMCTL": str(fake := self.tmp / "systemctl"),
            "KB_BACKUP_DIR": str(self.tmp / "backups"), "KB_WORK_DIR": str(self.tmp / "work"),
            "KB_SKIP_VENV": "1", "KB_HEALTH_CMD": "true", **env,
        }
        assert fake.exists()
        return subprocess.run(["bash", str(SCRIPT), sha], check=False, input=tarball, capture_output=True, env=e, timeout=120)

    def version(self):
        return (self.app / "VERSION").read_text()

    def restarts(self):
        return self.calls.read_text().count("restart") if self.calls.exists() else 0

    def test_good_release(self):
        r = self.run_deploy(release("v2"))
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertEqual(self.version(), "v2")
        self.assertTrue((self.app / "core" / "new_module.py").exists())
        self.assertFalse((self.app / "core" / "stale.py").exists(), "files removed from the release must go")
        for d in (".index", "files", ".kb", ".cache"):
            self.assertEqual((self.app / d / "keep.txt").read_text(), "user data", d)
        self.assertEqual(self.restarts(), 1)
        self.assertEqual(len(list((self.tmp / "backups").glob("code-*.tgz"))), 1)
        self.assertFalse((self.tmp / "work" / "lock.d").exists(), "lock must be released")

    def test_app_directory_mode_is_not_changed(self):
        """Regression: rsync -a copied the staging folder's mode (700) onto the app directory and locked the service out."""
        self.assertEqual(self.run_deploy(release("v2")).returncode, 0)
        self.assertEqual(os.stat(self.app).st_mode & 0o777, 0o750)
        r = self.run_deploy(release("v3"), KB_HEALTH_CMD="false")  # a rollback must not change it either
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.stat(self.app).st_mode & 0o777, 0o750)

    def test_wrong_checksum_changes_nothing(self):
        r = self.run_deploy(release("v2"), sha="0" * 64)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("checksum mismatch", r.stderr.decode())
        self.assertEqual(self.version(), "v1")
        self.assertEqual(self.restarts(), 0)

    def test_bad_argument_format(self):
        r = self.run_deploy(release("v2"), sha="not-a-sha")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.version(), "v1")

    def test_path_traversal_rejected(self):
        r = self.run_deploy(release("v2", extra=[("../escape.txt", b"x")]))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("absolute or parent path", r.stderr.decode())
        self.assertFalse((self.tmp / "escape.txt").exists())
        self.assertEqual(self.version(), "v1")

    def test_symlink_rejected(self):
        r = self.run_deploy(release("v2", extra=[("server/link", "symlink:/etc/passwd")]))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("link", r.stderr.decode())
        self.assertEqual(self.version(), "v1")

    def test_incomplete_release_rejected_before_touching_the_app(self):
        r = self.run_deploy(release("v2", drop=["web/dist/index.html"]))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("missing web/dist/index.html", r.stderr.decode())
        self.assertEqual(self.version(), "v1")
        self.assertEqual(self.restarts(), 0)

    def test_oversize_rejected(self):
        r = self.run_deploy(release("v2"), KB_MAX_BYTES="100")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("larger than", r.stderr.decode())
        self.assertEqual(self.version(), "v1")

    def test_not_a_tarball(self):
        r = self.run_deploy(b"this is not a tarball")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.version(), "v1")

    def test_concurrent_deploy_refused(self):
        (self.tmp / "work" / "lock.d").mkdir(parents=True)
        r = self.run_deploy(release("v2"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("another deploy is running", r.stderr.decode())
        self.assertEqual(self.version(), "v1")

    def test_failed_health_check_rolls_back(self):
        r = self.run_deploy(release("v2"), KB_HEALTH_CMD="false")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("rolled back", r.stderr.decode())
        self.assertEqual(self.version(), "v1", "previous code must be restored")
        self.assertTrue((self.app / "core" / "stale.py").exists(), "restored code includes the old files")
        self.assertFalse((self.app / "core" / "new_module.py").exists())
        for d in (".index", "files", ".kb", ".cache"):
            self.assertEqual((self.app / d / "keep.txt").read_text(), "user data", d)
        self.assertEqual(self.restarts(), 2, "restarted once for the release and once after the rollback")

    def test_failed_restart_rolls_back(self):
        (self.tmp / "systemctl").write_text(f'#!/bin/sh\necho "$@" >> "{self.calls}"\n[ "$1" = restart ] && [ ! -f "{self.tmp}/second" ] && touch "{self.tmp}/second" && exit 1\nexit 0\n')  # noqa: E501
        r = self.run_deploy(release("v2"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.version(), "v1")

    def test_only_five_code_backups_are_kept(self):
        for i in range(7):
            self.run_deploy(release(f"v{i + 2}"))
        self.assertEqual(len(list((self.tmp / "backups").glob("code-*.tgz"))), 5)

    @unittest.skipUnless((ROOT / "web" / "dist" / "index.html").exists(), "build the UI first (npm run build in web/)")
    def test_release_from_build_script_installs(self):
        """The tarball made by deploy/build-release.sh (as the workflow makes it) is accepted by kb-deploy."""
        out = subprocess.run(["bash", str(ROOT / "deploy" / "build-release.sh"), "v8.8.8", "abc1234"],
                             check=False, capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(out.returncode, 0, out.stderr)
        tgz = ROOT / "dist" / "kb-v8.8.8.tgz"
        try:
            digest = (ROOT / "dist" / "kb-v8.8.8.tgz.sha256").read_text().split()[0]
            self.assertEqual(digest, hashlib.sha256(tgz.read_bytes()).hexdigest())
            names = tarfile.open(tgz).getnames()
            self.assertFalse([n for n in names if n.startswith(("./tests", "./docs", "./.env", "./.index", "./files"))])
            r = self.run_deploy(tgz.read_bytes())
            self.assertEqual(r.returncode, 0, r.stderr.decode())
            self.assertEqual(self.version(), "v8.8.8 (abc1234)\n")
            self.assertTrue((self.app / "web" / "dist" / "index.html").exists())
            self.assertTrue((self.app / "server" / "security.py").exists())
            self.assertEqual((self.app / "files" / "keep.txt").read_text(), "user data")
        finally:
            tgz.unlink(missing_ok=True)
            (ROOT / "dist" / "kb-v8.8.8.tgz.sha256").unlink(missing_ok=True)

    def test_build_script_rejects_bad_tags(self):
        for bad in ("1.0.0", "v1.0", "v1.0.0; rm -rf /", "main"):
            r = subprocess.run(["bash", str(ROOT / "deploy" / "build-release.sh"), bad], check=False, capture_output=True, text=True, cwd=ROOT)
            self.assertNotEqual(r.returncode, 0, bad)

    def test_entry_wrapper_rejects_anything_but_a_sha256(self):
        for bad in ("", "ls", "rm -rf /", "a" * 63, "g" * 64, "A" * 64, "0" * 64 + " ; id"):
            r = subprocess.run(["sh", str(ENTRY)], check=False, env={**os.environ, "SSH_ORIGINAL_COMMAND": bad}, capture_output=True)
            self.assertEqual(r.returncode, 2, repr(bad))
            self.assertIn("bad request", r.stderr.decode())


if __name__ == "__main__":
    unittest.main()
