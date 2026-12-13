"""长上下文并发测试：N 路同时发各自不同的超长 prompt（不同 seed，避免前缀缓存共享）
用法: python3 test_conc_long.py 262144 2
"""
import json, sys, time, threading, urllib.request, os
from test_context_limits import build, BASE, MODEL, gpu_peak

MAXTOK = int(os.environ.get("MAXTOK", "64"))


SEEDBASE = int(os.environ.get("SEEDBASE", "1000"))

def one(idx, target, out):
    text, real = build(target, seed=SEEDBASE + idx)
    body = {"model": MODEL, "prompt": text, "max_tokens": MAXTOK, "temperature": 0.0,
            "stream": True, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(BASE + "/v1/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter(); ttft = None; usage = None; err = None
    try:
        with urllib.request.urlopen(req, timeout=7200) as r:
            for raw in r:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                d = line[5:].strip()
                if d == "[DONE]":
                    break
                try:
                    j = json.loads(d)
                except Exception:
                    continue
                if j.get("usage"):
                    usage = j["usage"]
                ch = j.get("choices") or []
                if ch and (ch[0].get("text") or "") and ttft is None:
                    ttft = time.perf_counter() - t0
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, str(e)[:250])
    total = time.perf_counter() - t0
    out[idx] = dict(real=real, ttft=(round(ttft, 2) if ttft else None),
                    total=round(total, 1), usage=usage, err=err)


def main(target, n):
    out = {}
    ths = [threading.Thread(target=one, args=(i, target, out)) for i in range(n)]
    t0 = time.perf_counter()
    peak = [0]
    def watch():
        while any(t.is_alive() for t in ths):
            peak[0] = max(peak[0], gpu_peak()); time.sleep(0.2)
    for t in ths:
        t.start()
    w = threading.Thread(target=watch, daemon=True); w.start()
    for t in ths:
        t.join()
    wall = time.perf_counter() - t0
    tok = sum(v["real"] for v in out.values())
    print(json.dumps(dict(target=target, n=n, wall=round(wall, 1), gpu_peak_mib=peak[0],
                          agg_prefill_tps=round(tok / wall, 0),
                          results=[out[k] for k in sorted(out)]), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 2)
