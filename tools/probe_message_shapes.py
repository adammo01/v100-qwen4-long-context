#!/usr/bin/env python3
"""探测 ninfer 对消息结构的校验边界（回归用）。

背景（2026-11-28）：客户端报 400 `tool messages must contain string content`，
但引擎日志里**一条记录都没有** —— 因为这类校验发生在打 `[req N]` 之前。
本脚本把已知会触发 400 的几种结构固化下来，改 loopguard 后跑一遍即可回归。

用法：
  python3 probe_message_shapes.py                      # 默认探直连 8082
  python3 probe_message_shapes.py http://127.0.0.1:8080  # 探经代理（应全部 200）

期望：
  直连 8082 —— 前四项 400（引擎本身不接受），最后一项 200
  经 8080   —— 全部 200（由 normalize_message_shapes 兜住）
"""
import json
import sys
import urllib.error
import urllib.request

BASE_URL = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8082").rstrip("/")
URL = BASE_URL + "/v1/chat/completions"

TC_OK = {"id": "c1", "type": "function",
         "function": {"name": "read_file", "arguments": "{}"}}
USER = [{"role": "user", "content": "读文件"}]


def send(label, msgs, max_tokens=16):
    body = {"model": "qwen3.8-27b", "messages": msgs,
            "max_tokens": max_tokens, "stream": False}
    req = urllib.request.Request(URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            print("%-30s -> %s 正常" % (label, r.status))
            return True
    except urllib.error.HTTPError as e:
        print("%-30s -> %s %s" % (label, e.code,
                                  e.read().decode("utf-8", "replace")[:140]))
        return False
    except Exception as e:
        print("%-30s -> %s %s" % (label, type(e).__name__, str(e)[:70]))
        return False


def main():
    print("target = %s\n" % URL)
    send("1 tool.content=数组",
         USER + [{"role": "assistant", "content": "", "tool_calls": [TC_OK]},
                 {"role": "tool", "tool_call_id": "c1",
                  "content": [{"type": "text", "text": "ok"}]}])
    send("2 tool.content=null",
         USER + [{"role": "assistant", "content": "", "tool_calls": [TC_OK]},
                 {"role": "tool", "tool_call_id": "c1", "content": None}])
    send("3 arguments=dict",
         USER + [{"role": "assistant", "content": "", "tool_calls": [
             {"id": "c1", "type": "function",
              "function": {"name": "read_file", "arguments": {"path": "/tmp"}}}]},
             {"role": "tool", "tool_call_id": "c1", "content": "ok"}])
    send("4 reasoning_content=list",
         USER + [{"role": "assistant", "content": "答",
                  "reasoning_content": [{"type": "text", "text": "想"}]},
                 {"role": "user", "content": "继续"}])
    send("5 tool 缺 tool_call_id",
         USER + [{"role": "assistant", "content": "", "tool_calls": [TC_OK]},
                 {"role": "tool", "content": "ok"}])
    send("6 全部规范（对照）",
         USER + [{"role": "assistant", "content": "", "tool_calls": [TC_OK]},
                 {"role": "tool", "tool_call_id": "c1", "content": "ok"}])


if __name__ == "__main__":
    main()
