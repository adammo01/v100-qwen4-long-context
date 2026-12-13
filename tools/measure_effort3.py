#!/usr/bin/env python3
"""对比三种「开思考」写法实际落入哪个档位。

当前 loopguard 注入的是 enable_thinking=true，但引擎同时支持 reasoning_effort。
若 true 落到最高档，那就是「雷霆思考」的根源；改成 low 可直接压掉大部分思考量。
"""
import json, time, urllib.request

TASK = ("一个 Python 服务报 KeyError: 'sig'，出错行是 st[\"sig\"] = sig，"
        "初始化是 STATE.setdefault(key, {})[\"gate\"] = 1。"
        "判断最可能的根因，并给 1 条验证命令。")

CASES = [
    ("enable_thinking=true", {"enable_thinking": True}),
    ("reasoning_effort=low", {"reasoning_effort": "low"}),
    ("两个都给(low)",         {"enable_thinking": True, "reasoning_effort": "low"}),
    ("baseline none",        {}),
]


def run(url, extra):
    body = {"model": "qwen3.8-27b",
            "messages": [{"role": "user", "content": TASK}],
            "max_tokens": 3000, "temperature": 0.3, "stream": True,
            "stream_options": {"include_usage": True}}
    body.update(extra)
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    ttft = None
    rc, ac = [], []
    usage = None
    err = None
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            for raw in r:
                if not raw.startswith(b"data:"):
                    continue
                p = raw[5:].strip()
                if p == b"[DONE]":
                    break
                try:
                    o = json.loads(p)
                except Exception:
                    continue
                if o.get("usage"):
                    usage = o["usage"]
                for ch in o.get("choices", []):
                    d = ch.get("delta") or {}
                    x = d.get("reasoning_content") or d.get("reasoning")
                    c = d.get("content")
                    if x:
                        rc.append(x)
                    if c:
                        if ttft is None:
                            ttft = time.time() - t0
                        ac.append(c)
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, str(e)[:120])
    return {"err": err, "wall": round(time.time() - t0, 2),
            "ttft": round(ttft, 2) if ttft else None,
            "r": len("".join(rc)), "a": len("".join(ac)),
            "ctok": (usage or {}).get("completion_tokens")}


url = "http://127.0.0.1:8082/v1/chat/completions"
print("%-22s %7s %7s %9s %9s %8s" % ("写法", "总时长", "TTFT", "思考字符", "回答字符", "完成tok"))
print("-" * 74)
for tag, extra in CASES:
    r = run(url, extra)
    print("%-22s %7s %7s %9d %9d %8s" % (tag, r["wall"], r["ttft"], r["r"], r["a"], r["ctok"]))
    if r["err"]:
        print("   ERROR:", r["err"])
