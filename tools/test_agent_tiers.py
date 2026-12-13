#!/usr/bin/env python3
"""端到端：模拟 Agent 循环的四个阶段，验证档位是否按步骤性质分配。

阶段 1 开局（有工具、还没调用过）        -> 期望 low
阶段 2 执行步（调用过、user 只有"继续"）  -> 期望 micro
阶段 3 工具报错（新增失败）              -> 期望 high
阶段 4 同一个错再发一次（失败签名没变）    -> 期望 micro（边沿触发，不重复烧 90s）
"""
import json
import time
import urllib.request

URL = "http://127.0.0.1:8080/v1/chat/completions"

TOOLS = [
    {"type": "function", "function": {
        "name": "read_file", "description": "读取文件",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "run_shell", "description": "执行命令",
        "parameters": {"type": "object", "properties": {"cmd": {"type": "string"}},
                       "required": ["cmd"]}}},
]

SYSTEM = {"role": "system", "content": "你是运维 Agent，用工具完成任务。"}
TASK = {"role": "user", "content": "检查 /var/log/app.log 有没有 OOM 记录"}


def call(msgs, max_tokens=300, timeout=400):
    body = {"model": "qwen3.8-27b", "messages": msgs,
            "tools": TOOLS, "max_tokens": max_tokens}
    req = urllib.request.Request(
        URL, data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            obj = json.loads(r.read())
        ch = (obj.get("choices") or [{}])[0]
        msg = ch.get("message") or {}
        rc = msg.get("reasoning_content") or ""
        tcs = msg.get("tool_calls") or []
        return time.time() - t0, len(rc), len(tcs), ch.get("finish_reason"), None
    except Exception as e:
        return time.time() - t0, 0, 0, None, "%s: %s" % (type(e).__name__, str(e)[:120])


STAGES = []

# 阶段 1：开局
STAGES.append(("1 开局(无tool_calls)", [SYSTEM, TASK], "low"))

# 阶段 2：执行步，user 只有"继续"
m2 = [SYSTEM, TASK,
      {"role": "assistant", "content": "", "tool_calls": [
          {"id": "c1", "type": "function",
           "function": {"name": "run_shell", "arguments": '{"cmd":"ls -la /var/log/app.log"}'}}]},
      {"role": "tool", "tool_call_id": "c1",
       "content": "-rw-r--r-- 1 root root 4096 Nov 28 10:00 /var/log/app.log"},
      {"role": "user", "content": "继续"}]
STAGES.append(("2 执行步(短user)", m2, "micro"))

# 阶段 3：工具报错
m3 = m2[:-1] + [
    {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c2", "type": "function",
         "function": {"name": "read_file", "arguments": '{"path":"/var/log/app.log"}'}}]},
    {"role": "tool", "tool_call_id": "c2",
     "content": "Error: permission denied (os error 13)"},
    {"role": "user", "content": "继续"}]
STAGES.append(("3 工具报错(新增失败)", m3, "high"))

# 阶段 4：同样的错再发一次
STAGES.append(("4 同一错误重复", m3, "micro"))

print("%-22s %9s %8s %6s %-10s  %s" % ("阶段", "墙钟", "思考字", "调用", "finish", "错误"))
print("-" * 88)
for name, msgs, _want in STAGES:
    wall, rc, ntc, fin, err = call(msgs)
    print("%-22s %8.1fs %8d %6d %-10s  %s"
          % (name, wall, rc, ntc, fin or "-", err or ""))
