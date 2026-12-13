# -*- coding: utf-8 -*-
"""验证 8770 的 vLLM 实时口径：请求期间逐秒取快照，打印 decode/prefill/KV。"""
import json
import threading
import time
import urllib.request

API = "http://127.0.0.1:8770/api/snapshot"
LLM = "http://127.0.0.1:8084/v1/chat/completions"
PROMPT_TOK = 20000
OUT_TOK = 600

mark = {"t0": None, "t1": None, "usage": None, "err": None}


def fire():
    text = ("编号序列 丙9 " * int(PROMPT_TOK / 5))
    body = {
        "model": "Qwen4-35B-A3B-NVFP4",
        "messages": [{"role": "user", "content": text + "\n\n用 300 字说明上面文本的构成。"}],
        "max_tokens": OUT_TOK,
        "temperature": 0,
    }
    req = urllib.request.Request(
        LLM, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    mark["t0"] = time.time()
    try:
        r = json.loads(urllib.request.urlopen(req, timeout=900).read())
        mark["usage"] = r.get("usage")
    except Exception as e:
        mark["err"] = repr(e)
    mark["t1"] = time.time()


def snap():
    try:
        with urllib.request.urlopen(API, timeout=4) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"_err": repr(e)}


th = threading.Thread(target=fire)
th.start()
time.sleep(1.2)

print("%5s %8s %8s %6s %9s %9s" % ("t", "decode", "prefill", "active", "kv_tok", "kv%"))
t_start = time.time()
while time.time() - t_start < 40:
    d = snap()
    e = d.get("engine") or {}
    print(
        "%5.1f %8s %8s %6s %9s %9s"
        % (
            time.time() - t_start,
            e.get("decode"),
            e.get("prefill"),
            e.get("active"),
            e.get("kv_tok"),
            e.get("kv"),
        )
    )
    if mark["t1"] and time.time() - mark["t1"] > 3:
        break
    time.sleep(1.0)

th.join(timeout=5)
if mark["t0"] and mark["t1"]:
    el = mark["t1"] - mark["t0"]
    u = mark["usage"] or {}
    print("\n请求耗时 %.2fs  usage=%s" % (el, u))
    print("退出后 engine: %s" % json.dumps(snap().get("engine"), ensure_ascii=False))
if mark["err"]:
    print("ERR", mark["err"])
