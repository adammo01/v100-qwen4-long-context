#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证 4 路并发的真实 decode 并行度（上次测试输出太短，没压到 decode）。

刻意用短 prompt（~2800 token）+ 512 输出：
4 路合计只占 13K token KV，不会挤掉正在跑的长会话缓存。
"""
import json, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "http://127.0.0.1:8080"
MODEL = "qwen3.8-27b"
FILLER = " ".join("w%d" % i for i in range(450))   # 约 2500 token


def one(i, max_tokens=512):
    body = {"model": MODEL, "temperature": 0.7, "max_tokens": max_tokens,
            "messages": [{"role": "user",
                          "content": "%s\n\n请写一段 300 字关于第 %d 号主题的技术说明。" % (FILLER, i)}]}
    req = urllib.request.Request(BASE + "/v1/chat/completions",
                                 data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            d = json.loads(r.read())
        w = time.time() - t
        u = d.get("usage", {})
        return (i, w, u.get("prompt_tokens"), u.get("completion_tokens"), None)
    except Exception as e:
        return (i, time.time() - t, 0, 0, "%s: %s" % (type(e).__name__, str(e)[:60]))


def batch(n, label):
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=n) as ex:
        rs = list(ex.map(one, range(1, n + 1)))
    wall = time.time() - t0
    ok = [r for r in rs if r[4] is None]
    gen = sum(r[3] for r in ok)
    lat = sorted(r[1] for r in ok)
    print("  %-12s 成功 %d/%d | 墙钟 %.1fs | 合计生成 %d tok | **聚合 %.1f tok/s** | 单请求 min %.1f 中位 %.1f max %.1f"
          % (label, len(ok), n, wall, gen, gen / wall if wall else 0,
             lat[0] if lat else 0, lat[len(lat) // 2] if lat else 0, lat[-1] if lat else 0))
    for r in rs:
        if r[4]:
            print("      #%d 失败 %s" % (r[0], r[4]))
    return gen / wall if wall else 0


print("=== 4 路并发的真实 decode 吞吐（每请求 512 输出）===")
b1 = batch(1, "C1 单路")
print()
b4 = batch(4, "C4 四路")
print()
print("  → C4/C1 吞吐比：%.2fx（理想值 4x；接近 1x 说明在排队而非并行）" % (b4 / b1 if b1 else 0))
