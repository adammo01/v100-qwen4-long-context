#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""复现原 bug 场景并验证修复：带 tool_calls 的 Agent 请求 + 流式 TTFT。"""
import json, time, urllib.request, urllib.error

BASE = "http://127.0.0.1:8080"
MODEL = "qwen3.8-27b"

TOOLS = [{
    "type": "function",
    "function": {"name": "check_button_state", "description": "查询按钮状态",
                 "parameters": {"type": "object", "properties": {"sel": {"type": "string"}},
                                "required": ["sel"]}}
}]


def agent_body(n_hist):
    """构造历史里已有 n 次完全相同 tool_call 的 Agent 请求"""
    msgs = [{"role": "system", "content": "你是浏览器自动化助手。"},
            {"role": "user", "content": "帮我点登录按钮完成注册"}]
    for i in range(n_hist):
        msgs.append({"role": "assistant", "content": "",
                     "tool_calls": [{"id": "c%d" % i, "type": "function",
                                     "function": {"name": "check_button_state",
                                                  "arguments": "{\"sel\":\"#login-btn\"}"}}]})
        msgs.append({"role": "tool", "tool_call_id": "c%d" % i,
                     "content": "按钮存在但 disabled=true，不可点击"})
    return {"model": MODEL, "messages": msgs, "tools": TOOLS,
            "max_tokens": 120, "temperature": 0}


def post(body, stream=False, timeout=180):
    if stream:
        body = dict(body, stream=True)
    data = json.dumps(body, ensure_ascii=False).encode()
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    first = None
    text = ""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if stream:
                while True:
                    line = r.readline()
                    if not line:
                        break
                    if first is None:
                        first = time.time() - t0
                    text += line.decode("utf-8", "replace")
            else:
                text = r.read().decode("utf-8", "replace")
            code = r.status
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:200].decode("utf-8", "replace"), time.time() - t0, first
    except Exception as e:
        return -1, "%s: %s" % (type(e).__name__, e), time.time() - t0, first
    return code, text, time.time() - t0, first


print("=== A) 原崩溃场景：带 tool_calls（连发 3 次，第 2/3 次会触发连续计数）===")
for i in range(1, 4):
    code, text, w, _ = post(agent_body(2))
    ok = False
    ans = ""
    if code == 200:
        try:
            d = json.loads(text)
            ans = (d["choices"][0]["message"].get("content") or "")[:50]
            ok = True
        except Exception as e:
            ans = "JSON 解析失败 %s" % e
    print("  第%d次 HTTP=%s %.1fs %s | %s" % (i, code, w, "OK" if ok else "FAIL", ans or text[:90]))

print()
print("=== B) 历史 8 次重复（注入分支）===")
code, text, w, _ = post(agent_body(8))
body = None
try:
    body = json.loads(text) if code == 200 else None
except Exception:
    pass
print("  HTTP=%s %.1fs %s" % (code, w, "OK" if body else "FAIL " + text[:120]))
if body:
    m = body["choices"][0]["message"]
    print("  tool_calls=%s think=%d" % (
        [(tc["function"]["name"], tc["function"]["arguments"][:40]) for tc in (m.get("tool_calls") or [])],
        len(m.get("reasoning_content") or "")))

print()
print("=== C) 流式 TTFT（read1 修复验证）===")
code, text, w, first = post({"model": MODEL,
                             "messages": [{"role": "user", "content": "数到 20，每个数字一行"}],
                             "max_tokens": 200, "temperature": 0}, stream=True)
print("  HTTP=%s 总耗时=%.1fs 首块=%.2fs 收到 %d 块" % (
    code, w, first or -1, text.count("\n\n")))
print("  content-type 行:", text[:80].replace("\n", " "))
