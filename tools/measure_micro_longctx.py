#!/usr/bin/env python3
"""关键验证：长 prompt 下两段式 micro 是否可用（第二段能否吃到前缀缓存）。

Agent 真实 prompt 是几万 token。若第二段要重新 prefill 全部，
micro 档的增量成本就变成 +15 秒，方案直接作废。
"""
import json, time, urllib.request

FILLER = " ".join("line%d 这是一段用于填充上下文的说明文字，包含编号以便区分位置。" % i
                  for i in range(700))   # 目标 ~15-25K token

Q = "\n\n---\n以上是项目上下文。现在回答：一个 Python 服务报 KeyError: 'sig'，" \
    "出错行 st[\"sig\"] = sig，初始化 STATE.setdefault(key, {})[\"gate\"] = 1。" \
    "最可能的根因是什么？给 1 条验证命令。"

PROMPT = FILLER + Q


def call(url, body, timeout=300):
    body = dict(body, stream=True, stream_options={"include_usage": True})
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    ttft, rc, ac, usage = None, [], [], None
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
                        if ttft is None:
                            ttft = time.time() - t0
                        ac.append(c)
    except Exception as e:
        return {"err": str(e)[:100], "wall": time.time() - t0,
                "ttft": None, "r": "", "a": "", "u": {}}
    return {"err": None, "wall": time.time() - t0, "ttft": ttft,
            "r": "".join(rc), "a": "".join(ac), "u": usage or {}}


url = "http://127.0.0.1:8082/v1/chat/completions"

print("=== 1. 单段不思考（基线）===")
b = call(url, {"model": "qwen3.8-27b", "messages": [{"role": "user", "content": PROMPT}],
               "max_tokens": 600, "temperature": 0.3, "enable_thinking": False})
print("  prompt_tokens=%s  ttft=%.2fs  wall=%.2fs"
      % (b["u"].get("prompt_tokens"), b["ttft"] or 0, b["wall"]))
base_ttft = b["ttft"] or 0

print("=== 2. micro 第一段（只买思考 120 tok）===")
s1 = call(url, {"model": "qwen3.8-27b", "messages": [{"role": "user", "content": PROMPT}],
                "max_tokens": 120, "temperature": 0.3, "enable_thinking": True})
print("  ttft=%.2fs  wall=%.2fs  思考=%d字"
      % (s1["ttft"] or 0, s1["wall"], len(s1["r"])))
th = s1["r"]

print("=== 3. micro 第二段（带思考，要答案）===")
s2 = call(url, {"model": "qwen3.8-27b", "messages": [
    {"role": "user", "content": PROMPT},
    {"role": "user", "content": "你刚才的思考（可能被截断）：\n\n%s\n\n---\n"
                               "不要展开思考，直接给最终答案。" % th}],
    "max_tokens": 600, "temperature": 0.3, "enable_thinking": False})
print("  prompt_tokens=%s  ttft=%.2fs  wall=%.2fs"
      % (s2["u"].get("prompt_tokens"), s2["ttft"] or 0, s2["wall"]))
print("  答案:", (s2["a"] or "(空)")[:180].replace("\n", " "))

total = s1["wall"] + s2["wall"]
print()
print("=" * 62)
print("单段不思考        %.2fs" % b["wall"])
print("micro 两段合计    %.2fs  (思考段 %.2fs + 答案段 %.2fs)"
      % (total, s1["wall"], s2["wall"]))
print("增量成本          +%.2fs" % (total - b["wall"]))
print("第二段 TTFT       %.2fs  （若接近第一段说明缓存没命中）" % (s2["ttft"] or 0))
print("=" * 62)
