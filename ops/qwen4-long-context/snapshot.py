"""Collect runtime evidence without environment variables or credentials."""
import argparse
import hashlib
import importlib.metadata
import json
import subprocess
import time
import urllib.request
from pathlib import Path


def command(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=15)
    return {"code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8084")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    versions = {}
    for package in ("vllm", "1cat-vllm"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            pass
    result = {"time": time.time(), "base": args.base, "packages": versions}
    result["gpu"] = command(["nvidia-smi", "--query-gpu=index,name,driver_version,memory.total,memory.used,utilization.gpu,clocks.current.sm,clocks.current.memory,power.limit,ecc.errors.uncorrected.volatile.total,ecc.errors.corrected.volatile.total", "--format=csv"])
    result["disk"] = command(["df", "-h", "/"])
    result["modules"] = command(["lsmod"])
    result["modules"]["stdout"] = "\n".join(line for line in result["modules"]["stdout"].splitlines() if line.startswith("nvidia"))
    processes = []
    for directory in Path("/proc").iterdir():
        if not directory.name.isdigit():
            continue
        try:
            cmdline = (directory / "cmdline").read_bytes().decode(errors="replace").strip("\0").split("\0")
            if "serve" in cmdline and any(x.endswith("/vllm") for x in cmdline):
                for i, value in enumerate(cmdline):
                    if value.startswith("--api-key="):
                        cmdline[i] = "--api-key=[redacted]"
                    elif i and cmdline[i - 1] == "--api-key":
                        cmdline[i] = "[redacted]"
                processes.append({"pid": int(directory.name), "args": cmdline})
        except (OSError, ProcessLookupError):
            pass
    result["processes"] = processes
    for path in ("/health", "/v1/models", "/metrics"):
        try:
            with urllib.request.urlopen(args.base + path, timeout=10) as response:
                text = response.read().decode()
                if path == "/metrics":
                    text = "\n".join(line for line in text.splitlines() if line.startswith(("vllm:num_requests_running{", "vllm:num_requests_waiting{", "vllm:num_preemptions_total{", "vllm:kv_cache_usage_perc{")))
                result[path] = {"status": response.status, "body": json.loads(text) if path == "/v1/models" else text}
        except Exception as exc:
            result[path] = {"error": str(exc)}
    result["sha256"] = {}
    for path in (Path.home() / "serve_vllm_tp2.sh", Path(__file__).with_name("launch.sh"),
                 Path("/home/ubuntu/vllm-venv/lib/python3.12/site-packages/vllm/models/qwen4_exp/nvidia/ops/qsa.py"),
                 Path("/home/ubuntu/vllm-venv/lib/python3.12/site-packages/vllm/v1/worker/gpu_worker.py"),
                 Path("/home/ubuntu/vllm-venv/lib/python3.12/site-packages/vllm/v1/worker/qsa_runtime_prewarm.py")):
        if path.exists():
            result["sha256"][str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False), flush=True)
