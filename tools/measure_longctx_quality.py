#!/usr/bin/env python3
"""验证「长上下文是否让模型变笨」：同一题，短 prompt vs 塞满 80K token 后对比。

背景：用户会话常在 80-117K token，感觉模型"智商不足"；
但同一模型在短 prompt 下三道题全过。若长上下文掉分，则问题在上下文而非模型。
"""
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

URL = "http://127.0.0.1:8082/v1/chat/completions"

RL_PROMPT = """实现一个线程安全的限流器类 RateLimiter：
- allow(key) 方法：同一 key 每秒最多放行 10 次，超出返回 False
- 不依赖第三方库
- 支持多个 key 并发
只输出一个 ```python 代码块，不要解释。"""

RL_TESTS = """
import threading, time
from solution import RateLimiter

rl = RateLimiter()
passed = sum(1 for _ in range(20) if rl.allow("k1"))
assert passed == 10, "同一秒应放行 10 次，实际 %d" % passed
assert rl.allow("k2") is True, "不同 key 应独立计数"

rl2 = RateLimiter()
cnt = [0]
lock = threading.Lock()
def worker():
    if rl2.allow("c"):
        with lock:
            cnt[0] += 1
ts = [threading.Thread(target=worker) for _ in range(20)]
[t.start() for t in ts]
[t.join() for t in ts]
assert cnt[0] == 10, "并发下应恰好放行 10 次，实际 %d" % cnt[0]
time.sleep(1.05)
assert rl.allow("k1") is True, "下一秒应重新放行"
print("PASS 4/4")
"""

FILLER = ("以下是项目历史记录，仅供参考。第 %d 条：服务在 10:0%d 重启，日志显示 KV 池分配正常，"
          "请求队列长度 0，prefill 速率稳定在 1950 tok/s，decode 约 130 tok/s。\n")


def gen(prompt, max_tokens=1500, timeout=300):
    body = {"model": "qwen3.8-27b",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens, "temperature": 0, "stream": False}
    req = urllib.request.Request(URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    msg = (d.get("choices") or [{}])[0].get("message") or {}
    u = d.get("usage") or {}
    return msg.get("content") or "", time.time() - t0, u


def extract(text):
    m = re.search(r"```(?:python)?\s*\n(.*?)```", text, re.S)
    return m.group(1) if m else text


def run(code):
    with tempfile.TemporaryDirectory() as d:
        open(d + "/solution.py", "w", encoding="utf-8").write(code)
        open(d + "/t.py", "w", encoding="utf-8").write(RL_TESTS)
        p = subprocess.run([sys.executable, "-X", "utf8", "t.py"], cwd=d,
                           capture_output=True, text=True, timeout=90)
        return ((p.stdout or "") + (p.stderr or "")).strip()


def trial(tag, prompt):
    text, wall, u = gen(prompt)
    code = extract(text)
    out = run(code)
    ok = "PASS 4/4" in out
    print("%-18s prompt=%6s tok  %.1fs  测试=%s  %s"
          % (tag, u.get("prompt_tokens"), wall,
             out.splitlines()[-1] if out else "(空)", "✓" if ok else "✗"))
    if not ok:
        for line in out.splitlines():
            if "Error" in line or "assert" in line.lower():
                print("      ", line[:140])
                break
    return ok


print("=" * 78)
trial("短 prompt", RL_PROMPT)

# 堆到 ~80K token：每条约 90 字符 ≈ 45 token，需要约 1800 条
big = "".join(FILLER % (i, i % 10) for i in range(1800))
print("  填充体字符数=%d（约 %.0fK token）" % (len(big), len(big) / 3 / 1000))
trial("长上下文(~80K)", big + "\n\n" + RL_PROMPT)
print("=" * 78)
