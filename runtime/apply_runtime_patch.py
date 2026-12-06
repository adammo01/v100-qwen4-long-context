"""Install or restore a hash-pinned worker hook with a backup and manifest."""
import argparse
import hashlib
import importlib.util
import json
import shutil
from pathlib import Path


def sha(data):
    return hashlib.sha256(data).hexdigest()


def ensure_stopped():
    if not Path("/proc").exists():
        return
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            parts = path.read_bytes().decode(errors="replace").split("\0")
            if "serve" in parts and any(value.endswith("/vllm") for value in parts):
                raise SystemExit(f"Stop vLLM server PID {path.parent.name} before changing package files")
        except OSError:
            pass


ANCHOR = "            self.requested_memory = request_memory(init_snapshot, self.cache_config)\n"
HOOK = (
    "            # Local Qwen4 QSA runtime resource prewarm; counted in non-KV profiling.\n"
    "            if os.environ.get(\"VLLM_QWEN4_QSA_RUNTIME_PREWARM\") == \"1\":\n"
    "                from .qsa_runtime_prewarm import prewarm_qwen4_qsa\n"
    "                prewarm_qwen4_qsa(self.model_config, self.cache_config)\n"
)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--expected-sha")
    parser.add_argument("--package-root", help="Optional offline package copy for rollback verification")
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    directory = Path(args.state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    root = Path(args.package_root) if args.package_root else Path(importlib.util.find_spec("vllm").origin).parent
    worker = root / "v1/worker/gpu_worker.py"
    helper = worker.with_name("qsa_runtime_prewarm.py")
    manifest_path = directory / "runtime-patch-manifest.json"
    backup = directory / "gpu_worker.before.py"
    if args.restore:
        ensure_stopped()
        manifest = json.loads(manifest_path.read_text())
        if sha(worker.read_bytes()) != manifest["patched_sha"] or sha(helper.read_bytes()) != manifest["helper_sha"]:
            raise SystemExit("Current package differs from this patch; refusing to overwrite other edits")
        if sha(backup.read_bytes()) != manifest["original_sha"]:
            raise SystemExit("Backup checksum mismatch")
        shutil.copy2(backup, worker)
        helper.unlink()
        print(json.dumps({"restored": str(worker), "sha256": sha(worker.read_bytes())}))
    else:
        original = worker.read_bytes()
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text())
            if sha(original) == manifest["patched_sha"] and sha(helper.read_bytes()) == manifest["helper_sha"]:
                print(json.dumps({"already_applied": True, **manifest}))
                raise SystemExit(0)
            raise SystemExit("Existing patch state differs; inspect before changing")
        if not args.expected_sha or sha(original) != args.expected_sha:
            raise SystemExit("Original worker checksum does not match reviewed source")
        source = original.decode()
        if source.count(ANCHOR) != 1 or helper.exists() or backup.exists():
            raise SystemExit("Unexpected worker anchor or pre-existing helper/backup")
        patched = source.replace(ANCHOR, ANCHOR + HOOK).encode()
        compile(patched, str(worker), "exec")
        helper_source = Path(__file__).with_name("qsa_runtime_prewarm.py").read_bytes()
        compile(helper_source, str(helper), "exec")
        ensure_stopped()
        shutil.copy2(worker, backup)
        helper.write_bytes(helper_source)
        worker.write_bytes(patched)
        manifest = {"worker": str(worker), "original_sha": sha(original),
                    "patched_sha": sha(patched), "helper_sha": sha(helper_source),
                    "backup": str(backup), "hook": "after initial snapshot, before KV profiling"}
        manifest_path.write_text(json.dumps(manifest, indent=2))
        print(json.dumps(manifest))
