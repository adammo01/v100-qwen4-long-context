#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""判定实验：网关(aiohttp)是否处理 Expect: 100-continue。

做法：连 8085，发带 Expect 的 POST 头但先不发 body，看 3 秒内：
  - 收到 "HTTP/1.1 100 Continue" → 服务端支持，假设不成立
  - 什么都没收到          → 服务端在等 body，客户端在等 100 = 死锁（假设成立）
再发一次不带 Expect 的同样请求作对照（应当立刻拿到响应）。
"""
import socket
import sys
import time

HOST, PORT = "127.0.0.1", 8085
BODY = b'{"model":"Qwen4-35B-A3B-NVFP4","messages":[{"role":"user","content":"hi"}],"max_tokens":4}'
KEY = open("/home/ubuntu/.vllm-api-key", encoding="utf-8").read().split()[0]


def head(expect: bool) -> bytes:
    lines = [
        "POST /v1/chat/completions HTTP/1.1",
        "Host: ai.vidapi.de5.net",
        "Content-Type: application/json",
        "Authorization: Bearer " + KEY,
        "Content-Length: %d" % len(BODY),
    ]
    if expect:
        lines.append("Expect: 100-continue")
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


def probe(expect: bool):
    s = socket.create_connection((HOST, PORT), timeout=5)
    s.settimeout(3.0)
    s.sendall(head(expect))
    if expect:
        t0 = time.time()
        try:
            first = s.recv(200)
        except socket.timeout:
            first = "<3s 内无任何响应>".encode("utf-8")
        got100 = b"100 Continue" in first
        print("Expect 分支：首个响应 = %r  收到100=%s  %.2fs" % (first[:60], got100, time.time() - t0))
        # 客户端此时才发 body（模拟等待 100 的客户端）
        s.sendall(BODY)
    else:
        s.sendall(BODY)
        first = b""
    # 收集后续
    s.settimeout(20)
    buf = first if expect else b""
    try:
        while True:
            d = s.recv(4096)
            if not d:
                break
            buf += d
            if b"\r\n\r\n" in buf and (b"{" in buf):
                break
    except socket.timeout:
        pass
    s.close()
    return buf


if __name__ == "__main__":
    print("=== 不带 Expect（对照）===")
    r = probe(False)
    print("  首行:", r.split(b"\r\n")[0][:60])
    print("=== 带 Expect ===")
    r = probe(True)
    print("  首行:", r.split(b"\r\n")[0][:60])
    sys.exit(0)
