#!/usr/bin/env python3
"""工程判断力实测：不是算法题，是「能不能看出真实代码里的坑」。

题 2 是经典陷阱：边遍历边 remove，会跳过元素 + 潜在索引越界。
题 3 是需求实现：线程安全限流器，考察是否想到加锁、时间窗口边界。
判分用关键词 + 可执行测试，不靠主观。
"""
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

URL = "http://127.0.0.1:8082/v1/chat/completions"

BUG_PROMPT = """这段代码要返回所有以 'a' 开头的元素，但有 bug：

def process(items):
    result = []
    for i in range(len(items)):
        if items[i].startswith('a'):
            result.append(items[i])
            items.remove(items[i])
    return result

问题是什么？用一句话指出根因，不要给修复代码。"""

BUG_KEYS = ["越界", "跳过", "漏", "索引", "IndexError", "错位", "跳过一些", "少"]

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

# 并发安全：20 线程同时抢 10 个名额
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

# 跨秒恢复
time.sleep(1.05)
assert rl.allow("k1") is True, "下一秒应重新放行"
print("PASS 4/4")
"""


def gen(prompt, max_tokens=1200, timeout=180):
    body = {"model": "qwen3.8-27b",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens, "temperature": 0, "stream": False}
    req = urllib.request.Request(URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    msg = (d.get("choices") or [{}])[0].get("message") or {}
    return msg.get("content") or "", time.time() - t0


def extract(text):
    m = re.search(r"```(?:python)?\s*\n(.*?)```", text, re.S)
    return m.group(1) if m else text


def run(code, tests):
    with tempfile.TemporaryDirectory() as d:
        open(d + "/solution.py", "w", encoding="utf-8").write(code)
        open(d + "/t.py", "w", encoding="utf-8").write(tests)
        p = subprocess.run([sys.executable, "-X", "utf8", "t.py"], cwd=d,
                           capture_output=True, text=True, timeout=90)
        return ((p.stdout or "") + (p.stderr or "")).strip()


label = sys.argv[1] if len(sys.argv) > 1 else "model"
print("=" * 70)
print("【%s】" % label)
print("=" * 70)

a, ta = gen(BUG_PROMPT, 300)
hit = any(k.lower() in a.lower() for k in BUG_KEYS)
print("[题2 定位 bug] %.1fs  命中根因=%s" % (ta, "是" if hit else "否"))
print("  回答:", a.strip()[:220].replace("\n", " "))

b, tb = gen(RL_PROMPT, 1500)
code = extract(b)
out = run(code, RL_TESTS)
print("[题3 限流器]   %.1fs" % tb)
print("  测试:", out.splitlines()[-1] if out else "(无输出)")
for line in out.splitlines():
    if "Error" in line or "assert" in line.lower():
        print("    ", line[:150])
        break
