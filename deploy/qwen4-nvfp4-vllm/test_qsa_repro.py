"""复现 QSA cuBLAS 分支的 OOM 场景
场景：先灌长前缀(100K)进 prefix cache，再发「长 prompt 但只有小尾巴未命中」的请求
→ rows 小、columns 长，旧代码一次性分配 rows×columns×4B 的 FP32 logits 而 OOM。
用法: python3 test_qsa_repro.py
"""
import json, time, urllib.request, os, sys
from test_context_limits import build, ntok, chunk, BASE, MODEL

def send(text, max_tokens, tag, timeout=1800):
    body = {"model": MODEL, "prompt": text, "max_tokens": max_tokens,
            "temperature": 0.0, "stream": True, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(BASE + "/v1/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter(); ttft = None; usage = None; err = None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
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
        err = "%s: %s" % (type(e).__name__, str(e)[:200])
    total = time.perf_counter() - t0
    pt = (usage or {}).get("prompt_tokens")
    hit = (usage or {}).get("prompt_cache_hit_tokens")
    rec = dict(tag=tag, prompt_tokens=pt, cache_hit=hit,
               ttft=(round(ttft, 2) if ttft else None), total=round(total, 1), err=err)
    print(json.dumps(rec, ensure_ascii=False), flush=True)
    os.system("curl -s -o /dev/null -w '  health=%{http_code}\\n' -m 3 localhost:8084/health")
    return rec

LEN = int(os.environ.get("LEN", "100000"))
text_a, na = build(LEN, seed=7001)
print("A 实际 tokens:", na, flush=True)
send(text_a, 8, "A-灌前缀")

# B = A 的全部内容 + 一小段新尾巴 → 前缀全命中，只有尾部需算
text_b = text_a + "\n\n补充材料：\n" + chunk(12, 7002)
nb = ntok(text_b)
print("B 实际 tokens:", nb, "（增量约", nb - na, "）", flush=True)
send(text_b, 64, "B-长KV小rows")

# C 再来一次，确认不是偶然
text_c = text_b + "\n\n再补充：\n" + chunk(6, 7003)
nc = ntok(text_c)
print("C 实际 tokens:", nc, "（增量约", nc - nb, "）", flush=True)
send(text_c, 64, "C-长KV小rows再复现")
