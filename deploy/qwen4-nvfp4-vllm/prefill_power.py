"""采样长 prefill 期间的功耗峰值
锁 PL 唯一会削掉的是 prefill（decode 只到 185W）。先测 prefill 真实峰值。
用法: python3 prefill_power.py [tokens]
"""
import json, time, threading, urllib.request, subprocess, sys, os
sys.path.insert(0, "/home/ubuntu")
from test_context_limits import build, BASE, MODEL


def sample(stop, buf):
    cmd = ["nvidia-smi", "--query-gpu=index,power.draw,clocks.sm,temperature.gpu,utilization.gpu",
           "--format=csv,noheader,nounits"]
    while not stop.is_set():
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout
            rows = [r.split(", ") for r in out.strip().split("\n") if r.strip()]
            if rows:
                buf.append(rows)
        except Exception:
            pass
        time.sleep(0.25)


def main():
    target = int(sys.argv[1]) if len(sys.argv) > 1 else 30000
    text, real = build(target, seed=int(os.environ.get("SEED", "9101")))
    print("prompt tokens =", real, flush=True)
    body = {"model": MODEL, "prompt": text, "max_tokens": 8, "temperature": 0.0,
            "stream": True, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(BASE + "/v1/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    stop = threading.Event(); buf = []
    th = threading.Thread(target=sample, args=(stop, buf), daemon=True); th.start()
    t0 = time.perf_counter(); ttft = None
    with urllib.request.urlopen(req, timeout=1800) as r:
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
            ch = j.get("choices") or []
            if ch and (ch[0].get("text") or "") and ttft is None:
                ttft = time.perf_counter() - t0
    total = time.perf_counter() - t0
    stop.set(); th.join(timeout=2)
    print(json.dumps({"prompt_tokens": real, "ttft_s": round(ttft, 2) if ttft else None,
                      "prefill_tok_s": round(real / ttft, 0) if ttft else None,
                      "total_s": round(total, 2)}, ensure_ascii=False))
    gaz = {}
    for rows in buf:
        for r in rows:
            if len(r) < 5:
                continue
            i = int(r[0]); pw = float(r[1]); clk = int(r[2]); tmp = int(r[3]); ut = int(r[4])
            g = gaz.setdefault(i, {"pw": [], "clk": [], "tmp": [], "ut": []})
            g["pw"].append(pw); g["clk"].append(clk); g["tmp"].append(tmp); g["ut"].append(ut)
    for i in sorted(gaz):
        g = gaz[i]
        hot = [(pw_, clk_, tmp_) for pw_, clk_, tmp_, ut_ in
               zip(g["pw"], g["clk"], g["tmp"], g["ut"]) if ut_ > 20 or pw_ > 60]
        if not hot:
            hot = list(zip(g["pw"], g["clk"], g["tmp"]))
        pw = [x[0] for x in hot]; clk = [x[1] for x in hot]; tmp = [x[2] for x in hot]
        print("GPU%d 负载段: power avg %.1f max %.1f W | clock avg %d min %d max %d MHz | temp max %d C"
              % (i, sum(pw) / len(pw), max(pw), sum(clk) / len(clk), min(clk), max(clk), max(tmp)))


if __name__ == "__main__":
    main()
