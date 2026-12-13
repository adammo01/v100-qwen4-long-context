"""Local API /tokenize timings and hash-only verification."""

import hashlib
import json
import time
import statistics
import urllib.request
import re
import sys
from cases import history, single

base = "http://127.0.0.1:8084"


def check():
    with urllib.request.urlopen(base + "/metrics", timeout=8) as f:
        metrics = f.read().decode()
    jobs = re.findall(
        r"^vllm:num_requests_(?:running|waiting)\{[^\n]*\}\s+([0-9.eE+-]+)$",
        metrics,
        re.M,
    )
    if len(jobs) != 2 or any(map(float, jobs)):
        raise RuntimeError("busy")


def run(reps):
    for layout, msgs in [
        ("short", history(1, "short")),
        ("code", history(75)),
        ("tool", history(75, "tool")),
        ("single", single()),
        ("large", history(300)),
    ]:
        check()
        payload = json.dumps(
            dict(
                model="Qwen4-35B-A3B-NVFP4",
                messages=msgs,
                add_generation_prompt=True,
                chat_template_kwargs=dict(
                    enable_thinking=True, reasoning_effort="high"
                ),
            )
        ).encode()
        data = []
        key = None
        for i in range(reps + 1):
            req = urllib.request.Request(
                base + "/tokenize",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            t = time.perf_counter()
            with urllib.request.urlopen(req, timeout=25) as f:
                raw = f.read()
            elapsed = round(1000 * (time.perf_counter() - t), 3)
            r = json.loads(raw)
            tokens = r["tokens"]
            assert len(tokens) == r["count"] and 1 < len(tokens) <= 524288
            digest = hashlib.sha256(json.dumps(tokens).encode()).hexdigest()
            if key:
                assert key == digest
            key = digest
            if i:
                data.append(elapsed)
        print(
            json.dumps(
                dict(
                    case=layout,
                    tokens=len(tokens),
                    digest=key,
                    median_ms=statistics.median(data),
                    samples=data,
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    run(int(sys.argv[1]))
