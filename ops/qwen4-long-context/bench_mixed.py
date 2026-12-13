"""Measure whether a short request can finish during a cold long prefill."""
import argparse
import concurrent.futures
import threading
import time
import qualify as q


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8084")
    parser.add_argument("--target", type=int, default=260000)
    parser.add_argument("--seed", type=int, default=time.time_ns())
    parser.add_argument("--delay", type=float, default=5)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    q.BASE = args.base
    q.MODEL = q.request("/v1/models")["data"][0]["id"]
    q.OUT = q.Path(args.out)
    text, size, expected = q.document(args.target, args.seed)
    stop, samples = threading.Event(), []
    observer = threading.Thread(target=q.observe, args=(stop, samples), daemon=True)
    observer.start()
    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        long_future = pool.submit(q.send, text, expected, "mixed-long")
        time.sleep(args.delay)
        short_started = time.perf_counter() - started
        short = q.send('Compute 17 * 23. Return only a JSON object with key "product" and its numeric value.', {"product": 391}, "mixed-short")
        short_completed = time.perf_counter() - started
        long = long_future.result()
    stop.set()
    observer.join(timeout=12)
    long["tokenizer_count"] = size
    q.persist({"args": vars(args), "models": q.request("/v1/models"),
        "long": long, "short": short, "short_started_s": short_started,
        "short_completed_s": short_completed,
        "short_finished_before_long_first_token": bool(long["first_token_s"] and short_completed < long["first_token_s"]),
        "samples": samples, "health": q.health()})
    if not long["passed"] or not short["passed"]:
        raise SystemExit(2)
