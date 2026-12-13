"""Cold/warm long-context retrieval and concurrent service qualification.

Uses the live tokenizer and unique documents, stores responses and timing,
checks SSE termination, usage, retrieval answers and post-request health.
No engine configuration changes are made by this script.
"""
import argparse
import concurrent.futures
import hashlib
import json
import random
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path


def request(path, body=None, timeout=1800):
    req = urllib.request.Request(BASE + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


SYSTEM = "Read the document carefully. Return only the requested JSON object. Do not explain or reason in the answer."


def payload(text):
    return {"model": MODEL,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
        "chat_template_kwargs": {"enable_thinking": False}}


def count(text):
    return request("/tokenize", {**payload(text), "add_generation_prompt": True})["count"]


def document(target, seed):
    rng = random.Random(seed)
    nonce = rng.randbytes(8).hex()
    expected = {key: rng.randbytes(6).hex() for key in ("ALPHA", "BETA", "GAMMA")}
    head = f"Document nonce {nonce}. The following archived records contain three designated lookup facts.\n"
    tail = '\nQuestion: Return the exact values of the three designated lookup facts as JSON with keys ALPHA, BETA, GAMMA.\n'
    lines = [f"record {i}: route={rng.randrange(1000000)} cache={rng.randrange(1000000)} status=archived; unrelated to designated lookup facts.\n" for i in range(max(100, target // 18))]
    def assemble(n):
        chosen = lines[:n].copy()
        for key, fraction in zip(expected, (.08, .50, .92)):
            chosen.insert(int(n * fraction), f"DESIGNATED LOOKUP FACT: {key} = {expected[key]}\n")
        return head + "".join(chosen) + tail
    n = min(len(lines), max(10, target // 25))
    text = assemble(n)
    for _ in range(6):
        size = count(text)
        if target - 500 <= size <= target:
            break
        n = min(len(lines), max(10, int(n * (target - 180) / size)))
        text = assemble(n)
    size = count(text)
    while size > target:
        n -= max(1, (size - target) // 20)
        text = assemble(n)
        size = count(text)
    return text, size, expected


def health():
    try:
        with urllib.request.urlopen(BASE + "/health", timeout=10) as response:
            return response.status
    except Exception as exc:
        return str(exc)


def send(text, expected, label, start_gate=None):
    if start_gate is not None:
        start_gate.wait()
    result = {"label": label, "prompt_sha256": hashlib.sha256(text.encode()).hexdigest(), "expected": expected}
    body = {**payload(text), "temperature": 0, "max_tokens": 256,
            "stream": True, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    started = time.perf_counter()
    result.update(text="", reasoning="", first_content_s=None, first_token_s=None, done=False)
    try:
        with urllib.request.urlopen(req, timeout=1800) as response:
            for raw in response:
                if not raw.startswith(b"data:"):
                    continue
                value = raw[5:].strip()
                if value == b"[DONE]":
                    result["done"] = True
                    break
                item = json.loads(value)
                if item.get("error"):
                    raise RuntimeError(str(item["error"]))
                if item.get("usage"):
                    result["usage"] = item["usage"]
                for choice in item.get("choices", []):
                    delta = choice.get("delta", {})
                    content = delta.get("content") or ""
                    reasoning = delta.get("reasoning") or delta.get("reasoning_content") or ""
                    if (content or reasoning) and result["first_token_s"] is None:
                        result["first_token_s"] = time.perf_counter() - started
                    if content and result["first_content_s"] is None:
                        result["first_content_s"] = time.perf_counter() - started
                    result["text"] += content
                    result["reasoning"] += reasoning
                    if choice.get("finish_reason"):
                        result["finish_reason"] = choice["finish_reason"]
    except Exception as exc:
        result["error"] = str(exc)
        if isinstance(exc, urllib.error.HTTPError):
            result["error_body"] = exc.read().decode(errors="replace")[:2000]
    result["elapsed_s"] = time.perf_counter() - started
    result["health"] = health()
    answer = result["text"].strip()
    try:
        parsed = json.loads(answer.removeprefix("```json").removesuffix("```").strip())
        result["retrieval"] = {k: parsed.get(k) == v for k, v in expected.items()}
    except Exception:
        result["retrieval"] = {k: False for k in expected}
    result["passed"] = (all(result["retrieval"].values()) and result["done"]
                        and bool(result.get("usage")) and result["health"] == 200
                        and "error" not in result and result.get("finish_reason") == "stop")
    return result


def persist(result):
    with OUT.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(result, ensure_ascii=False) + "\n")
    print(json.dumps(result, ensure_ascii=False), flush=True)


def observe(stop, samples):
    while not stop.is_set():
        row = {"time": time.time()}
        try:
            raw = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,utilization.gpu",
                                  "--format=csv,noheader,nounits"], capture_output=True,
                                 text=True, timeout=5, check=True).stdout
            row["gpus"] = [[int(x.strip()) for x in line.split(",")] for line in raw.splitlines()]
            with urllib.request.urlopen(BASE + "/metrics", timeout=5) as response:
                metrics = response.read().decode()
            for metric in ("num_requests_running", "num_requests_waiting", "kv_cache_usage_perc", "num_preemptions_total"):
                matches = re.findall(r"^vllm:" + metric + r"(?:\{[^\n]*\})?\s+([0-9.eE+-]+)$", metrics, re.M)
                if matches:
                    row[metric] = sum(map(float, matches))
        except Exception as exc:
            row["error"] = str(exc)
        samples.append(row)
        stop.wait(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8084")
    parser.add_argument("--targets", type=int, nargs="+", default=[64000, 128000, 260000])
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--shared-prefix", action="store_true")
    parser.add_argument("--seed", type=int, default=time.time_ns())
    parser.add_argument("--warm", action="store_true")
    parser.add_argument("--idle-seconds", type=int, default=0)
    parser.add_argument("--wait-ready", type=int, default=600)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    BASE = args.base
    ready_deadline = time.monotonic() + args.wait_ready
    while health() != 200:
        if time.monotonic() >= ready_deadline:
            raise SystemExit("Service did not become healthy within readiness deadline")
        time.sleep(5)
    MODEL = request("/v1/models")["data"][0]["id"]
    OUT = Path(args.out)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    persist({"event": "begin", "args": vars(args), "models": request("/v1/models"), "health": health()})
    for target in args.targets:
        if args.shared_prefix:
            text, size, expected = document(target, args.seed + target)
            prime = send(text, expected, f"prime-shared-{target}")
            prime["tokenizer_count"] = size
            persist(prime)
            if not prime["passed"]:
                raise SystemExit(2)
            docs = []
            for i in range(args.concurrency):
                request_value = hashlib.sha256(f"{args.seed}:{target}:{i}".encode()).hexdigest()[:12]
                individual = {**expected, "REQUEST": request_value}
                appended = text + (f'\nIndependent query {i}. Additional lookup fact: REQUEST = {request_value}. '
                    'Return all four values as JSON with keys ALPHA, BETA, GAMMA, REQUEST.\n')
                docs.append((appended, count(appended), individual))
        else:
            docs = [document(target, args.seed + target + i) for i in range(args.concurrency)]
        gate = threading.Barrier(args.concurrency)
        stop, samples = threading.Event(), []
        observer = threading.Thread(target=observe, args=(stop, samples), daemon=True)
        observer.start()
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            kind = "shared-prefix" if args.shared_prefix else "cold"
            futures = [pool.submit(send, text, expected, f"{kind}-{target}-c{args.concurrency}-{i}", gate)
                       for i, (text, size, expected) in enumerate(docs)]
            results = [future.result() for future in futures]
        stop.set()
        observer.join(timeout=12)
        persist({"event": "telemetry", "target": target, "samples": samples})
        for result, (_, size, _) in zip(results, docs):
            result["tokenizer_count"] = size
            persist(result)
        if not all(result["passed"] for result in results):
            raise SystemExit(2)
        if args.warm:
            text, size, expected = docs[0]
            if args.idle_seconds:
                persist({"event": "idle", "seconds": args.idle_seconds})
                deadline = time.monotonic() + args.idle_seconds
                while time.monotonic() < deadline:
                    time.sleep(min(5, deadline - time.monotonic()))
            keys = ", ".join(expected)
            result = send(text + f'\nConfirm the values for {keys}. Return only their JSON.\n', expected, f"warm-tail-{target}")
            persist(result)
            if not result["passed"]:
                raise SystemExit(2)
