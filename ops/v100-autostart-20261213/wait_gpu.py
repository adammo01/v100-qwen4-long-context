"""Wait for both GPUs and saved power cap before the existing HBM boot action."""

from pathlib import Path
import subprocess
import time

cap = int(Path("/etc/v100-power-limit-watts").read_text().strip())
deadline = time.monotonic() + 180
while time.monotonic() < deadline:
    try:
        r = subprocess.run(
            [
                "/usr/bin/nvidia-smi",
                "--query-gpu=power.limit",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        values = [float(v) for v in r.stdout.splitlines()]
        if len(values) == 2 and all(abs(v - cap) <= 0.5 for v in values):
            print("Two GPUs ready with saved power cap", cap)
            break
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    time.sleep(2)
else:
    raise SystemExit("GPU driver or saved power cap not ready within 180s")
