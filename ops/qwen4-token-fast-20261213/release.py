"""A single-file release, with the previous deployment's lock, service checks and launcher."""

import argparse
import fcntl
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from build import ROOT, MODEL, PREV, NAME, PIN, TESTS, require, sha, patch

NEW = "f5926909c34d914f532c568c0f340ea039857ace5e33436fac0025013ab05faa"
TARGET = MODEL / NAME
require(
    PREV / "switch.py",
    "866beae7f9d742b2595d869d1e231feb69ccfa1044ba04375e4ffb8cf61f7f22",
)
require(
    PREV / "prepare.py",
    "1fbfb9000990114beded7744d0c2953b3953c730964c03df2da1c2ccc0eb53e7",
)
sys.path.insert(0, str(PREV))
import switch as service  # noqa: E402


def read(name):
    return [json.loads(line) for line in (ROOT / name).read_text().splitlines()]


def verify():
    service.verify()
    for name, digest in service.NEW.items():
        require(service.LIVE[name], digest)
    for name, digest in PIN.items():
        if name != NAME:
            require(MODEL / name, digest)
    require(ROOT / "before" / NAME, PIN[NAME])
    require(ROOT / "candidate" / NAME, NEW)
    if TARGET.is_symlink() or sha(TARGET) not in [PIN[NAME], NEW]:
        raise ValueError("unexpected live source")


def install(folder):
    src = ROOT / folder / NAME
    require(src, NEW if folder == "candidate" else PIN[NAME])
    if TARGET.is_symlink() or sha(TARGET) not in [PIN[NAME], NEW]:
        raise ValueError("unexpected live source")
    if sha(TARGET) == sha(src):
        return
    with tempfile.NamedTemporaryFile(dir=TARGET.parent, delete=False) as tmp:
        tmp.write(src.read_bytes())
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        shutil.copymode(TARGET, tmp.name)
        os.replace(tmp.name, TARGET)
    finally:
        from pathlib import Path

        Path(tmp.name).unlink(missing_ok=True)
    require(TARGET, sha(src))


def preflight():
    if (
        patch((ROOT / "before" / NAME).read_text())
        != (ROOT / "candidate" / NAME).read_text()
    ):
        raise RuntimeError("patch mismatch")
    if (ROOT / "qualified").read_text().strip() != "SUCCESS":
        raise RuntimeError("unqualified")
    rows = read("qual.jsonl")
    if not (
        rows[0]["passed"]
        and rows[0]["versions"]["candidate"] == NEW
        and len(rows) == 7
        and all(r["matched"] for r in rows[1:])
    ):
        raise RuntimeError("offline results")
    for name, digest in TESTS.items():
        require(ROOT / name, digest)
    if len(read("old.jsonl")) != 5 or len(read("chat-old.jsonl")) != 13:
        raise RuntimeError("missing baseline")
    for name in (*TESTS, "chat.py", "http_bench.py", "cases.py"):
        compile((ROOT / name).read_text(), name, "exec")


def quiet(pid):
    free, count = service.idle()
    if not free:
        raise RuntimeError("busy")
    for _ in range(10):
        time.sleep(1)
        if service.idle() != (True, count):
            raise RuntimeError("traffic detected")
    if pid != service.process():
        raise RuntimeError("pid drift")


def trial(script, *args, output=None):
    print("running", script, flush=True)
    command = [service.VENV + "python", script, *args]
    if output:
        with (ROOT / output).open("w") as f:
            subprocess.run(command, cwd=ROOT, timeout=360, check=True, stdout=f)
    else:
        subprocess.run(command, cwd=ROOT, timeout=420, check=True)


def check_live():
    for f in ["check_admission_live.py", "acceptance.py", "stream_live.py"]:
        trial(f)
    trial("http_bench.py", "11", output="new.jsonl")
    for a, b in zip(read("old.jsonl"), read("new.jsonl"), strict=True):
        if any(a[k] != b[k] for k in ["case", "digest", "tokens"]):
            raise ValueError("token mismatch")
        print("API tokens", b["case"], a["median_ms"], b["median_ms"], flush=True)
    trial("chat.py", output="chat-new.jsonl")
    a, b = read("chat-old.jsonl"), read("chat-new.jsonl")
    for x, y in zip(a, b, strict=True):
        if not y["correct"] or any(
            x[k] != y[k] for k in ["prompt", "thinking", "done"]
        ):
            raise ValueError("chat mismatch")
    for key in ["first_ms", "total_ms"]:
        med = [statistics.median(r[key] for r in rows[1:]) for rows in [a, b]]
        print(key, med, flush=True)
        if med[1] >= med[0]:
            raise RuntimeError("no measured chat benefit")
    require(TARGET, NEW)
    service.get("/health")


def main(action):
    verify()
    pid = service.process()
    print(
        "PID",
        pid,
        "state",
        sha(TARGET),
        "idle & completed",
        service.idle() if pid else None,
        flush=True,
    )
    if action == "check":
        return
    if action == "apply":
        preflight()
        if not pid or sha(TARGET) != PIN[NAME]:
            raise RuntimeError("expected original online")
    elif pid and sha(TARGET) == PIN[NAME]:
        print("already original")
        return
    if pid:
        quiet(pid)
        verify()
        service.stop(pid)
    if action == "rollback":
        install("before")
        service.start("token-rollback")
        return
    try:
        install("candidate")
        service.start("token-candidate")
        check_live()
        print("ACCEPTED", flush=True)
    except Exception:
        import traceback

        traceback.print_exc()
        print("rolling back tokenizer", flush=True)
        install("before")
        running = service.process()
        if running:
            service.stop(running)
        service.start("token-rollback")
        raise


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["check", "apply", "rollback"])
    with (PREV / "switch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        main(p.parse_args().action)
