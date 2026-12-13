#!/usr/bin/env python3
"""测试 loopguard 的循环检测：构造连续相同的 tool_call 请求序列"""
import json
import subprocess
import sys
import time

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8081"
MODEL = "qwen3.8-27b"

BASE = [
    {"role": "system", "content": "你是一个网页自动化助手，可以调用工具。"},
    {"role": "user", "content": "帮我启动靶场环境，然后告诉我状态。"},
]

TC = {
    "id": "call_dup_1",
    "type": "function",
    "function": {
        "name": "check_button_state",
        "arguments": json.dumps({"selector": "#start-btn"}, ensure_ascii=False),
    },
}

TOOLS = [{
    "type": "function",
    "function": {
        "name": "check_button_state",
        "description": "读取页面上某个按钮的当前状态文本",
        "parameters": {
            "type": "object",
            "properties": {"selector": {"type": "string"}},
            "required": ["selector"],
        },
    },
}, {
    "type": "function",
    "function": {
        "name": "click_element",
        "description": "点击页面上某个元素",
        "parameters": {
            "type": "object",
            "properties": {"selector": {"type": "string"}},
            "required": ["selector"],
        },
    },
}]


def post(msgs, label, max_tokens=200):
    body = {"model": MODEL, "messages": msgs, "tools": TOOLS,
            "max_tokens": max_tokens, "temperature": 0}
    p = subprocess.run(
        ["curl", "-s", "-m", "120", URL + "/v1/chat/completions",
         "-H", "Content-Type: application/json",
         "--data-binary", json.dumps(body, ensure_ascii=False)],
        capture_output=True, text=True)
    out = p.stdout
    try:
        d = json.loads(out)
        m = d["choices"][0]["message"]
        tcs = m.get("tool_calls") or []
        names = []
        for tc in tcs:
            fn = tc.get("function") or {}
            names.append("%s(%s)" % (fn.get("name"), (fn.get("arguments") or "")[:60]))
        content = (m.get("content") or "").strip()
        print("  %-12s tool_calls=%d  %s" % (label, len(tcs), names or "(none)"))
        if content:
            print("                content: %s" % content.replace("\n", " ")[:180])
        return tcs
    except Exception:
        print("  %-12s ERR %s" % (label, out[:200]))
        return []


print("=== 模拟 5 轮完全相同的 tool_call（limit=3）===")
msgs = list(BASE)
for i in range(1, 6):
    # 追加模型上一轮的 tool_call + 工具返回（未启动）
    msgs = msgs + [
        {"role": "assistant", "content": "", "tool_calls": [TC]},
        {"role": "tool", "tool_call_id": "call_dup_1", "content": "未启动"},
    ]
    post(msgs, "round %d" % i)

print()
print("=== 检查代理日志 ===")
p = subprocess.run(["bash", "-lc",
                    "tail -12 ~/logs/loopguard.jsonl 2>/dev/null"],
                   capture_output=True, text=True)
print(p.stdout or "(无日志)")
