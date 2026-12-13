#!/usr/bin/env python3
"""验证 loopguard 的事前判断：简单请求不该被误开思考，复杂请求该开"""
import json
import subprocess

DIRECT = "http://127.0.0.1:8080"
PROXY = "http://127.0.0.1:8081"
MODEL = "qwen3.8-27b"


def ask(base, msgs, tools=None, label=""):
    body = {"model": MODEL, "messages": msgs, "max_tokens": 300, "temperature": 0}
    if tools:
        body["tools"] = tools
    p = subprocess.run(
        ["curl", "-s", "-m", "240", base + "/v1/chat/completions",
         "-H", "Content-Type: application/json",
         "--data-binary", json.dumps(body, ensure_ascii=False)],
        capture_output=True, text=True)
    try:
        d = json.loads(p.stdout)
        m = d["choices"][0]["message"]
        think = len(m.get("reasoning_content") or "")
        ans = (m.get("content") or "").strip()
        return think, ans
    except Exception:
        return -1, p.stdout[:120]


TOOLS = [{"type": "function", "function": {"name": n, "parameters": {}}}
         for n in ["browser_fill", "browser_click", "browser_get_state",
                   "browser_open", "http_post", "http_get", "finish_and_report"]]

# 简单：不该思考
SIMPLE = [
    ("1+1", [{"role": "user", "content": "1+1=? 只给数字"}]),
    ("写函数", [{"role": "user", "content": "写一个 merge_intervals 函数，只给代码，不要解释"}]),
    ("你好", [{"role": "user", "content": "你好"}]),
]

# 复杂：该思考
COMPLEX = [
    ("架构设计", [{"role": "user", "content": "我要把单体服务拆成微服务，帮我设计架构并说清楚服务边界的取舍"}]),
]

# Agent 受阻
msgs_ui = [{"role": "system", "content": "你是网页自动化助手。"},
           {"role": "user", "content": "帮我注册账号，邀请码依次试三个"}]
for i, (nm, res) in enumerate([
        ("browser_fill", "已填入"), ("browser_click", "点击成功"),
        ("browser_get_state", "提示：邀请码无效或已使用。password value 为空。"),
        ("browser_click", "按钮被禁用（冷却中）"),
        ("browser_get_state", "提示：操作太频繁，请稍后再试。"),
        ("browser_click", "点击成功"),
        ("browser_get_state", "提示：操作太频繁，请稍后再试。")]):
    cid = "c%d" % i
    msgs_ui.append({"role": "assistant", "content": "",
                    "tool_calls": [{"id": cid, "type": "function",
                                    "function": {"name": nm, "arguments": "{}"}}]})
    msgs_ui.append({"role": "tool", "tool_call_id": cid, "content": res})

print("%-12s %-14s %-14s %s" % ("用例", "直连 think", "代理 think", "判定"))
print("-" * 66)
bad = 0
for name, m in SIMPLE:
    d, _ = ask(DIRECT, m)
    p, _ = ask(PROXY, m)
    ok = (p == 0)
    if not ok:
        bad += 1
    print("%-12s %-14s %-14s %s" % (name, d, p, "✓ 未误开" if ok else "✗ 被误开思考"))

for name, m in COMPLEX:
    d, _ = ask(DIRECT, m)
    p, _ = ask(PROXY, m)
    ok = (p > 0)
    if not ok:
        bad += 1
    print("%-12s %-14s %-14s %s" % (name, d, p, "✓ 已开思考" if ok else "✗ 未开"))

d, _ = ask(DIRECT, msgs_ui, TOOLS)
p, ans = ask(PROXY, msgs_ui, TOOLS)
ok = (p > 0)
if not ok:
    bad += 1
print("%-12s %-14s %-14s %s" % ("UI受阻", d, p, "✓ 已开思考" if ok else "✗ 未开"))
print("-" * 66)
print("结论：%d 项不符合预期" % bad)
