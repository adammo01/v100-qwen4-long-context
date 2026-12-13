#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证 131072 context 的边界行为：正常长度是否通过、超限是报错还是静默截断。"""
import json, time, urllib.request, urllib.error

BASE = "http://127.0.0.1:8082"
MODEL = "qwen3.8-27b"


def run(label, n_words, max_tokens):
    filler = " ".join("w%d" % i for i in range(n_words))
    body = {"model": MODEL, "temperature": 0, "max_tokens": max_tokens,
            "messages": [{"role": "user",
                          "content": "%s\n\n只回答一个数字：上面有多少个词？" % filler}]}
    req = urllib.request.Request(BASE + "/v1/chat/completions",
                                 data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            d = json.loads(r.read())
        w = time.time() - t
        u = d.get("usage", {})
        ans = (d["choices"][0]["message"].get("content") or "").strip()[:40]
        print("  %-30s %6.1fs prompt=%-7s gen=%-5s finish=%-8s ans=%s" % (
            label, w, u.get("prompt_tokens"), u.get("completion_tokens"),
            d["choices"][0].get("finish_reason"), ans))
    except urllib.error.HTTPError as e:
        txt = e.read()[:300].decode("utf-8", "replace")
        print("  %-30s HTTP %s  %.1fs  %s" % (label, e.code, time.time() - t, txt.replace("\n", " ")[:200]))
    except Exception as e:
        print("  %-30s ERR %s: %s (%.1fs)" % (label, type(e).__name__, str(e)[:90], time.time() - t))


print("=== 131072 context 边界测试 ===")
print("（你当前真实会话 prompt = 94,304 token，max_tokens = 16384）")
run("~100K 输入 + 1K 输出（你的现状）", 18000, 1024)
run("~100K 输入 + 16K 输出（你的预算）", 18000, 16384)
run("~122K 输入 + 16K 输出（逼近上限）", 22000, 16384)
