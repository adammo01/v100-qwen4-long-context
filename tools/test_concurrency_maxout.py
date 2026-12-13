#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""4 路并发能产出多少 token —— 用「强制长输出」任务，避免模型自然早停。

关键：上次每请求只生成 237 token 就 stop 了（模型自己觉得写完了），
所以 949 不是能力上限。这次用「数数」任务逼满 512 × 4 = 2048 的理论值。
"""
import json, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "http://127.0.0.1:8080"
MODEL = "qwen3.8-27b"
MAX_TOK = 512

# 数数任务不会自然停止，必须打到 max_tokens 才停 → 能测出真实输出上限
PROMPT = "从 1 开始依次输出整数，每行一个，一直输出到被截断为止。不要任何解释、不要省略号。"


def one(i):
    body = {"model": MODEL, "temperature": 0, "max_tokens": MAX_TOK,
            "messages": [{"role": "user", "content": PROMPT}]}
    req = urllib.request.Request(BASE + "/v1/chat/completions",
                                 data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            d = json.loads(r.read())
        w = time.time() - t
        u = d.get("usage", {})
        return (i, w, u.get("prompt_tokens"), u.get("completion_tokens"),
                d["choices"][0].get("finish_reason"), None)
    except Exception as e:
        return (i, time.time() - t, 0, 0, None, "%s: %s" % (type(e).__name__, str(e)[:70]))


def batch(n, label):
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=n) as ex:
        rs = list(ex.map(one, range(1, n + 1)))
    wall = time.time() - t0
    ok = [r for r in rs if r[5] is None]
    gen = sum(r[3] for r in ok)
    print("  %-10s 成功 %d/%d | 墙钟 %.1fs | 合计 %d tok（每路 %s）| 聚合 %.1f tok/s | finish=%s"
          % (label, len(ok), n, wall, gen,
             [r[3] for r in ok],
             gen / wall if wall else 0,
             sorted(set(r[4] for r in ok if r[4]))))
    for r in rs:
        if r[5]:
            print("      #%d 失败 %s" % (r[0], r[5]))
    return gen, wall


print("=== 强制长输出：max_tokens=%d/请求 ===" % MAX_TOK)
print("（数数任务不会自然停止，会一直打到 max_tokens）")
print()
g1, w1 = batch(1, "C1 单路")
print()
g4, w4 = batch(4, "C4 四路")
print()
print("  → 单路实际产出 %d tok / %.1fs = %.1f tok/s" % (g1, w1, g1 / w1 if w1 else 0))
print("  → 四路合计 %d tok / %.1fs = %.1f tok/s" % (g4, w4, g4 / w4 if w4 else 0))
print("  → 聚合吞吐比 C1/C1 = %.2fx" % ((g4 / w4) / (g1 / w1) if w1 and g1 else 0))
