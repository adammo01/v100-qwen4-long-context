"""Matched synthetic SSE probes; no production configuration writes."""
import argparse
import concurrent.futures
import json
import time
import urllib.request
import urllib.error
from pathlib import Path

MODEL = "Qwen4-35B-A3B-NVFP4"
PREFIX = ""


def run(thinking, index):
    body = {
        "model": MODEL,
        "messages": [{"role": "user", "content": PREFIX +
            "Write a detailed numbered guide to testing a database backup and restore. "
            "Discuss checksums, transactions and recovery. Continue with concrete examples."}],
        "temperature": 0, "seed": 42, "max_tokens": 512, "min_tokens": 512,
        "chat_template_kwargs": ({"enable_thinking": True, "reasoning_effort": "high"}
                                 if thinking else {"enable_thinking": False}),
        "stream": True, "stream_options": {"include_usage": True},
    }
    req = urllib.request.Request(args.base + "/v1/chat/completions",
        data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    start = time.perf_counter()
    result = {"thinking": thinking, "index": index, "done": False,
              "reasoning_chars": 0, "content_chars": 0, "ttft_s": None}
    chunks = []
    try:
        response = urllib.request.urlopen(req, timeout=600)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(exc.read().decode()) from exc
    with response:
        for line in response:
            if not line.startswith(b"data:"):
                continue
            value = line[5:].strip()
            if value == b"[DONE]":
                result["done"] = True
                break
            item = json.loads(value)
            if item.get("error"):
                raise RuntimeError(item["error"])
            if item.get("usage"):
                result["usage"] = item["usage"]
            for choice in item.get("choices", []):
                delta = choice.get("delta", {})
                assert not (delta.get("reasoning") and delta.get("reasoning_content")), delta
                reason = delta.get("reasoning_content") or delta.get("reasoning") or ""
                content = delta.get("content") or ""
                if (reason or content) and result["ttft_s"] is None:
                    result["ttft_s"] = time.perf_counter() - start
                result["reasoning_chars"] += len(reason)
                result["content_chars"] += len(content)
                chunks.append(reason + content)
    result["elapsed_s"] = time.perf_counter() - start
    count = result.get("usage", {}).get("completion_tokens", 0)
    result["decode_tps"] = (count - 1) / (result["elapsed_s"] - result["ttft_s"])
    result["passed"] = result["done"] and count == 512 and (
        not thinking or result["reasoning_chars"] > 0)
    result["text"] = "".join(chunks)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8084")
    parser.add_argument("--out", required=True)
    parser.add_argument("--context-target", type=int, default=0)
    parser.add_argument("--high-only", action="store_true")
    parser.add_argument("--single-only", action="store_true")
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.context_target:
        import sys
        sys.path.insert(0, '/home/ubuntu/qwen4-longctx-qualification-20261205')
        import qualify as q
        q.BASE, q.MODEL = args.base, MODEL
        PREFIX = q.document(args.context_target, 2026121001 + args.context_target)[0] + '\n'
    results = []
    for thinking in ((True,) if args.high_only else (False, True)):
        for i in range(args.repeats):
            result = run(thinking, i)
            results.append(result)
            Path(args.out).write_text(json.dumps(results, indent=2))
            print(json.dumps({k: v for k, v in result.items() if k != "text"}), flush=True)
    if args.single_only:
        assert all(r['passed'] for r in results)
        raise SystemExit(0)
    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        pair = list(pool.map(lambda i: run(True, i), range(2)))
    results.append({"concurrency": 2, "wall_s": time.perf_counter() - started,
                    "results": pair})
    Path(args.out).write_text(json.dumps(results, indent=2))
    assert all(r["passed"] for r in results[:-1]) and all(r["passed"] for r in pair)
