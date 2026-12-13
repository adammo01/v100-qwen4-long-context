#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修三件事：
1) count prompt 太弱 → 模型数到 264 自己 stop（finish=stop_token），改成强制输出到 800
2) 流式 delta 数 ≠ token 数（spec decoding 一个 delta 含多 token），progress 改用字符估算
3) progress 带上 chars/est_tokens，前端实时聚合才准
"""
import io

P = "/home/ubuntu/v100-monitor/web.py"
s = io.open(P, encoding="utf-8").read()
orig = s

# ── 1) 强化 count prompt ──
old = '''    "count": "从 1 开始依次输出整数，每行一个，一直输出到被截断为止。不要任何解释、不要省略号。",'''
new = '''    "count": ("请从 1 开始依次输出整数，每个占一行，一直输出到 800 为止。"
              "必须完整输出 1 到 800 的全部数字，中途不得停止、不得省略、不得用说明代替。"),'''
assert old in s, "count prompt 未匹配"
s = s.replace(old, new, 1)

# ── 2) worker 维护字符数，progress 带估算 token ──
old = '''    parts = []
    n_delta = 0'''
new = '''    parts = []
    n_delta = 0
    n_chars = 0          # 流式里 delta 数 ≠ token 数（spec decoding 一个 delta 可能含多 token），
                         # 所以进度用字符数估算，最终仍以 usage.completion_tokens 为准'''
assert old in s, "parts 初始化未匹配"
s = s.replace(old, new, 1)

old = '''                        if c:
                            parts.append(c)
                            n_delta += 1'''
new = '''                        if c:
                            parts.append(c)
                            n_delta += 1
                            n_chars += len(c)'''
assert old in s, "delta 累计未匹配"
s = s.replace(old, new, 1)

old = '''                        q.put({"kind": "progress", "i": i, "tokens": n_delta,
                               "elapsed": round(now - t0, 2)})'''
new = '''                        q.put({"kind": "progress", "i": i,
                               "chars": n_chars,
                               "est_tokens": int(n_chars / 3.0),
                               "elapsed": round(now - t0, 2)})'''
assert old in s, "progress 事件未匹配"
s = s.replace(old, new, 1)

assert s != orig
io.open(P, "w", encoding="utf-8").write(s)
print("已改 3 处：count prompt 强化 / 字符计数 / progress 带 est_tokens")
