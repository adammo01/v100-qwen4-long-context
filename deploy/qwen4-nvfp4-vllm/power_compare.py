"""功耗对比基准：同一脚本跑 decode + prefill，锁 PL 前后各跑一次
用法: python3 power_compare.py [label]
输出：decode 3 次 + prefill 2 次（不同 seed）的速度/功耗/时钟，以及当前 PL
"""
import json, time, threading, urllib.request, subprocess, sys, os
sys.path.insert(0, "/home/ubuntu")
from test_context_limits import build, BASE, MODEL

LABEL = sys.argv[1] if len(sys.argv) > 1 else "run"
DEC_N = 3
PRE_N = 2
DEC_TOK = 1200
PRE_TOK = 30000

DEC_PROMPT = ("请详细讲解大模型推理里的张量并行、流水并行、数据并行、专家并行各自解决什么问题、"
              "有什么代价、在什么规模下该选哪个，并给出显存与通信量的估算方法。不少于 1500 字。")


def gpu_state():
    cmd = ["nvidia-smi", "--query-gpu=index,power.draw,power.limit,clocks.sm,temperature.gpu,utilization.gpu",
           "--format=csv,noheader,nounits"]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout
    return [r.split(", ") for r in out.strip().split("\n") if r.strip()]


def sampler(stop, buf):
    while not stop.is_set():
        try:
            rows = gpu_state()
            if rows:
                buf.append(rows)
        except Exception:
            pass
        time.sleep(0.25)


def summarize(buf):
    gaz = {}
    for rows in buf:
        for r in rows:
            if len(r) < 6:
                continue
            i = int(r[0]); pw = float(r[1]); pl = float(r[2]); clk = int(r[3]); tmp = int(r[4]); ut = int(r[5])
            g = gaz.setdefault(i, {"pw": [], "clk": [], "tmp": [], "ut": [], "pl": pl})
            g["pw"].append(pw); g["clk"].append(clk); g["tmp"].append(tmp); g["ut"].append(ut)
    out = []
    for i in sorted(gaz):
        g = gaz[i]
        hot = [(a, b, c) for a, b, c, d in zip(g["pw"], g["clk"], g["tmp"], g["ut"]) if d > 20 or a > 60]
        if not hot:
            hot = list(zip(g["pw"], g["clk"], g["tmp"]))
        pw = [x[0] for x in hot]; clk = [x[1] for x in hot]; tmp = [x[2] for x in hot]
        out.append({"gpu": i, "pl": g["pl"], "pw_avg": round(sum(pw) / len(pw), 1), "pw_max": round(max(pw), 1),
                    "clk_avg": int(sum(clk) / len(clk)), "clk_max": max(clk), "temp_max": max(tmp)})
    return out


def timed_request(body):
    req = urllib.request.Request(BASE + ("/v1/chat/completions" if body.get("messages") else "/v1/completions"),
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    stop = threading.Event(); buf = []
    th = threading.Thread(target=sampler, args=(stop, buf), daemon=True); th.start()
    t0 = time.perf_counter(); ttft = None; usage = None; err = None
    try:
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
                    txt = ch[0].get("text") or (ch[0].get("delta") or {}).get("content") or ""
                    if txt and ttft is None:
                        ttft = time.perf_counter() - t0
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, str(e)[:150])
    total = time.perf_counter() - t0
    stop.set(); th.join(timeout=2)
    ct = (usage or {}).get("completion_tokens") or 0
    pt = (usage or {}).get("prompt_tokens") or 0
    return {"ttft": round(ttft, 2) if ttft else None, "total": round(total, 2),
            "ct": ct, "pt": pt, "err": err, "gpus": summarize(buf)}


def main():
    print("=== %s ===" % LABEL, flush=True)
    print("当前 PL:", [r[2] for r in gpu_state()], flush=True)

    decs = []
    for i in range(DEC_N):
        r = timed_request({"model": MODEL, "messages": [{"role": "user", "content": DEC_PROMPT}],
                           "max_tokens": DEC_TOK, "temperature": 0.0,
                           "stream": True, "stream_options": {"include_usage": True}})
        r["tok_s"] = round(r["ct"] / max(r["total"] - (r["ttft"] or 0), 1e-6), 1) if r["ct"] else None
        decs.append(r)
        print("decode#%d: %.1f tok/s  pw_max=%.1fW  clk_avg=%d  ttft=%.2fs"
              % (i + 1, r["tok_s"] or 0, max(g["pw_max"] for g in r["gpus"]),
                 r["gpus"][0]["clk_avg"], r["ttft"] or 0), flush=True)

    pres = []
    for i in range(PRE_N):
        text, real = build(PRE_TOK, seed=9300 + i + (int(time.time()) % 9973))
        r = timed_request({"model": MODEL, "prompt": text, "max_tokens": 8, "temperature": 0.0,
                           "stream": True, "stream_options": {"include_usage": True}})
        r["tok_s"] = round(real / r["ttft"], 0) if r["ttft"] else None
        pres.append(r)
        print("prefill#%d: %.0f tok/s  pw_max=%.1fW  clk_avg=%d  ttft=%.2fs"
              % (i + 1, r["tok_s"] or 0, max(g["pw_max"] for g in r["gpus"]),
                 r["gpus"][0]["clk_avg"], r["ttft"] or 0), flush=True)

    def agg(xs, key):
        vs = [x[key] for x in xs if x[key]]
        return round(sum(vs) / len(vs), 1) if vs else None

    print(json.dumps({
        "label": LABEL,
        "pl_w": max(g["pl"] for g in decs[0]["gpus"]),
        "decode_tok_s": agg(decs, "tok_s"),
        "decode_pw_max": round(max(max(g["pw_max"] for g in x["gpus"]) for x in decs), 1),
        "decode_clk_avg": round(sum(x["gpus"][0]["clk_avg"] for x in decs) / len(decs)),
        "prefill_tok_s": agg(pres, "tok_s"),
        "prefill_pw_max": round(max(max(g["pw_max"] for g in x["gpus"]) for x in pres), 1),
        "prefill_clk_avg": round(sum(x["gpus"][0]["clk_avg"] for x in pres) / len(pres)),
        "temp_max": max(g["temp_max"] for x in decs + pres for g in x["gpus"]),
        "errors": [x["err"] for x in decs + pres if x["err"]],
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
