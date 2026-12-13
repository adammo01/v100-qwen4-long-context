"""Stage, verify and recover a pinned vLLM deployment; no edits to the old launcher."""

import argparse
import fcntl
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import watch

ROOT = watch.ROOT
PREV = ROOT.parent / "qwen4-token-fast-20261213"
sys.path.insert(0, str(PREV))
import release as prev  # noqa: E402

svc = prev.service
WORKER = (
    Path(svc.VENV).parent / "lib/python3.12/site-packages/vllm/v1/worker/gpu_worker.py"
)


def verify():
    prev.verify()
    prev.require(prev.TARGET, prev.NEW)
    prev.require(
        WORKER, "df4edfe1dd221d71b131aa2fd7ebecbf04cfc5fbb04aaba448d38340f12cd421"
    )
    prev.require(ROOT / "before.sh", watch.EXPECTED)
    prev.require(watch.LAUNCH, watch.EXPECTED)
    prev.require(
        PREV / "release.py",
        "59c477e2a2816a74f7adf25b8b1a7912cf7c9655aeffee38824ba071a3494e8f",
    )


def launcher():
    old = (ROOT / "before.sh").read_text()
    key = "if [[ ${1:-} == --check ]]; then"
    if old.count(key) != 1:
        raise RuntimeError("launcher changed")
    return old.replace(key, "args+=(--worker-cls q4_preheat.GuardedWorker)\n" + key)


def stage():
    verify()
    candidate = ROOT / "guarded.sh"
    if not candidate.exists():
        with candidate.open("x") as f:
            f.write(launcher())
    if candidate.read_text() != launcher():
        raise RuntimeError("staging drift")
    for name, digest in prev.TESTS.items():
        prev.require(PREV / name, digest)
        if not (ROOT / name).exists():
            (ROOT / name).write_bytes((PREV / name).read_bytes())
        prev.require(ROOT / name, digest)
    args = subprocess.check_output(["bash", str(candidate), "--check"], text=True)
    assert (
        "--worker-cls q4_preheat.GuardedWorker" in args
        and "--max-model-len 524288" in args
    )
    print("staged")


def pane():
    p = subprocess.run(
        ["tmux", "list-panes", "-t", "=vllm-161", "-F", "#{pane_pid}"],
        capture_output=True,
        text=True,
    )
    if p.returncode:
        return None
    pid = int(p.stdout)
    args = Path(f"/proc/{pid}/cmdline").read_bytes().decode().split("\0")
    if str(ROOT / "watch.py") in args:
        return pid
    return None


def quiet(pid):
    first = time.monotonic()
    since = None
    count = None
    while time.monotonic() - first < 1200:
        free, n = svc.idle()
        if svc.process() != pid:
            raise RuntimeError("pid changed")
        if not free or n != count:
            since = None
            count = n
        elif since is None:
            since = time.monotonic()
        elif time.monotonic() - since >= 10:
            return
        time.sleep(1)
    raise RuntimeError("no idle window")


def stop_guard():
    pid = pane()
    if pid is None:
        raise RuntimeError("not the guarded session")
    os.kill(pid, signal.SIGTERM)
    for _ in range(120):
        if not Path(f"/proc/{pid}").exists() and not watch.busy():
            return
        time.sleep(1)
    raise RuntimeError("graceful shutdown timed out")


def spawn():
    if watch.busy():
        raise RuntimeError("8084 in use")
    start_ns = time.time_ns()
    subprocess.run(
        [
            "tmux",
            "new-session",
            "-d",
            "-s",
            "vllm-161",
            "-c",
            str(ROOT.parent),
            f"exec python3 -u {ROOT}/watch.py >> {ROOT}/watch.log 2>&1",
        ],
        check=True,
    )
    for _ in range(320):
        time.sleep(2)
        if pane() is None:
            raise RuntimeError("supervisor exited")
        if not watch.ready():
            continue
        logs = [
            p
            for p in ROOT.glob("engine-*.log")
            if int(p.stem.split("-")[1]) >= start_ns
        ]
        log = max(logs)
        rows = re.findall(
            r"Q4_PREFLIGHT rank=(\d+) plans=(\d+) verified=16 free_mib=(\d+)",
            log.read_text(errors="replace"),
        )
        if {a for a, _, _ in rows} != {"0", "1"}:
            raise RuntimeError("missing TP verification")
        if "768,052 tokens" not in log.read_text(errors="replace"):
            raise RuntimeError("KV capacity changed")
        print("ready", svc.process(), rows, log.name, flush=True)
        return
    raise RuntimeError("startup timeout")


def main(action):
    verify()
    if action == "stage":
        return stage()
    guard = pane()
    pid = svc.process() if guard is None or watch.ready() else None
    print("guard", guard, "pid", pid, "idle", svc.idle() if pid else None, flush=True)
    if action == "check":
        return
    if action == "rollback":
        if guard:
            if pid:
                quiet(pid)
            stop_guard()
        elif pid:
            raise RuntimeError("already using previous launcher")
        svc.start("oom-rollback")
        return
    if guard:
        raise RuntimeError("already supervised")
    stage()
    for name in ("watch.py", "q4_preheat.py", "rollout.py", "guarded.sh", "before.sh"):
        subprocess.run(
            ["git", "diff", "--exit-code", "HEAD", "--", name],
            cwd=ROOT,
            check=True,
            stdout=subprocess.DEVNULL,
        )
    if not (ROOT / "gpu-check.log").read_text().rstrip().endswith("PASS"):
        raise RuntimeError("GPU check missing")
    if pid:
        print("waiting for idle", flush=True)
        quiet(pid)
        verify()
        if not svc.idle()[0]:
            raise RuntimeError("traffic returned")
        svc.stop(pid)
    try:
        spawn()
        for name in ("stream_live.py", "acceptance.py"):
            if not svc.idle()[0]:
                print("traffic resumed; defer", name, flush=True)
                continue
            subprocess.run(
                [svc.VENV + "python", name], cwd=ROOT, check=True, timeout=360
            )
        print("ONLINE", flush=True)
    except Exception:
        import traceback

        traceback.print_exc()
        if pane():
            if watch.ready() and not svc.idle()[0]:
                print("waiting before fallback", flush=True)
                quiet(svc.process())
            stop_guard()
        if not watch.busy() and svc.process() is None:
            svc.start("oom-rollback")
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["stage", "check", "apply", "rollback"])
    with (prev.PREV / "switch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        main(parser.parse_args().action)
