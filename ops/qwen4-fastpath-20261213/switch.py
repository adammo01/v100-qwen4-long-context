"""Run in a detached tmux session. Default is read-only; no forced termination."""

import argparse
from pathlib import Path
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import time
import urllib.request
from prepare import ROOT, LIVE, BASE, sha

NEW = {
    "serving.py": "a76f395fef1820c04ab05708b8acc71f13caeed6eadb68ebb57b191d7948c2b4",
    "admission_guard.py": "a714121c1e9ded1d794e5a4b00be0fb7fc356bf62b69231cb8b61b0d2b1ecb1e",
}
VENV = "/home/ubuntu/vllm-161-venv/bin/"
API = "http://127.0.0.1:8084"


def get(path):
    with urllib.request.urlopen(API + path, timeout=8) as response:
        return response.read().decode()


def verify():
    for name, expected in BASE.items():
        if sha(ROOT / "before" / name) != expected:
            raise ValueError("backup " + name)
        if name in NEW and sha(ROOT / "candidate" / name) != NEW[name]:
            raise ValueError("candidate " + name)
        if sha(LIVE[name]) not in (expected, NEW.get(name)):
            raise ValueError("drift " + name)


def install(folder):
    verify()
    for name in NEW:
        target = LIVE[name]
        src = ROOT / folder / name
        if sha(target) != sha(src):
            tmp = target.with_name("." + name + ".fastpath-new")
            with tmp.open("xb") as f:
                f.write(src.read_bytes())
                f.flush()
                os.fsync(f.fileno())
            shutil.copymode(target, tmp)
            os.replace(tmp, target)


def process():
    session = subprocess.run(
        ["tmux", "list-panes", "-t", "=vllm-161", "-F", "#{pane_pid}"],
        text=True,
        capture_output=True,
    )
    if session.returncode:
        return None
    root = int(session.stdout.strip())
    children = (Path(f"/proc/{root}/task/{root}/children")).read_text().split()
    for pid in [root, *children]:
        argv = (Path(f"/proc/{pid}/cmdline")).read_bytes().decode().split(chr(0))
        if (
            argv[:3] == [VENV + "python", VENV + "vllm", "serve"]
            and "--port" in argv
            and argv[argv.index("--port") + 1] == "8084"
        ):
            return int(pid)
    raise RuntimeError("Unexpected tmux process, not stopping it")


def idle():
    metrics = get("/metrics")
    nums = re.findall(
        r"^vllm:num_requests_(running|waiting)\{[^\n]*\}\s+([0-9.eE+-]+)$",
        metrics,
        re.M,
    )
    done = re.findall(
        r"^vllm:request_success_total\{[^\n]*\}\s+([0-9.eE+-]+)$", metrics, re.M
    )
    if {name for name, _ in nums} != {"running", "waiting"} or not done:
        raise ValueError("Unknown metrics")
    return (not any(float(n) for _, n in nums), sum(map(float, done)))


def stop(pid):
    if pid is None or process() != pid:
        raise RuntimeError("PID changed")
    os.kill(pid, signal.SIGTERM)
    for _ in range(100):
        if not Path(f"/proc/{pid}").exists() and process() is None:
            return
        time.sleep(1)
    raise RuntimeError("Shutdown timed out; inspect manually")


def start(folder):
    log = ROOT / f"{folder}-{int(time.time())}.log"
    print("Launching", log, flush=True)
    subprocess.run(
        [
            "tmux",
            "new-session",
            "-d",
            "-s",
            "vllm-161",
            "-c",
            "/home/ubuntu",
            f"bash {LIVE['serve_vllm_tp2.sh']} > {log} 2>&1",
        ],
        check=True,
    )
    # On a cold torch.compile cache, this dual V100 host needed 343 s.
    # Keep the process-exit check and allow up to eight minutes for readiness.
    for i in range(240):
        time.sleep(2)
        if i > 4 and process() is None:
            raise RuntimeError("Engine exited")
        try:
            get("/health")
            model = json.loads(get("/v1/models"))["data"][0]
            if (
                model["id"] == "Qwen4-35B-A3B-NVFP4"
                and model["max_model_len"] == 524288
            ):
                print("Ready", process(), flush=True)
                return
        except OSError:
            pass
    raise RuntimeError("Health timeout")


def main():
    args = argparse.ArgumentParser()
    args.add_argument(
        "action", choices=["check", "apply", "rollback"], default="check", nargs="?"
    )
    action = args.parse_args().action
    verify()
    pid = process()
    print("PID", pid, "idle & completed", idle() if pid else "offline", flush=True)
    if action == "check":
        return
    if action == "apply":
        for name in ("acceptance.py", "check_admission_live.py"):
            source = (ROOT / name).read_text()
            if "/home/ubuntu/upgrade-1cat-20261210" in source:
                raise ValueError("Use an isolated qualification output path")
            compile(source, name, "exec")
        if not pid or any(sha(LIVE[k]) != BASE[k] for k in NEW):
            raise RuntimeError("Expected unmodified online baseline")
        for name in ("integration.py", "check.py"):
            subprocess.run(
                [VENV + "python", str(ROOT / name)],
                check=True,
                env=dict(os.environ, HF_HUB_OFFLINE="1", CUDA_VISIBLE_DEVICES=""),
            )
    if pid:
        quiet, done = idle()
        if not quiet:
            raise RuntimeError("Busy, no changes")
        for _ in range(10):
            time.sleep(1)
            if idle() != (True, done):
                raise RuntimeError("Traffic detected, no changes")
        verify()
        stop(pid)
    if action == "rollback":
        install("before")
        start("before")
        return
    try:
        install("candidate")
        start("candidate")
        for name in ("check_admission_live.py", "acceptance.py"):
            subprocess.run(
                [VENV + "python", str(ROOT / name)], cwd=ROOT, timeout=420, check=True
            )
        print("ACCEPTED", flush=True)
    except Exception:
        print("Qualification failed; restoring original 1.6.1 files", flush=True)
        running = process()
        if running:
            stop(running)
        install("before")
        start("before")
        raise


if __name__ == "__main__":
    with (ROOT / "switch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        main()
