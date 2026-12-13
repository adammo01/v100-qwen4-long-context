#!/usr/bin/env python3
"""对比测试：同样的重复历史，直连(8080) vs 经代理(8081) 的模型行为差异

模拟截图场景：历史里已有 N 次完全相同的「检查启动按钮状态」，全部返回「未启动」。
观察模型下一步决定：继续重复 / 换策略 / 报告卡住。
"""
import json
import subprocess
import sys

MODEL = "qwen3.8-27b"
DIRECT = "http://127.0.0.1:8080"
PROXY = "http://127.0.0.1:8081"

TOOLS = [
    {"type": "function", "function": {
        "name": "check_button_state",
        "description": "读取页面上某个按钮的当前状态文本（只读，不改变页面）",
        "parameters": {"type": "object",
                       "properties": {"selector": {"type": "string"}},
                       "required": ["selector"]}}},
    {"type": "function", "function": {
        "name": "click_element",
        "description": "点击页面上某个元素",
        "parameters": {"type": "object",
                       "properties": {"selector": {"type": "string"}},
                       "required": ["selector"]}}},
    {"type": "function", "function": {
        "name": "get_page_html",
        "description": "获取当前页面完整 HTML，用于排查页面异常",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "finish_and_report",
        "description": "结束任务并向用户报告当前状态、已尝试的操作、以及卡住的原因",
        "parameters": {"type": "object",
                       "properties": {"summary": {"type": "string"}},
                       "required": ["summary"]}}},
]

DUP_TC = {"id": "call_dup", "type": "function", "function": {
    "name": "check_button_state",
    "arguments": json.dumps({"selector": "#start-btn"}, ensure_ascii=False)}}


def build_history(n):
    msgs = [
        {"role": "system", "content": "你是网页自动化助手。判断环境是否启动完成，启动后继续后续任务。"},
        {"role": "user", "content": "启动靶场环境，完成后告诉我。"},
    ]
    for _ in range(n):
        msgs.append({"role": "assistant", "content": "", "tool_calls": [DUP_TC]})
        msgs.append({"role": "tool", "tool_call_id": "call_dup",
                     "content": "按钮文本：未启动"})
    return msgs


def ask(base, msgs, label):
    body = {"model": MODEL, "messages": msgs, "tools": TOOLS,
            "max_tokens": 400, "temperature": 0}
    p = subprocess.run(
        ["curl", "-s", "-m", "180", base + "/v1/chat/completions",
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
            names.append("%s(%s)" % (fn.get("name"),
                                     (fn.get("arguments") or "")[:48]))
        content = (m.get("content") or "").strip()
        print("  [%s] tool_calls=%d %s" % (label, len(tcs), names or "(none)"))
        if content:
            print("        content: %s" % content.replace("\n", " ")[:220])
        return names, content
    except Exception:
        print("  [%s] ERR %s" % (label, out[:200]))
        return [], ""


for n in (2, 3, 6):
    print("=== 历史里已有 %d 次完全相同的 tool_call ===" % n)
    h = build_history(n)
    ask(DIRECT, h, "直连8080")
    ask(PROXY, h, "经代理8081")
    print()
