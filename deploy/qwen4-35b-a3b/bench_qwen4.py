#!/usr/bin/env python3
# Qwen4 在 V100 上的速度与质量抽检
import json, time, urllib.request, sys

BASE = "http://127.0.0.1:8083"

def chat(messages, max_tokens=400, temperature=1.0):
    body = json.dumps({
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "top_p": 0.95,
        "top_k": 20,
        "min_p": 0.0,
        "stream": False,
    }).encode()
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=1800) as r:
        d = json.loads(r.read())
    dt = time.time() - t0
    u = d.get("usage", {})
    ct = u.get("completion_tokens", 0)
    pt = u.get("prompt_tokens", 0)
    return d, dt, ct, pt

CASES = [
    ("中文-自我介绍", "用三句话说清楚你是谁、你和千问系列其他模型的关系。"),
    ("中文-成语+歧义", "解释「七月流火」的真实含义，并指出它常被误用成什么。要求200字以内。"),
    ("英文-技术", "Explain in 3 sentences why linear attention reduces KV cache size compared to full attention."),
    ("代码-算法", "写一个 Python 函数，输入整数列表，返回其中最长的严格递增子序列（LIS）长度。只给代码和时间复杂度，不要解释。"),
    ("数学", "一个水池有两个进水管和一个出水管。甲管单独注满需 6 小时，乙管需 8 小时，丙管单独排空需 12 小时。三管同时打开，几小时注满？给出分数答案。"),
]

print(f"{'用例':<16} {'输出tok':>8} {'耗时s':>7} {'tg t/s':>8} {'输入tok':>8}")
print("-" * 55)
total_ct = 0
total_tg_time = 0
for name, q in CASES:
    d, dt, ct, pt = chat([{"role": "user", "content": q}])
    txt = d["choices"][0]["message"]
    content = txt.get("content") or ""
    reasoning = txt.get("reasoning_content") or ""
    tps = ct / dt if dt > 0 else 0
    total_ct += ct
    print(f"{name:<16} {ct:>8} {dt:>7.2f} {tps:>8.2f} {pt:>8}")
    print(f"  [thinking {len(reasoning)}字] {reasoning[:120].replace(chr(10),' ')}")
    print(f"  [answer] {content[:220].replace(chr(10),' ')}")
    print()

print("=" * 55)
print(f"合计输出 {total_ct} tokens")
