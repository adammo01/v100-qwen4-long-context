"""Boot the pinned healthy Qwen4 profile, or adopt its existing supervisor."""

import fcntl
import subprocess
import sys
import time

# Production chain frozen into v100-prod/ so experiment dirs can be cleaned.
sys.path.insert(0, "/home/ubuntu/v100-prod/qwen4-oom-20261213")
import rollout as q


def main():
    with (q.prev.PREV / "switch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        q.verify()
        if q.pane():
            if not q.watch.ready():
                raise RuntimeError(
                    "Existing supervisor is not healthy, inspect its logs"
                )
            print("Adopt healthy guarded engine", q.svc.process(), flush=True)
            return
        if q.watch.busy() or q.svc.process():
            raise RuntimeError(
                "An unmanaged engine already exists, refusing duplicate start"
            )
        for _ in range(60):
            r = subprocess.run(
                ["/usr/bin/nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if r.returncode == 0 and len(r.stdout.strip().splitlines()) == 2:
                break
            time.sleep(2)
        else:
            raise RuntimeError("Two GPUs not ready")
        q.stage()
        q.spawn()
        print("Boot startup complete", flush=True)


if __name__ == "__main__":
    main()
