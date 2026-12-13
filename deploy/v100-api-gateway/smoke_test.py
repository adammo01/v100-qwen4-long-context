#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""网关冒烟：验鉴权、透传、流式、路径白名单。key 从文件读，不打印。"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8085"
KEY = Path.home().joinpath(".vllm-api-key").read_text(encoding="utf-8").split()[0]


def call(method, path, body=None, key=None, raw=False, timeout=180):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("Authorization", "Bearer " + key)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if raw:
                chunks = []
                while True:
                    b = r.read(256)
                    if not b:
                        break
                    chunks.append(b)
                return r.status, b"".join(chunks), time.time() - t0
            return r.status, r.read(), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read(), time.time() - t0


def main():
    results = []

    st, body, _ = call("GET", "/v1/models")
    results.append(("无 key -> /v1/models", st, st == 401))

    st, body, _ = call("GET", "/v1/models", key="wrong-key-000")
    results.append(("错 key -> /v1/models", st, st == 401))

    st, body, _ = call("GET", "/metrics", key=KEY)
    results.append(("/metrics 应被挡", st, st == 404))

    st, body, el = call("GET", "/v1/models", key=KEY)
    model = "?"
    try:
        model = json.loads(body)["data"][0]["id"]
    except Exception:
        pass
    results.append(("正确 key -> /v1/models (%s) %.2fs" % (model, el), st, st == 200 and model != "?"))

    st, body, el = call("POST", "/v1/chat/completions", {
        "model": model, "messages": [{"role": "user", "content": "只回答两个字：收到"}],
        "max_tokens": 16, "temperature": 0,
    }, key=KEY)
    ok = False
    try:
        d = json.loads(body)
        txt = d["choices"][0]["message"]["content"].strip()
        ok = st == 200 and bool(txt)
        results.append(("非流式 chat (%r) %.2fs" % (txt[:12], el), st, ok))
    except Exception as e:
        results.append(("非流式 chat 解析失败 %r" % (e,), st, False))

    st, body, el = call("POST", "/v1/chat/completions", {
        "model": model, "messages": [{"role": "user", "content": "数到二十，每个数字一行"}],
        "max_tokens": 128, "temperature": 0, "stream": True,
    }, key=KEY, raw=True)
    events = body.count(b"data: ")
    done = b"[DONE]" in body
    results.append(("流式 SSE (%d 帧, DONE=%s) %.2fs" % (events, done, el), st,
                    st == 200 and events > 3 and done))

    print("%-46s %-5s %s" % ("用例", "HTTP", "结果"))
    allok = True
    for name, st, ok in results:
        print("%-46s %-5s %s" % (name, st, "PASS" if ok else "FAIL"))
        allok = allok and ok
    print("\n总体:", "PASS" if allok else "FAIL")
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main())
