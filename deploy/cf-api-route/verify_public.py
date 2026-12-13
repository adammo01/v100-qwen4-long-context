#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公网端到端验证：DNS → CF 边缘 → 隧道 → 网关(8085) → vLLM。

不打印 key；同时回归监控页 v100.vidapi.de5.net 是否仍正常。
"""
import json
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HOST = "ai.vidapi.de5.net"
MON = "https://v100.vidapi.de5.net/"
KEY = Path.home().joinpath(".vllm-api-key").read_text(encoding="utf-8").split()[0]


def req(url, method="GET", body=None, key=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    if key:
        r.add_header("Authorization", "Bearer " + key)
    t0 = time.time()
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read(), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read(), time.time() - t0
    except Exception as e:
        return None, repr(e).encode(), time.time() - t0


def main():
    rows = []

    try:
        ips = sorted({x[4][0] for x in socket.getaddrinfo(HOST, 443)})
        rows.append(("DNS %s -> %s" % (HOST, ",".join(ips)), "ok", True))
    except Exception as e:
        rows.append(("DNS 解析失败 %r" % (e,), "err", False))

    st, body, el = req("https://%s/v1/models" % HOST, timeout=60)
    rows.append(("公网 无key /v1/models (%.1fs)" % el, st, st == 401))

    st, body, el = req("https://%s/v1/models" % HOST, key=KEY, timeout=60)
    model = "?"
    try:
        model = json.loads(body)["data"][0]["id"]
    except Exception:
        pass
    rows.append(("公网 带key /v1/models %s (%.1fs)" % (model, el), st, st == 200 and model != "?"))

    st, body, el = req("https://%s/v1/chat/completions" % HOST, "POST", {
        "model": model, "messages": [{"role": "user", "content": "只回两个字：通了"}],
        "max_tokens": 16, "temperature": 0,
    }, key=KEY)
    txt = ""
    try:
        txt = json.loads(body)["choices"][0]["message"]["content"].strip()
    except Exception:
        pass
    rows.append(("公网 chat %r (%.1fs)" % (txt[:10], el), st, st == 200 and bool(txt)))

    st, body, el = req(MON, timeout=60)
    rows.append(("回归 监控页 v100.* (%.1fs)" % el, st, st == 200 and len(body) > 1000))

    print("%-52s %-6s %s" % ("用例", "状态", "结果"))
    allok = True
    for name, st, ok in rows:
        print("%-52s %-6s %s" % (name, st, "PASS" if ok else "FAIL"))
        allok = allok and bool(ok)
    if not allok and rows:
        print("\n最后一条响应体片段:", rows[-1])
    print("\n总体:", "PASS" if allok else "FAIL")
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main())
