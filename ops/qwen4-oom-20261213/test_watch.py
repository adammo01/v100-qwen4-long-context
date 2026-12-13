"""Run disposable child processes. No interaction with the production API."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from collections import deque
from unittest.mock import patch
import watch


def run(code, rows, ready=True):
    with (
        TemporaryDirectory() as tmp,
        patch.object(watch, "ready", return_value=ready),
        patch.object(watch, "busy", return_value=False),
        patch.object(watch, "BACKOFF", (0, 0)),
    ):
        watch.supervise(["python3", "-c", code], os.environ, Path(tmp))
        assert len(list(Path(tmp).glob("engine-*.log"))) == rows


a = deque()
assert [watch.retry_delay(a, t) for t in (0, 30, 65, 1810)] == [15, 60, None, 60]
run("print('EngineCore encountered a fatal error')", 3)
run("raise SystemExit(1)", 3)
run("raise SystemExit(1)", 1, False)
run("raise SystemExit(0)", 1)
run("import os,signal;os.kill(os.getpid(),signal.SIGTERM)", 1)
assert watch.failure(0, b"TurboMind tuner L2 flush allocation failed")
print("WATCH PASS")
