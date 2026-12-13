"""验证 8770 在真实请求下能报出实时 token 速度。

同时段对照三方口径：
  1) 8770 /api/snapshot 的 engine.decode（监控页读数）
  2) 直连 vLLM /metrics 的 generation_tokens 差分（真值）
  3) 客户端自己数的流式 chunk 数（端到端）
"""
import json, threading, time, urllib.request

VLLM = "http://127.0.0.1:8084"
MON = "http://127.0.0.1:8770"
MODEL = "Qwen4-35B-A3B-NVFP4"

mon_samples = []
stop = {"v": False}


def sample_mon():
    while not stop["v"]:
        try:
            with urllib.request.urlopen(MON + "/api/snapshot", timeout=3) as r:
                d = json.loads(r.read().decode())
            e = d.get("engine") or {}
            mon_samples.append((round(time.time(), 2), e.get("kind"), e.get("decode"),
                                e.get("prefill"), e.get("active"), e.get("kv")))
        except Exception as ex:
            mon_samples.append((round(time.time(), 2), "ERR", str(ex)[:40], None, None, None))
        time.sleep(1.0)


def metrics():
    try:
        with urllib.request.urlopen(VLLM + "/metrics", timeout=3) as r:
            t = r.read().decode("utf-8", "replace")
    except Exception:
        return None
    out = {}
    for ln in t.splitlines():
        if not ln or ln[0] == "#":
            continue
        try:
            n, rest = ln.split("{", 1)
            out[n.strip()] = out.get(n.strip(), 0.0) + float(rest.rsplit("}", 1)[1].strip())
        except Exception:
            pass
    return out


def real_request():
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content":
                      "请详细解释 vLLM 的 PagedAttention 如何减少显存碎片，"
                      "并对比它与传统 KV cache 的差异，约 700 字，分点陈述。"}],
        "max_tokens": 700, "temperature": 0.0, "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(VLLM + "/v1/chat/completions",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    chunks = 0
    ct = None
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=600) as r:
        for raw in r:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            body = line[5:].strip()
            if body == "[DONE]":
                break
            try:
                d = json.loads(body)
            except Exception:
                continue
            if d.get("usage"):
                ct = d["usage"].get("completion_tokens")
            ch = d.get("choices") or []
            if ch:
                dl = ch[0].get("delta") or {}
                if dl.get("content"):
                    chunks += 1
    return chunks, ct, time.perf_counter() - t0


th = threading.Thread(target=sample_mon, daemon=True)
th.start()
time.sleep(1.2)

m0 = metrics()
t0 = time.perf_counter()
chunks, ct, wall = real_request()
t1 = time.perf_counter()
m1 = metrics()
stop["v"] = True
time.sleep(0.3)

print("=" * 78)
print("客户端端到端")
print("=" * 78)
print(f"  流式 chunk={chunks}  completion_tokens={ct}  墙钟={wall:.2f}s  "
      f"端到端={((ct or 0)/wall):.1f} tok/s")

if m0 and m1:
    dg = m1.get("vllm:generation_tokens_total", 0) - m0.get("vllm:generation_tokens_total", 0)
    dp = m1.get("vllm:prompt_tokens_total", 0) - m0.get("vllm:prompt_tokens_total", 0)
    print()
    print("=" * 78)
    print("vLLM /metrics 同窗口差分（应≈客户端口径）")
    print("=" * 78)
    print(f"  Δgeneration={dg:.0f}  Δprompt={dp:.0f}  窗口={t1-t0:.2f}s")
    print(f"  生成速率={dg/(t1-t0):.1f} tok/s   prefill 速率={dp/(t1-t0):.0f} tok/s")

print()
print("=" * 78)
print("8770 监控帧（每秒一帧）")
print("=" * 78)
print(f"  {'ts':>12} {'kind':>6} {'decode':>8} {'prefill':>9} {'active':>7} {'kv%':>7}")
for s in mon_samples:
    ts, kind, dec, pre, act, kv = s
    print(f"  {ts:>12} {str(kind):>6} {str(dec):>8} {str(pre):>9} {str(act):>7} {str(kv):>7}")

vals = [s[2] for s in mon_samples if isinstance(s[2], (int, float))]
if vals:
    print()
    print(f"  监控帧 decode：max={max(vals):.1f}  非零帧={sum(1 for v in vals if v>0)}/{len(vals)}")
