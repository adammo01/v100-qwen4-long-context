"""Bounded recovery in the vllm-161 pane. Only restart an exited engine."""

from collections import deque
from pathlib import Path
import hashlib
import os
import signal
import socket
import subprocess
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
LAUNCH = ROOT.parent / "serve_vllm_tp2.sh"
EXPECTED = "00fa847679f8acb85f95858ab7dd6f193fe25f44032a0219a6422b5831de170e"
WINDOW = 1800
BACKOFF = (15, 60)
FATAL = (
    b"EngineCore encountered a fatal error",
    b"EngineDeadError",
    b"TurboMind tuner L2 flush allocation failed",
    b"CUDA error: out of memory",
    b"CUDA out of memory",
)
stopping = False
child = None


def stop(sig, frame):
    global stopping
    stopping = True
    if child is not None and child.poll() is None:
        child.terminate()


def event(*message):
    print(time.strftime("%F %T"), *message, flush=True)


def ready():
    try:
        with urllib.request.urlopen("http://127.0.0.1:8084/health", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def busy():
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", 8084)) == 0


def failure(code, tail):
    if any(v in tail for v in FATAL):
        return True
    return code not in (
        0,
        -signal.SIGTERM,
        -signal.SIGINT,
        -signal.SIGHUP,
        130,
        143,
        129,
    )


def retry_delay(restarts, now):
    while restarts and now - restarts[0] >= WINDOW:
        restarts.popleft()
    if len(restarts) >= len(BACKOFF):
        return None
    delay = BACKOFF[len(restarts)]
    restarts.append(now)
    return delay


def supervise(command, env, directory):
    global child
    attempts = deque()
    while not stopping:
        if busy():
            raise RuntimeError("8084 already in use")
        if hashlib.sha256(LAUNCH.read_bytes()).hexdigest() != EXPECTED:
            raise RuntimeError("launcher changed")
        log = directory / f"engine-{time.time_ns()}.log"
        with log.open("xb") as out:
            child = subprocess.Popen(
                command, env=env, stdout=out, stderr=subprocess.STDOUT, cwd=ROOT.parent
            )
            event("launched", child.pid, log.name)
            if stopping:
                child.terminate()
            healthy = False
            while child.poll() is None and not stopping:
                if ready():
                    healthy = True
                    event("healthy", child.pid)
                    break
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            code = child.wait()
        with log.open("rb") as f:
            f.seek(max(0, log.stat().st_size - 256 * 1024))
            crashed = failure(code, f.read())
        event("exit", code, "crashed", crashed, "ready", healthy)
        if stopping or not crashed or not healthy:
            return code
        delay = retry_delay(attempts, time.monotonic())
        if delay is None:
            event("retry limit reached")
            return 1
        event("retry in", delay, "seconds")
        until = time.monotonic() + delay
        while time.monotonic() < until and not stopping:
            time.sleep(0.25)
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    if env.get("VLLM_SM70_F16_DENSE_TUNE_MAX_M", "16") != "16":
        raise RuntimeError("tuning range changed")
    raise SystemExit(supervise(["bash", str(ROOT / "guarded.sh")], env, ROOT))
