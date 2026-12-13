#!/usr/bin/env python3
"""编码能力实测：同一题让模型写代码，再用单元测试判对错（不看主观感受）。

题目刻意选有明确边界陷阱的：top_k_frequent。
  - 朴素解法是 O(n log n)，题目要求更优 → 必须用桶排序或堆
  - k 大于不同元素个数 → 多数实现会 IndexError 或返回不足
判分只看测试是否全过 + 是否真的优于 O(n log n)。
"""
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

PROMPT = """用 Python 实现函数 top_k_frequent(nums, k)，返回出现频率最高的 k 个元素。

要求：
1. 时间复杂度优于 O(n log n)
2. k 可能大于不同元素的个数，此时返回全部不同元素（不能报错）
3. 频率相同时顺序任意

只输出一个 ```python 代码块，不要任何解释。"""

TESTS = """
from solution import top_k_frequent

cases = [
    (([1, 1, 1, 2, 2, 3], 2), {1, 2}),
    (([1], 1), {1}),
    (([4, 4, 4, 4], 1), {4}),
    (([1, 2, 3], 5), {1, 2, 3}),          # k 超界
    (([], 3), set()),                      # 空数组
    (([5, 5, 6, 6, 7], 2), {5, 6}),        # 频率并列
]
ok = 0
for (args, want) in cases:
    try:
        got = set(top_k_frequent(*args))
        if got == want:
            ok += 1
        else:
            print("FAIL %r -> %r (want %r)" % (args, got, want))
    except Exception as e:
        print("ERROR %r -> %s: %s" % (args, type(e).__name__, e))
print("PASS %d/%d" % (ok, len(cases)))
"""


def gen(url, timeout=180):
    body = {"model": "qwen3.8-27b",
            "messages": [{"role": "user", "content": PROMPT}],
            "max_tokens": 1200, "temperature": 0, "stream": False}
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    wall = time.time() - t0
    msg = (d.get("choices") or [{}])[0].get("message") or {}
    return msg.get("content") or "", wall, (d.get("usage") or {})


def extract(text):
    m = re.search(r"```(?:python)?\s*\n(.*?)```", text, re.S)
    return m.group(1) if m else text


def run_tests(code):
    with tempfile.TemporaryDirectory() as d:
        with open(d + "/solution.py", "w", encoding="utf-8") as f:
            f.write(code)
        with open(d + "/test_solution.py", "w", encoding="utf-8") as f:
            f.write(TESTS)
        p = subprocess.run([sys.executable, "-X", "utf8", "test_solution.py"],
                           cwd=d, capture_output=True, text=True, timeout=60)
        return (p.stdout or "") + (p.stderr or "")


url = "http://127.0.0.1:8082/v1/chat/completions"
label = sys.argv[1] if len(sys.argv) > 1 else "model"
text, wall, usage = gen(url)
code = extract(text)
out = run_tests(code)
print("=" * 66)
print("【%s】生成 %.1fs  completion=%s tok" % (label, wall, usage.get("completion_tokens")))
print("=" * 66)
print(code[:1400])
print("-" * 66)
print(out.strip()[-800:])
print("=" * 66)
