"""Fixed-output SSE benchmark; reports request throughput and decode separately."""
import argparse
import concurrent.futures
import json
import threading
import time
import urllib.request
import qualify as q


def run_one(index, gate, tokens):
    prompt = PREFIX + f"\nRequest {time.time_ns()}-{index}. Write an extensive numbered technical guide to database indexing. Keep writing detailed examples."
    body = {**q.payload(prompt),
        "max_tokens": tokens, "min_tokens": tokens, "temperature": 0,
        "stream": True, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(q.BASE + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    gate.wait()
    started = time.perf_counter()
    result = {"index": index, "ttft_s": None, "done": False, "text_chars": 0, "text_sample": ""}
    try:
        with urllib.request.urlopen(req, timeout=600) as response:
            for line in response:
                if not line.startswith(b"data:"):
                    continue
                value = line[5:].strip()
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
                    result["text_chars"] += len(content)
                    result["text_sample"] = (result["text_sample"] + content)[:800]
                    if choice.get("finish_reason"):
                        result["finish_reason"] = choice["finish_reason"]
                    if any(delta.get(k) for k in ("content", "reasoning_content", "reasoning")) and result["ttft_s"] is None:
                        result["ttft_s"] = time.perf_counter() - started
        result["elapsed_s"] = time.perf_counter() - started
        count = result.get("usage", {}).get("completion_tokens", 0)
        if result["ttft_s"] is not None:
            result["decode_tps"] = (count - 1) / max(.000001, result["elapsed_s"] - result["ttft_s"])
        result["passed"] = result["done"] and count == tokens and result["ttft_s"] is not None
    except Exception as exc:
        result.update(error=str(exc), passed=False)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8084")
    parser.add_argument("--concurrency", nargs="+", type=int, default=[1, 2, 4])
    parser.add_argument("--tokens", type=int, default=512)
    parser.add_argument("--context-target", type=int, default=0)
    parser.add_argument("--seed", type=int, default=2026120502)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    q.BASE = args.base
    q.MODEL = q.request("/v1/models")["data"][0]["id"]
    q.OUT = q.Path(args.out)
    PREFIX = q.document(args.context_target, args.seed + args.context_target)[0] if args.context_target else ""
    for concurrency in args.concurrency:
        gate = threading.Barrier(concurrency)
        stop, samples = threading.Event(), []
        observer = threading.Thread(target=q.observe, args=(stop, samples), daemon=True)
        observer.start()
        started = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = [pool.submit(run_one, i, gate, args.tokens) for i in range(concurrency)]
            results = [f.result() for f in futures]
        elapsed = time.perf_counter() - started
        stop.set()
        observer.join(timeout=12)
        q.persist({"concurrency": concurrency, "context_target": args.context_target,
            "min_output_tokens": args.tokens, "wall_s": elapsed,
            "request_aggregate_tps": sum(r.get("usage", {}).get("completion_tokens", 0) for r in results) / elapsed,
            "results": results, "samples": samples, "health": q.health()})
        if not all(r["passed"] for r in results):
            raise SystemExit(2)
