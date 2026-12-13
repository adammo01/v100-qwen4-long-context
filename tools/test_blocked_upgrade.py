#!/usr/bin/env python3
"""端到端验证受阻升档：连续重复同一个 tool_call，看 loopguard 是否注入纠正并升级思考。

这条路径直接对应用户的担心「不思考就会反复做重复的事」。
"""
import json, time, urllib.request

URL = "http://127.0.0.1:8080/v1/chat/completions"


def build(repeat):
    msgs = [{"role": "user", "content": "把这个项目的测试跑通，失败就修。"}]
    for i in range(repeat):
        cid = "call_%d" % i
        msgs.append({"role": "assistant", "content": "",
                     "tool_calls": [{"id": cid, "type": "function",
                                     "function": {"name": "Bash",
                                                  "arguments": json.dumps({"command": "npm test"})}}]})
        msgs.append({"role": "tool", "tool_call_id": cid,
                     "content": "Error: Cannot find module 'jest'\n    at Module._resolveFilename"})
    return msgs


def send(repeat, tag):
    body = {"model": "qwen3.8-27b", "messages": build(repeat),
            "max_tokens": 400, "temperature": 0.3, "stream": False}
    req = urllib.request.Request(URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            d = json.loads(r.read())
    except Exception as e:
        print("%-8s ERROR %s" % (tag, str(e)[:120]))
        return None
    wall = time.time() - t0
    msg = (d.get("choices") or [{}])[0].get("message") or {}
    content = (msg.get("content") or "")[:220].replace("\n", " ")
    u = d.get("usage") or {}
    print("%-8s %.2fs  完成tok=%s" % (tag, wall, u.get("completion_tokens")))
    print("         回答: %s" % content)
    return d


print("=== 1. 单次失败（不该升档）===")
send(1, "repeat=1")
print("=== 2. 连续 3 次相同失败（应触发 inject + 升档）===")
send(3, "repeat=3")
print("=== 3. 连续 5 次相同失败（应触发 family 提示）===")
send(5, "repeat=5")
