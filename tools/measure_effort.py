#!/usr/bin/env python3
"""实测 reasoning_effort 各档位：思考深度到底有没有分层、代价多大、答案还对不对。

对同一道需要推理的题，逐档请求，记录：
  reasoning 字符数 / 答案 token 数 / 首 token 延迟 / 总时长 / 答案是否正确
"""
import argparse, json, time, urllib.request

PROMPT = """一个 Python 服务里出现了这个报错，日志如下：

  File "loopguard.py", line 412, in handle
    st["sig"] = sig
  KeyError: 'sig'

代码里 STATE 是这样初始化的：
  STATE.setdefault(key, {})["gate"] = 1

请判断：最可能的根因是什么？给出 1 条可直接验证的检查命令。
要求：只回答根因和命令，不要解释过程。"""

LEVELS = ["none", "minimal", "low", "medium", "high"]


def run(url, level, timeout=300):
    body = {
        "model": "qwen3.8-27b",
        "messages": [{"role": "user", "content": PROMPT}],
        "max_tokens": 1200,
        "temperature": 0.3,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if level == "default":
        pass
    else:
        body["reasoning_effort"] = level
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    ttft = None
    reasoning, answer = [], []
    usage = None
    err = None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            buf = b""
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
                        reasoning.append(rc)
                    if c:
                        if ttft is None:
                            ttft = time.time() - t0
                        answer.append(c)
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, str(e)[:160])
    wall = time.time() - t0
    u = usage or {}
    rtext = "".join(reasoning)
    atext = "".join(answer)
    return {
        "level": level, "err": err, "wall": round(wall, 2),
        "ttft": round(ttft, 2) if ttft else None,
        "reason_chars": len(rtext), "answer_chars": len(atext),
        "prompt_tokens": u.get("prompt_tokens"),
        "completion_tokens": u.get("completion_tokens"),
        "reason_preview": rtext[:110].replace("\n", " "),
        "answer_preview": atext[:150].replace("\n", " "),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8080/v1/chat/completions")
    ap.add_argument("--levels", default=",".join(LEVELS))
    a = ap.parse_args()
    rows = []
    for lv in a.levels.split(","):
        r = run(a.url, lv)
        rows.append(r)
        print("=" * 78)
        print("[%-8s] wall=%ss ttft=%ss  reason=%d字符  answer=%d字符  completion=%s"
              % (r["level"], r["wall"], r["ttft"], r["reason_chars"],
                 r["answer_chars"], r["completion_tokens"]))
        if r["err"]:
            print("  ERROR:", r["err"])
        else:
            if r["reason_preview"]:
                print("  思考:", r["reason_preview"])
            print("  回答:", r["answer_preview"])
    print("=" * 78)
    print("%-8s %8s %8s %10s %10s %8s" %
          ("档位", "总时长", "TTFT", "思考字符", "回答字符", "完成tok"))
    for r in rows:
        print("%-8s %8s %8s %10d %10d %8s" %
              (r["level"], r["wall"], r["ttft"], r["reason_chars"],
               r["answer_chars"], r["completion_tokens"]))


if __name__ == "__main__":
    main()
