#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实测当前 ninfer 的并发能力：串行 vs 并发，重点是排队与 TTFT。"""
import json, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "http://127.0.0.1:8080"
MODEL = "qwen3.8-27b"
# 约 1500 token 的填充，模拟真实 Agent 的 prompt 规模
FILLER = " ".join("w%d" % i for i in range(1200))


def one(i, max_tokens=128):
    body = {"model": MODEL, "temperature": 0, "max_tokens": max_tokens,
            "messages": [{"role": "user",
                          "content": "%s\n\n只回答一个数字：上面有多少个词？（第 %d 号请求）" % (FILLER, i)}]}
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
        return (i, time.time() - t, None, None, "%s: %s" % (type(e).__name__, str(e)[:60]))


def show(label, results, wall):
    lat = [r[1] for r in results if r[4] is None]
    ok = len(lat)
    if not lat:
        print("  %-16s 全部失败" % label)
        return
    lat.sort()
    tot_gen = sum((r[3] or 0) for r in results if r[4] is None)
    print("  %-16s 成功 %d/%d | 墙钟 %.1fs | 单请求延迟 min %.1f / 中位 %.1f / max %.1f | 合计生成 %d tok → %.1f tok/s"
          % (label, ok, len(results), wall, lat[0], lat[len(lat) // 2], lat[-1], tot_gen, tot_gen / wall))
    for r in results:
        if r[4]:
            print("      #%d 失败 %s" % (r[0], r[4]))


print("=== 基线：串行 4 个请求（每个 ~1500 token prompt, 128 输出）===")
t0 = time.time()
seq = [one(i) for i in range(1, 5)]
show("串行 x4", seq, time.time() - t0)

print()
print("=== 并发 4 个请求 ===")
t0 = time.time()
with ThreadPoolExecutor(max_workers=4) as ex:
    par = list(ex.map(one, range(1, 5)))
show("并发 x4", par, time.time() - t0)

print()
print("=== 并发 6 个请求（超过 max-concurrency=2）===")
t0 = time.time()
with ThreadPoolExecutor(max_workers=6) as ex:
    par6 = list(ex.map(one, range(1, 7)))
show("并发 x6", par6, time.time() - t0)
