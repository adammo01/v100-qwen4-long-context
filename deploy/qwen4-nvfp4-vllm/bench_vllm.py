import json, time, threading, urllib.request, statistics, sys

BASE = "http://127.0.0.1:8084"
MODEL = "Qwen4-35B-A3B-NVFP4"


def chat(prompt, max_tokens=512):
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    req = urllib.request.Request(
        BASE + "/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    ttft = None
    ct = None
    with urllib.request.urlopen(req, timeout=900) as r:
        for raw in r:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                d = json.loads(data)
            except Exception:
                continue
            if d.get("usage"):
                ct = d["usage"].get("completion_tokens")
            chs = d.get("choices") or []
            if chs:
                delta = chs[0].get("delta") or {}
                txt = delta.get("content") or delta.get("reasoning_content") or ""
                if txt and ttft is None:
                    ttft = time.perf_counter() - t0
    total = time.perf_counter() - t0
    return ttft, total, ct


def one(idx, results, max_tokens):
    p = f"第{idx}次请求。请用中文写一段约 500 字的说明，介绍分布式推理里张量并行的原理与限制，要求分点陈述。"
    try:
        ttft, total, ct = chat(p, max_tokens)
        dec = (ct - 1) / max(total - (ttft or 0), 1e-6) if ct else 0
        results.append((ttft, total, ct, dec))
    except Exception as e:
        results.append((None, None, None, f"ERR:{e}"))


def run(conc, max_tokens=512):
    results = []
    ths = [threading.Thread(target=one, args=(i, results, max_tokens)) for i in range(conc)]
    t0 = time.perf_counter()
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    wall = time.perf_counter() - t0
    ok = [r for r in results if r[2]]
    if not ok:
        print(f"C={conc}: 全部失败 {results[:1]}")
        return
    toks = sum(r[2] for r in ok)
    decs = [r[3] for r in ok]
    ttfts = [r[0] for r in ok if r[0]]
    print(
        f"C={conc}: 总 {toks} tok / {wall:.2f}s → 聚合 {toks/wall:.1f} tok/s | "
        f"单路解码 均{statistics.mean(decs):.1f} 峰值{max(decs):.1f} tok/s | "
        f"TTFT 均{statistics.mean(ttfts)*1000:.0f}ms" if ttfts else ""
    )


print("=== warmup ===")
chat("你好，请用一句话介绍你自己。", 32)

for c in [1, 2, 4, 8]:
    run(c)
