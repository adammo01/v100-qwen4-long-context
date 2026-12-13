#!/usr/bin/env python3
"""验证：思考模式与 tool_calls 是否兼容。硬风险 —— 不兼容则强制思考会让 Agent 崩。"""
import json
import time
import urllib.request

URL = "http://127.0.0.1:8082/v1/chat/completions"

TOOLS = [
    {"type": "function", "function": {
        "name": "read_file", "description": "读取文件内容",
        "parameters": {"type": "object",
                       "properties": {"path": {"type": "string", "description": "文件路径"}},
                       "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "run_shell", "description": "执行 shell 命令",
        "parameters": {"type": "object",
                       "properties": {"cmd": {"type": "string"}},
                       "required": ["cmd"]}}},
]


def call(body, timeout=300):
    req = urllib.request.Request(
        URL, data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            obj = json.loads(r.read())
        return obj, time.time() - t0, None
    except Exception as e:
        body_txt = ""
        if hasattr(e, "read"):
            try:
                body_txt = e.read().decode()[:200]
            except Exception:
                pass
        return None, time.time() - t0, "%s: %s %s" % (type(e).__name__, str(e)[:120], body_txt)


CASES = [
    ("无工具+开思考", False, None),
    ("有工具+关思考", True, None),
    ("有工具+low", True, "low"),
    ("有工具+xhigh", True, "xhigh"),
]

MSGS = [
    {"role": "system", "content": "你是一个运维 Agent，必须用工具完成任务。"},
    {"role": "user", "content": "帮我看看 /var/log/app.log 最后 20 行，然后告诉我有没有报错"},
]

print("%-16s %8s %-12s %8s %10s  %s" % ("用例", "墙钟", "finish", "思考字", "tool_calls", "首调用"))
print("-" * 100)
for label, use_tools, eff in CASES:
    b = {"model": "qwen3.8-27b", "messages": MSGS, "max_tokens": 2048}
    if use_tools:
        b["tools"] = TOOLS
    if eff:
        b["enable_thinking"] = True
        b["reasoning_effort"] = eff
    obj, wall, err = call(b)
    if err:
        print("%-16s %7.1fs  ERROR %s" % (label, wall, err))
        continue
    ch = (obj.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    tcs = msg.get("tool_calls") or []
    rc = msg.get("reasoning_content") or msg.get("reasoning") or ""
    first = ""
    if tcs:
        fn = (tcs[0] or {}).get("function") or {}
        first = "%s(%s)" % (fn.get("name"), (fn.get("arguments") or "")[:60])
    print("%-16s %7.1fs %-12s %8d %10d  %s"
          % (label, wall, ch.get("finish_reason"), len(rc), len(tcs), first))
