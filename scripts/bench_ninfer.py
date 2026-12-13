"""ninfer 基准测试：真实 HTTP 路径，测 prefill/decode 吞吐与并发行为。

用法: python bench_ninfer.py [并发数] [max_tokens]
"""
import json
import sys
import threading
import time
import urllib.request

API = "http://192.168.1.53:8080/v1/chat/completions"
MODEL = "qwen3.8-27b"

N = int(sys.argv[1]) if len(sys.argv) > 1 else 1
MAXTOK = int(sys.argv[2]) if len(sys.argv) > 2 else 512
PROMPT = ("写一段约 400 字的连贯说明文字，主题是内存与硬盘的区别。要求：不分点、不列标题、"
          "用完整段落，连续写满，不要提前收尾。")

res = []
lock = threading.Lock()
t0 = time.time()


def one(i):
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "user", "content": PROMPT}],
        "max_tokens": MAXTOK,
    }).encode()
    req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json"})
    st = time.time() - t0
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            d = json.loads(r.read().decode())
        rec = {"i": i, "start": st, "end": time.time() - t0,
               "dur": time.time() - t0 - st,
               "ct": d.get("usage", {}).get("completion_tokens"),
               "pt": d.get("usage", {}).get("prompt_tokens"),
               "fin": d["choices"][0].get("finish_reason"),
               "err": None}
    except Exception as exc:  # noqa: BLE001
        rec = {"i": i, "start": st, "end": time.time() - t0, "dur": time.time() - t0 - st,
               "ct": None, "pt": None, "fin": None, "err": f"{type(exc).__name__}: {exc}"}
    with lock:
        res.append(rec)


ts = [threading.Thread(target=one, args=(i,)) for i in range(N)]
[t.start() for t in ts]
[t.join() for t in ts]
wall = time.time() - t0

res.sort(key=lambda r: r["i"])
for r in res:
    print(f"  req{r['i']}: {r['dur']:.2f}s | prompt={r['pt']} | gen={r['ct']} | "
          f"{r['fin']} | {r['err'] or ''}")
tot = sum(r["ct"] or 0 for r in res)
print(f"N={N} max_tokens={MAXTOK} 墙钟 {wall:.2f}s | 总生成 {tot} tokens | "
      f"聚合 {tot/wall:.1f} tok/s | 单路延迟 {sum(r['dur'] for r in res)/len(res):.2f}s")
if N > 1:
    durs = [r["dur"] for r in res]
    print(f"  最长/最短 = {max(durs)/min(durs):.2f}（≈1 表示并行，≈N 表示串行排队）")
