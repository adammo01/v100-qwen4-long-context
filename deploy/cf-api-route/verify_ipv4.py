#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""带 key 的完整公网验证，强制 IPv4（本机 DNS 只回 AAAA，IPv6 出网不通）。

不打印 key：从 ~/.vllm-api-key 读入内存，直接拼 header。
SNI 用真实域名（CF 按 SNI 选站点），TCP 连到指定 IPv4。
"""
import http.client
import json
import socket
import ssl
import sys
import time
from pathlib import Path

HOST = "ai.vidapi.de5.net"
IPS = ["104.21.28.47", "172.67.144.61"]
KEY = Path.home().joinpath(".vllm-api-key").read_text(encoding="utf-8").split()[0]


def conn_to(ip):
    ctx = ssl.create_default_context()
    raw = socket.create_connection((ip, 443), timeout=20)
    tls = ctx.wrap_socket(raw, server_hostname=HOST)
    c = http.client.HTTPSConnection(HOST, 443, timeout=180, context=ctx)
    c.sock = tls
    return c


def call(method, path, body=None, key=None, ip=None):
    ip = ip or IPS[0]
    c = conn_to(ip)
    headers = {"Host": HOST, "User-Agent": "v100-verify/1"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = "Bearer " + key
    t0 = time.time()
    try:
        c.request(method, path, body=data, headers=headers)
        r = c.getresponse()
        payload = r.read()
        return r.status, payload, time.time() - t0
    except Exception as e:
        return None, repr(e).encode(), time.time() - t0
    finally:
        try:
            c.close()
        except Exception:
            pass


def main():
    rows = []
    st, body, el = call("GET", "/v1/models")
    rows.append(("公网 无key /v1/models (%.1fs)" % el, st, st == 401))

    st, body, el = call("GET", "/v1/models", key=KEY)
    model = "?"
    try:
        model = json.loads(body)["data"][0]["id"]
    except Exception:
        pass
    rows.append(("公网 带key /v1/models %s (%.1fs)" % (model, el), st, st == 200 and model != "?"))

    st, body, el = call("POST", "/v1/chat/completions", {
        "model": model, "messages": [{"role": "user", "content": "只回两个字：通了"}],
        "max_tokens": 16, "temperature": 0,
    }, key=KEY)
    txt = ""
    try:
        txt = json.loads(body)["choices"][0]["message"]["content"].strip()
    except Exception:
        pass
    rows.append(("公网 非流式 chat %r (%.1fs)" % (txt[:10], el), st, st == 200 and bool(txt)))

    print("%-50s %-6s %s" % ("用例", "状态", "结果"))
    allok = True
    for name, st, ok in rows:
        print("%-50s %-6s %s" % (name, st, "PASS" if ok else "FAIL"))
        allok = allok and bool(ok)
    print("\n总体:", "PASS" if allok else "FAIL")
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main())
