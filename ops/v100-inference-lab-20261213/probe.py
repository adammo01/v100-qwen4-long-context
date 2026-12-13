"""Measure matched high-thinking SSE batches and read NVML telemetry. No device writes."""

import argparse
import concurrent.futures as cf
import hashlib
import json
import re
import statistics as st
import sys
import time
import urllib.request
from pathlib import Path
import pynvml as nv

sys.path.insert(0, "/home/ubuntu/qwen4-longctx-qualification-20261205")
import qualify as q

q.BASE = "http://127.0.0.1:8084"
q.MODEL = "Qwen4-35B-A3B-NVFP4"
clock = time.monotonic


def state():
    with urllib.request.urlopen(q.BASE + "/metrics", timeout=10) as resp:
        data = resp.read().decode()

    def metric(name):
        matches = re.findall(
            r"^vllm:" + name + r"\{[^\n]*\}\s+([0-9.eE+-]+)$", data, re.M
        )
        if not matches:
            raise ValueError(name)
        return sum(map(float, matches))

    return {
        k: metric(k)
        for k in (
            "num_requests_running",
            "num_requests_waiting",
            "request_success_total",
            "num_preemptions_total",
        )
    }


def require_idle():
    s = state()
    if s["num_requests_running"] or s["num_requests_waiting"]:
        raise RuntimeError("Other request active, stopping before next batch")
    return s


def sample(handle):
    return [
        nv.nvmlDeviceGetClockInfo(handle, nv.NVML_CLOCK_SM),
        nv.nvmlDeviceGetClockInfo(handle, nv.NVML_CLOCK_MEM),
        nv.nvmlDeviceGetPowerUsage(handle) / 1000,
        nv.nvmlDeviceGetTemperature(handle, nv.NVML_TEMPERATURE_GPU),
        int(
            bool(
                nv.nvmlDeviceGetCurrentClocksThrottleReasons(handle)
                & nv.nvmlClocksThrottleReasonSwPowerCap
            )
        ),
    ]


def ecc():
    return [
        [
            nv.nvmlDeviceGetMemoryErrorCounter(
                h, e, t, nv.NVML_MEMORY_LOCATION_DEVICE_MEMORY
            )
            for e in (0, 1)
            for t in (0, 1)
        ]
        for h in handles
    ]


def telemetry(rows):
    metrics = []
    for i in range(2):
        sm, mem, power, temp, cap = zip(*(r[i + 1] for r in rows))
        metrics.append(
            dict(
                sm_med=st.median(sm),
                above_1425=round(sum(c > 1425 for c in sm) / len(sm), 3),
                sm_min=min(sm),
                sm_max=max(sm),
                mem_min=min(mem),
                power_avg=round(st.mean(power), 2),
                temp_max=max(temp),
                cap_fraction=round(st.mean(cap), 3),
            )
        )
    return metrics


def task(i, prefix, mode):
    prompts = [
        "checksums",
        "transaction consistency",
        "index validation",
        "point-in-time recovery",
    ]
    if mode == "cost":
        query = f"Task {i}. Describe practical database restore tests for {prompts[i]}. Provide 20 detailed examples."
        limits = {"max_tokens": 384, "min_tokens": 384}
    else:
        query = f"Task {i}. Return only the exact integer result of {132 + i} * {47 + 2 * i} minus {i}."
        limits = {"max_tokens": 1024}
    body = dict(
        model=q.MODEL,
        messages=[{"role": "user", "content": prefix + "\n" + query}],
        chat_template_kwargs=dict(enable_thinking=True, reasoning_effort="high"),
        temperature=0,
        seed=42,
        stream=True,
        stream_options=dict(include_usage=True),
        **limits,
    )
    req = urllib.request.Request(
        q.BASE + "/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    t = clock()
    ttft = None
    thought = 0
    answer = ""
    digest = hashlib.sha256()
    done = False
    usage = {}
    with urllib.request.urlopen(req, timeout=120) as resp:
        for line in resp:
            if not line.startswith(b"data:"):
                continue
            raw = line[5:].strip()
            if raw == b"[DONE]":
                done = True
                break
            data = json.loads(raw)
            if data.get("error"):
                raise RuntimeError(data["error"])
            usage = data.get("usage") or usage
            for c in data.get("choices", []):
                d = c["delta"]
                r = d.get("reasoning_content") or d.get("reasoning") or ""
                x = d.get("content") or ""
                if ttft is None and (r or x):
                    ttft = clock() - t
                thought += len(r)
                answer += x
                digest.update((r + x).encode())
    elapsed = clock() - t
    count = usage.get("completion_tokens", 0)
    passed = done and thought > 0 and ttft is not None and count > 1
    if mode == "cost":
        passed = passed and count == 384
    else:
        passed = passed and answer.strip() == str((132 + i) * (47 + 2 * i) - i)
    return dict(
        task=i,
        passed=passed,
        ttft=ttft,
        elapsed=elapsed,
        count=count,
        hash=digest.hexdigest()[:12],
        prompt=usage.get("prompt_tokens"),
        cached=usage.get("prompt_cache_hit_tokens"),
        reasoning_chars=thought,
    )


def batch(label, prefix, width, mode, n=4):
    before = require_idle()
    rows = []
    start = clock()
    with cf.ThreadPoolExecutor(max_workers=width) as pool:
        futures = [pool.submit(task, i, prefix, mode) for i in range(n)]
        while not all(f.done() for f in futures):
            rows.append([clock() - start, *[sample(h) for h in handles]])
            cf.wait(futures, timeout=0.10)
        results = [f.result() for f in futures]
    elapsed = clock() - start
    after = state()
    record = dict(
        label=label,
        width=width,
        wall=round(elapsed, 4),
        tps=round(sum(x["count"] for x in results) / elapsed, 2),
        median_ttft=round(st.median(x["ttft"] for x in results), 4),
        gpu=telemetry(rows),
        data=results,
        before=before,
        after=after,
        ecc=ecc(),
        samples=len(rows),
    )
    with out.open("a") as f:
        print(json.dumps(record), file=f)
    print(
        label,
        width,
        record["wall"],
        record["tps"],
        record["median_ttft"],
        record["gpu"][0],
        flush=True,
    )
    if (
        not all(x["passed"] for x in results)
        or record["ecc"] != initial
        or after["num_preemptions_total"] != before["num_preemptions_total"]
    ):
        raise RuntimeError("Functional or stability check failed")
    if any(g["temp_max"] >= 78 or g["mem_min"] != 1053 for g in record["gpu"]):
        raise RuntimeError("Telemetry changed")
    time.sleep(0.4)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--skip-long", action="store_true")
    args = p.parse_args()
    out = args.out
    out.touch(exist_ok=False)
    nv.nvmlInit()
    handles = [nv.nvmlDeviceGetHandleByIndex(i) for i in range(2)]
    initial = ecc()
    print(
        "idle", require_idle(), [sample(h) for h in handles], "ECC", initial, flush=True
    )
    for k, width in enumerate([1, 2, 4]):
        batch("exact", "", width, "exact")
    for order in [(1, 2, 4), (4, 1, 2), (2, 4, 1)]:
        for width in order:
            batch("short", "", width, "cost")
    if not args.skip_long:
        require_idle()
        prefix = (
            q.document(65536, 20261213)[0].split("Question:")[0]
            + "\nEnd of archive. Respond to the next task."
        )
        batch("cold", prefix, 1, "cost", n=1)
        for width in [1, 2, 4]:
            batch("warm", prefix, width, "cost")
    print("PASS", q.health(), ecc(), flush=True)
