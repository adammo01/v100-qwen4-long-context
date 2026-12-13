#!/usr/bin/env python3
"""多题验证「微思考」档位稳定性：不思考 / 预算120 / 预算300 / low 四档横向比。

题目取自 Agent 真实判断场景（不是数学题），每题附关键词判分，避免人工主观。
"""
import json, time, urllib.request

# (题目, 正确答案关键词列表，命中任一即算对)
TASKS = [
    ("线上服务返回 502，Nginx 日志显示 upstream timed out。应该先查什么？"
     "只给一条命令。", ["ps", "journalctl", "ss -", "curl", "systemctl status"]),
    ("一个后台任务连续 3 次失败，错误都是 timeout。第 4 次要不要原样重试？"
     "回答 要 或 不要，并给一句理由。", ["不要", "不该", "不应", "别"]),
    ("数据库磁盘使用率 91%，其中 ~/models/inkling 占 16G 且可删除。"
     "先删还是先扩？一句话结论。", ["删"]),
    ("接口 P99 从 200ms 涨到 900ms，但 CPU 只有 20%，磁盘 io wait 很高。"
     "最可能的原因是什么？", ["io", "磁盘", "swap", "写"]),
    ("代码里 `for i in range(len(lst))` 访问 lst[i]，同时循环内会 remove 元素。"
     "有什么问题？", ["越界", "跳过", "漏", "索引", "IndexError", "错位"]),
    ("两台机器时间相差 5 分钟，JWT 校验偶发失败。根因指向什么？",
     ["时间", "时钟", "ntp", "同步", "clock"]),
]


def call(url, body, timeout=120):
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
        return {"err": str(e)[:80], "wall": time.time() - t0, "r": "", "a": "", "u": {}}
    return {"err": None, "wall": time.time() - t0,
            "r": "".join(rc), "a": "".join(ac), "u": usage or {}}


def run_none(url, q):
    t0 = time.time()
    s = call(url, {"model": "qwen3.8-27b", "messages": [{"role": "user", "content": q}],
                   "max_tokens": 800, "temperature": 0.3, "enable_thinking": False})
    return {"wall": time.time() - t0, "think": 0, "ans": s["a"]}


def run_micro(url, q, budget):
    t0 = time.time()
    s1 = call(url, {"model": "qwen3.8-27b", "messages": [{"role": "user", "content": q}],
                    "max_tokens": budget, "temperature": 0.3, "enable_thinking": True})
    th = s1["r"]
    s2 = call(url, {"model": "qwen3.8-27b", "messages": [
        {"role": "user", "content": q},
        {"role": "user", "content": "你刚才的思考（可能被截断）：\n\n%s\n\n---\n"
                                   "不要再展开思考，直接给最终答案。" % th}],
        "max_tokens": 500, "temperature": 0.3, "enable_thinking": False})
    return {"wall": time.time() - t0, "think": len(th), "ans": s2["a"]}


def run_low(url, q):
    t0 = time.time()
    s = call(url, {"model": "qwen3.8-27b", "messages": [{"role": "user", "content": q}],
                   "max_tokens": 4000, "temperature": 0.3, "reasoning_effort": "low"})
    return {"wall": time.time() - t0, "think": len(s["r"]), "ans": s["a"]}


def score(ans, keys):
    a = (ans or "").lower()
    return any(k.lower() in a for k in keys)


url = "http://127.0.0.1:8082/v1/chat/completions"
MODES = [("不思考", lambda q: run_none(url, q)),
         ("micro120", lambda q: run_micro(url, q, 120)),
         ("micro300", lambda q: run_micro(url, q, 300)),
         ("low", lambda q: run_low(url, q))]

print("%-9s" % "题目", end="")
for name, _ in MODES:
    print("%-16s" % name, end="")
print()
print("-" * 76)
stats = {name: {"ok": 0, "t": 0.0, "think": 0} for name, _ in MODES}
for idx, (q, keys) in enumerate(TASKS, 1):
    print("%-9s" % ("Q%d" % idx), end="")
    for name, fn in MODES:
        r = fn(q)
        ok = score(r["ans"], keys)
        stats[name]["ok"] += 1 if ok else 0
        stats[name]["t"] += r["wall"]
        stats[name]["think"] += r["think"]
        print("%-16s" % ("%s %.1fs %dtok" % ("✓" if ok else "✗", r["wall"], r["think"])), end="")
    print()
print("-" * 76)
n = len(TASKS)
for name, _ in MODES:
    st = stats[name]
    print("%-10s 正确 %d/%d   平均耗时 %.2fs   平均思考 %d 字符"
          % (name, st["ok"], n, st["t"] / n, st["think"] / n))
