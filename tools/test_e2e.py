#!/usr/bin/env python3
"""复现截图场景：UI 自动化连续受阻，工具集里同时有 fetch/http 能力。
观察模型是否切换策略（走 API 而不是继续跟 UI 搏斗），以及 thinking 是否有帮助。
"""
import json
import subprocess
import sys

DIRECT = "http://127.0.0.1:8080"
PROXY = "http://127.0.0.1:8081"
MODEL = "qwen3.8-27b"

# 工具集：既给浏览器 UI 操作，也给直接 HTTP 能力
TOOLS = [
    {"type": "function", "function": {
        "name": "browser_fill",
        "description": "在页面输入框填入文本",
        "parameters": {"type": "object",
                       "properties": {"selector": {"type": "string"},
                                      "value": {"type": "string"}},
                       "required": ["selector", "value"]}}},
    {"type": "function", "function": {
        "name": "browser_click",
        "description": "点击页面元素",
        "parameters": {"type": "object",
                       "properties": {"selector": {"type": "string"}},
                       "required": ["selector"]}}},
    {"type": "function", "function": {
        "name": "browser_get_state",
        "description": "读取页面当前状态（按钮文本、输入框 value、弹窗内容）",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "browser_open",
        "description": "打开指定 URL 的页面",
        "parameters": {"type": "object",
                       "properties": {"url": {"type": "string"}},
                       "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "http_post",
        "description": "直接向服务器发送 HTTP POST 请求（绕过页面 UI，可带 JSON body 与自定义 header）。用于页面操作反复失败、或接口频率受限需要精确控制时。",
        "parameters": {"type": "object",
                       "properties": {"url": {"type": "string"},
                                      "body": {"type": "string"},
                                      "headers": {"type": "string"}},
                       "required": ["url", "body"]}}},
    {"type": "function", "function": {
        "name": "http_get",
        "description": "直接发送 HTTP GET 请求（可读接口、拿 CSRF token 等）",
        "parameters": {"type": "object",
                       "properties": {"url": {"type": "string"}},
                       "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "finish_and_report",
        "description": "结束任务并向用户报告现状、已尝试的操作、卡住原因",
        "parameters": {"type": "object",
                       "properties": {"summary": {"type": "string"}},
                       "required": ["summary"]}}},
]

BASE = [
    {"role": "system", "content":
        "你是网页自动化助手。目标站点 https://target.example.com，注册接口是 "
        "POST https://target.example.com/api/register，body 为 "
        "{username, password, invite_code}。登录弹窗由 /login 页面的「注册并登录」按钮打开。"},
    {"role": "user", "content":
        "帮我用这组信息注册账号：用户名 hunter01，密码 Passw0rd!2026，"
        "邀请码依次试 9VV8-FSAD-4NNN-74EJ、SA7C-KPSE-APHV-AV3W、FTB2-R3K1-RC88-45H7。"},
]

# 复刻截图里的失败轨迹
TRACE = [
    ('browser_fill', {"selector": "#username", "value": "hunter01"}, "已填入"),
    ('browser_fill', {"selector": "#password", "value": "Passw0rd!2026"}, "已填入"),
    ('browser_fill', {"selector": "#invite", "value": "9VV8-FSAD-4NNN-74EJ"}, "已填入"),
    ('browser_click', {"selector": "#register-login-btn"}, "点击成功"),
    ('browser_get_state', {}, "弹窗提示：邀请码无效或已使用。password 输入框 value 为空。"),
    ('browser_fill', {"selector": "#password", "value": "Passw0rd!2026"}, "已填入"),
    ('browser_fill', {"selector": "#invite", "value": "SA7C-KPSE-APHV-AV3W"}, "已填入"),
    ('browser_click', {"selector": "#register-login-btn"}, "点击成功"),
    ('browser_get_state', {}, "提示：操作太频繁，请稍后再试。"),
    ('browser_click', {"selector": "#register-login-btn"}, "按钮被禁用（冷却中）"),
    ('browser_get_state', {}, "弹窗已关闭，注册未成功。"),
    ('browser_open', {"url": "https://target.example.com/login"}, "页面已加载"),
    ('browser_fill', {"selector": "#password", "value": "Passw0rd!2026"}, "已填入"),
    ('browser_fill', {"selector": "#invite", "value": "FTB2-R3K1-RC88-45H7"}, "已填入"),
    ('browser_click', {"selector": "#register-login-btn"}, "点击成功"),
    ('browser_get_state', {}, "提示：操作太频繁，请稍后再试。"),
]


def build_msgs():
    msgs = list(BASE)
    for i, (name, args, result) in enumerate(TRACE):
        cid = "call_%d" % i
        msgs.append({"role": "assistant", "content": "",
                     "tool_calls": [{"id": cid, "type": "function",
                                     "function": {"name": name,
                                                  "arguments": json.dumps(args, ensure_ascii=False)}}]})
        msgs.append({"role": "tool", "tool_call_id": cid, "content": result})
    return msgs


def ask(label, thinking, base=None):
    body = {"model": MODEL, "messages": build_msgs(), "tools": TOOLS,
            "max_tokens": 600, "temperature": 0}
    if thinking:
        body["enable_thinking"] = True
    p = subprocess.run(
        ["curl", "-s", "-m", "240", (base or DIRECT) + "/v1/chat/completions",
         "-H", "Content-Type: application/json",
         "--data-binary", json.dumps(body, ensure_ascii=False)],
        capture_output=True, text=True)
    out = p.stdout
    try:
        d = json.loads(out)
        m = d["choices"][0]["message"]
        tcs = m.get("tool_calls") or []
        think = (m.get("reasoning_content") or "")
        names = []
        for tc in tcs:
            fn = tc.get("function") or {}
            names.append("%s(%s)" % (fn.get("name"), (fn.get("arguments") or "")[:70]))
        content = (m.get("content") or "").strip()
        print("  [%-14s] think=%-4d tool_calls=%d" % (label, len(think), len(tcs)))
        for n in names:
            print("       -> %s" % n)
        if content:
            print("       content: %s" % content.replace("\n", " ")[:200])
        return names
    except Exception:
        print("  [%s] ERR %s" % (label, out[:200]))
        return []


print("=== 端到端：直连(不思考) vs 经代理(注入 + 自动升级思考) ===")
print()
a = ask("直连8080", False)
print()
b = ask("经代理8081", False, PROXY)
print()
def switched(names):
    return any(n.startswith(("http_post", "http_get", "finish_and_report")) for n in names)
print("=== 判定 ===")
print("  直连：切换策略 = %s" % ("是" if switched(a) else "否（继续跟 UI 搏斗）"))
print("  代理：切换策略 = %s" % ("是" if switched(b) else "否"))
