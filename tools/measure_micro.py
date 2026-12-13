#!/usr/bin/env python3
"""零成本微思考：不额外发请求，只在指令里强制「先写一行判断依据，再给答案」。

对比：
  A 纯不思考
  B 不思考 + 一行依据（把思考显式挤出来，但不进 reasoning 通道）
  C 两段式 micro120（要额外一次请求）
用真正需要推理的题（不思考会判错的那种）来分辨。
"""
import json, time, urllib.request

HARD = [
    ("一个 Python 服务报 KeyError: 'sig'，出错行 st[\"sig\"] = sig，"
     "初始化 STATE.setdefault(key, {})[\"gate\"] = 1。判断最可能的根因，给 1 条验证命令。",
     ["__setitem__", "不是普通", "非字典", "自定义", "只读", "Mapping", "映射"]),
    ("两个候选方案：A 单卡跑 27B 量化模型，B 双卡 TP2 跑同一模型。"
     "实测 B 的 decode 更快但 prefill 没变。为什么 prefill 没变？",
     ["算力", "compute", "带宽", "memory", "线性层", "通信", "tp", "并行"]),
    ("日志显示 8 个并发请求里 4 个 TTFT 是 15 秒，另外 4 个是 1 秒。"
     "最可能的原因是什么？",
     ["并发", "槽", "排队", "队列", "max-concurrency", "限", "slot"]),
]

LINE = "\n\n先写一行「判断依据：」，然后立即给出答案。不要展开分析。"


def call(url, body, timeout=150):
    body = dict(body, stream=True, stream_options={"include_usage": True})
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    rc, ac, usage = [], [], None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw in r:
                if not raw.startswith(b"data:"):
                    continue
                p = raw[5:].strip()
                if p == b"[DONE]":
                    break
                try:
                    o = json.loads(p)
                except Exception:
                    continue
                if o.get("usage"):
                    usage = o["usage"]
                for ch in o.get("choices", []):
                    d = ch.get("delta") or {}
                    x = d.get("reasoning_content") or d.get("reasoning")
                    c = d.get("content")
                    if x:
                        rc.append(x)
                    if c:
                        ac.append(c)
    except Exception as e:
        return {"err": str(e)[:80], "wall": time.time() - t0, "r": "", "a": ""}
    return {"err": None, "wall": time.time() - t0, "r": "".join(rc), "a": "".join(ac)}


def run(url, q, mode):
    t0 = time.time()
    if mode == "A":
        s = call(url, {"model": "qwen3.8-27b", "messages": [{"role": "user", "content": q}],
                       "max_tokens": 800, "temperature": 0.3, "enable_thinking": False})
        return {"wall": time.time() - t0, "ans": s["a"], "think": 0}
    if mode == "B":
        s = call(url, {"model": "qwen3.8-27b",
                       "messages": [{"role": "user", "content": q + LINE}],
                       "max_tokens": 800, "temperature": 0.3, "enable_thinking": False})
        return {"wall": time.time() - t0, "ans": s["a"], "think": 0}
    # C: 两段式
    s1 = call(url, {"model": "qwen3.8-27b", "messages": [{"role": "user", "content": q}],
                    "max_tokens": 120, "temperature": 0.3, "enable_thinking": True})
    th = s1["r"]
    s2 = call(url, {"model": "qwen3.8-27b", "messages": [
        {"role": "user", "content": q},
        {"role": "user", "content": "你刚才的思考（可能被截断）：\n\n%s\n\n---\n"
                                   "不要展开思考，直接给最终答案。" % th}],
        "max_tokens": 600, "temperature": 0.3, "enable_thinking": False})
    return {"wall": time.time() - t0, "ans": s2["a"], "think": len(th)}


url = "http://127.0.0.1:8082/v1/chat/completions"
print("%-6s %-22s %-22s %-22s" % ("题", "A 纯不思考", "B 一行依据", "C micro120"))
print("-" * 78)
agg = {"A": [0, 0.0], "B": [0, 0.0], "C": [0, 0.0]}
for i, (q, keys) in enumerate(HARD, 1):
    line = "%-6s" % ("Q%d" % i)
    for m in ("A", "B", "C"):
        r = run(url, q, m)
        ok = any(k.lower() in (r["ans"] or "").lower() for k in keys)
        agg[m][0] += 1 if ok else 0
        agg[m][1] += r["wall"]
        line += " %-22s" % ("%s %.1fs %dtok" % ("✓" if ok else "✗", r["wall"], r["think"]))
    print(line)
print("-" * 78)
for m, name in (("A", "纯不思考"), ("B", "一行依据"), ("C", "micro120")):
    print("%-10s 正确 %d/%d  平均 %.2fs" % (name, agg[m][0], len(HARD), agg[m][1] / len(HARD)))
