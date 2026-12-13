"""采样一次长 decode 期间的真实功耗/频率/温度
用途：判断锁功耗(PL)会不会影响 decode 速度
用法: python3 sample_power.py [max_tokens]
"""
import json, time, threading, urllib.request, subprocess, sys

BASE = "http://127.0.0.1:8084"
MODEL = "Qwen4-35B-A3B-NVFP4"
MAXTOK = int(sys.argv[1]) if len(sys.argv) > 1 else 1500

PROMPT = ("请详细讲解大模型推理里的张量并行、流水并行、数据并行、专家并行各自解决什么问题、"
          "有什么代价、在什么规模下该选哪个，并给出显存与通信量的估算方法。不少于 1500 字。")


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
        time.sleep(0.3)


def main():
    body = {"model": MODEL,
            "messages": [{"role": "user", "content": PROMPT}],
            "max_tokens": MAXTOK, "temperature": 0.0,
            "stream": True, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(BASE + "/v1/chat/completions",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    stop = threading.Event(); buf = []
    th = threading.Thread(target=sample, args=(stop, buf), daemon=True); th.start()
    t0 = time.perf_counter(); ttft = None; usage = None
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
            if j.get("usage"):
                usage = j["usage"]
            ch = j.get("choices") or []
            if ch:
                dl = ch[0].get("delta") or {}
                if (dl.get("content") or dl.get("reasoning_content")) and ttft is None:
                    ttft = time.perf_counter() - t0
    total = time.perf_counter() - t0
    stop.set(); th.join(timeout=2)

    ct = (usage or {}).get("completion_tokens") or 0
    pt = (usage or {}).get("prompt_tokens") or 0
    gen_s = max(total - (ttft or 0), 1e-6)
    print(json.dumps({
        "prompt_tokens": pt, "completion_tokens": ct,
        "ttft_s": round(ttft, 2) if ttft else None,
        "total_s": round(total, 2),
        "decode_tok_s": round(ct / gen_s, 1),
    }, ensure_ascii=False))

    # 统计
    gaz = {}
    for rows in buf:
        for r in rows:
            if len(r) < 5:
                continue
            i = int(r[0]); pw = float(r[1]); clk = int(r[2]); tmp = int(r[3]); ut = int(r[4])
            g = gaz.setdefault(i, {"pw": [], "clk": [], "tmp": [], "ut": []})
            g["pw"].append(pw); g["clk"].append(clk); g["tmp"].append(tmp); g["ut"].append(ut)
    print("samples=%d  span=%.1fs" % (len(buf), len(buf) * 0.3))
    for i in sorted(gaz):
        g = gaz[i]
        # 只统计负载段（util>20% 或 power>60W）
        hot = [(pw_, clk_, tmp_) for pw_, clk_, tmp_, ut_ in
               zip(g["pw"], g["clk"], g["tmp"], g["ut"]) if ut_ > 20 or pw_ > 60]
        if not hot:
            hot = list(zip(g["pw"], g["clk"], g["tmp"]))
        pw = [x[0] for x in hot]; clk = [x[1] for x in hot]; tmp = [x[2] for x in hot]
        print("GPU%d 负载段: power avg %.1f max %.1f W | clock avg %d max %d MHz | temp max %d C | 全段 util max %d%%"
              % (i, sum(pw) / len(pw), max(pw), sum(clk) / len(clk), max(clk), max(tmp), max(g["ut"])))


if __name__ == "__main__":
    main()
