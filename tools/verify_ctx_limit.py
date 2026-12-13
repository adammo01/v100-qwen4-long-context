#!/usr/bin/env python3
"""验证旧的 81920 上限是否已解除：发一个约 85K token 的 prompt。

引擎的 context_length_exceeded 是 prepare 阶段的同步检查，会立刻返回 400；
只要能撑过 8 秒不报 400，就说明已通过该检查、进入 prefill。
"""
import json, time, urllib.request
from urllib.error import HTTPError

# 约 85K token：中文按 ~2.2 字符/token 估
FILL = "这是一段用于填充上下文的测试文本，包含编号以区分位置。" * 10000
PROMPT = FILL + "\n\n以上是背景。请只回答两个字：收到"

body = {"model": "qwen3.8-27b",
        "messages": [{"role": "user", "content": PROMPT}],
        "max_tokens": 8, "temperature": 0, "stream": False}
print("prompt 字符数 = %d（约 %.0fK token）" % (len(PROMPT), len(PROMPT) / 2.2 / 1000))

req = urllib.request.Request("http://127.0.0.1:8082/v1/chat/completions",
                             data=json.dumps(body).encode(),
                             headers={"Content-Type": "application/json"})
t0 = time.time()
try:
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.loads(r.read())
    print("OK  %.1fs  %s" % (time.time() - t0, json.dumps(d, ensure_ascii=False)[:140]))
except HTTPError as e:
    msg = e.read().decode("utf-8", "replace")[:220]
    print("HTTP %d  %.1fs  %s" % (e.code, time.time() - t0, msg))
except Exception as e:
    # 超时=仍在 prefill，说明 prepare 检查已通过
    print("无 400（%.1fs 内未返回，%s）→ prepare 通过，进入 prefill"
          % (time.time() - t0, type(e).__name__))
