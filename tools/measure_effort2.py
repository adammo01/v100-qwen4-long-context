#!/usr/bin/env python3
"""思考档位成本表：每档实际烧多少 reasoning token、多久出答案、答案对不对。

同时验证一个关键假设：在 low 档下用引导语能否把思考压到"想一点点"，
而不是像无引导时那样一开口就写 800+ token。
"""
import argparse, json, time, urllib.request

TASK = """一个 Python 服务里出现了这个报错：

  File "loopguard.py", line 412, in handle
    st["sig"] = sig
  KeyError: 'sig'

代码里 STATE 是这样初始化的：
  STATE.setdefault(key, {})["gate"] = 1

判断最可能的根因，并给 1 条可直接验证的检查命令。"""

GUIDE = "\n\n先在心里判断，最多写 2 句话的思考，然后立即给出结论和命令。不要展开分析。"

CASES = [
    ("none",   "",      "关思考"),
    ("low",    "",      "低档-无引导"),
    ("low",    GUIDE,   "低档+引导"),
    ("medium", "",      "中档"),
    ("xhigh",  "",      "超高档"),
]


def run(url, level, guide, tag, timeout=300):
    body = {
        "model": "qwen3.8-27b",
        "messages": [{"role": "user", "content": TASK + guide}],
        "max_tokens": 3000,
        "temperature": 0.3,
        "stream": True,
        "stream_options": {"include_usage": True},
        "reasoning_effort": level,
    }
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    ttft = None
    rbuf, abuf = [], []
    usage, err = None, None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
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
                    rc = d.get("reasoning_content") or d.get("reasoning")
                    c = d.get("content")
                    if rc:
                        rbuf.append(rc)
                    if c:
                        if ttft is None:
                            ttft = time.time() - t0
                        abuf.append(c)
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, str(e)[:140])
    wall = time.time() - t0
    u = usage or {}
    return {
        "tag": tag, "level": level, "err": err,
        "wall": round(wall, 2), "ttft": round(ttft, 2) if ttft else None,
        "reason_chars": len("".join(rbuf)), "answer_chars": len("".join(abuf)),
        "completion_tokens": u.get("completion_tokens"),
        "reason_head": "".join(rbuf)[:90].replace("\n", " "),
        "answer": "".join(abuf)[:220].replace("\n", " "),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8082/v1/chat/completions")
    a = ap.parse_args()
    rows = []
    for lv, guide, tag in CASES:
        r = run(a.url, lv, guide, tag)
        rows.append(r)
        print("=" * 76)
        print("[%s] %ss  ttft=%ss  思考=%d字  回答=%d字  completion=%s"
              % (tag, r["wall"], r["ttft"], r["reason_chars"],
                 r["answer_chars"], r["completion_tokens"]))
        if r["err"]:
            print("  ERROR:", r["err"])
        else:
            if r["reason_head"]:
                print("  思考头:", r["reason_head"])
            print("  答案:", r["answer"])
    print("=" * 76)
    print("%-12s %7s %7s %10s %10s %8s" %
          ("档位", "总时长", "TTFT", "思考字符", "回答字符", "完成tok"))
    for r in rows:
        print("%-12s %7s %7s %10d %10d %8s" %
              (r["tag"], r["wall"], r["ttft"], r["reason_chars"],
               r["answer_chars"], r["completion_tokens"]))


if __name__ == "__main__":
    main()
