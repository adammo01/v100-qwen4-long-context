"""Exercise backup, idempotency, tamper refusal and restore on a fake package."""
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime"))
from apply_runtime_patch import ANCHOR


class PatchTest(unittest.TestCase):
    def test_install_refuse_tamper_and_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            worker = temp / "vllm/v1/worker/gpu_worker.py"
            worker.parent.mkdir(parents=True)
            original = ("import os\nclass Worker:\n    def init(self):\n"
                        "        if True:\n" + ANCHOR).encode()
            worker.write_bytes(original)
            cmd = [sys.executable, str(ROOT / "runtime/apply_runtime_patch.py"),
                   "--state-dir", str(temp / "state"), "--package-root", str(temp / "vllm")]
            checksum = hashlib.sha256(original).hexdigest()
            def run(*args):
                return subprocess.run(cmd + list(args), capture_output=True, text=True)
            self.assertNotEqual(run("--expected-sha", "wrong").returncode, 0)
            self.assertEqual(worker.read_bytes(), original)
            installed = run("--expected-sha", checksum)
            self.assertEqual(installed.returncode, 0, installed.stderr)
            patched = worker.read_bytes()
            self.assertNotEqual(patched, original)
            self.assertEqual(run("--expected-sha", checksum).returncode, 0)
            self.assertEqual(worker.read_bytes(), patched)
            worker.write_bytes(patched + b"\n# another change\n")
            self.assertNotEqual(run("--restore").returncode, 0)
            self.assertTrue(worker.read_bytes().endswith(b"# another change\n"))
            worker.write_bytes(patched)
            restored = run("--restore")
            self.assertEqual(restored.returncode, 0, restored.stderr)
            self.assertEqual(worker.read_bytes(), original)
            self.assertFalse(worker.with_name("qsa_runtime_prewarm.py").exists())


if __name__ == "__main__":
    unittest.main()
