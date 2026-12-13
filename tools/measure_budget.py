#!/usr/bin/env python3
"""验证「思考预算」两段式能否造出介于 none 与 low 之间的中间档。

思路：
  第一段：enable_thinking=true, max_tokens=budget → 只拿思考（答案会被截断，是预期的）
  第二段：把第一段的思考原文塞回上下文，enable_thinking=false → 只要答案

若成立，就能按 budget 精确控制「想多少」，而不是被模型自己决定。
"""
import json, time, urllib.request

TASK = ("一个 Python 服务报 KeyError: 'sig'，出错行 st[\"sig\"] = sig，"
        "初始化 STATE.setdefault(key, {})[\"gate\"] = 1。"
        "判断最可能的根因，并给 1 条验证命令，答案是 72 字以内。")

CORRECT_HINT = "__setitem__"   # low 档给出的正确方向：st 不是普通 dict


def call(url, body, timeout=180):
    body = dict(body, stream=True, stream_options={"include_usage": True})
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    ttft, rc, ac, usage = None, [], [], None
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
                    if ch.get("finish_reason"):
                        usage = usage or {}
                        usage["_finish"] = ch["finish_reason"]
                    x = d.get("reasoning_content") or d.get("reasoning")
                    c = d.get("content")
                    if x:
                        rc.append(x)
                    if c:
                        if ttft is None:
                            ttft = time.time() - t0
                        ac.append(c)
    except Exception as e:
        return {"err": "%s: %s" % (type(e).__name__, str(e)[:110]),
                "wall": time.time() - t0, "r": "", "a": "", "usage": {}}
    return {"err": None, "wall": time.time() - t0,
            "ttft": round(ttft, 2) if ttft else None,
            "r": "".join(rc), "a": "".join(ac), "usage": usage or {}}


def two_stage(url, budget):
    t0 = time.time()
    # 第一段：只买思考
    s1 = call(url, {"model": "qwen3.8-27b",
                    "messages": [{"role": "user", "content": TASK}],
                    "max_tokens": budget, "temperature": 0.3,
                    "enable_thinking": True})
    if s1["err"]:
        return {"tag": "预算%d" % budget, "err": s1["err"], "wall": time.time() - t0}
    thought = s1["r"]
    # 第二段：带思考要答案
    s2 = call(url, {"model": "qwen3.8-27b",
                    "messages": [
                        {"role": "user", "content": TASK},
                        {"role": "user", "content":
                         "你刚才的思考如下（可能被长度预算截断）：\n\n" + thought +
                         "\n\n---\n不要再展开思考，直接给出最终结论和一条验证命令。"}],
                    "max_tokens": 600, "temperature": 0.3,
                    "enable_thinking": False})
    wall = time.time() - t0
    ans = s2["a"]
    return {"tag": "预算%d" % budget, "err": s2["err"], "wall": round(wall, 2),
            "think_chars": len(thought), "think_tok": s1["usage"].get("completion_tokens"),
            "s1_wall": round(s1["wall"], 2), "s2_wall": round(s2["wall"], 2),
            "answer": ans, "answer_chars": len(ans),
            "hit": CORRECT_HINT in ans}


def single(url, effort, tag):
    t0 = time.time()
    b = {"model": "qwen3.8-27b", "messages": [{"role": "user", "content": TASK}],
         "max_tokens": 3000, "temperature": 0.3}
    if effort:
        b["reasoning_effort"] = effort
    s = call(url, b)
    ans = s["a"]
    return {"tag": tag, "err": s["err"], "wall": round(time.time() - t0, 2),
            "think_chars": len(s["r"]),
            "think_tok": s["usage"].get("completion_tokens"),
            "answer": ans, "answer_chars": len(ans),
            "hit": CORRECT_HINT in ans}


url = "http://127.0.0.1:8082/v1/chat/completions"
rows = []
rows.append(single(url, None, "none基线"))
for b in (120, 240, 480):
    rows.append(two_stage(url, b))
rows.append(single(url, "low", "low对照"))

print("=" * 80)
for r in rows:
    if r.get("err"):
        print("%-10s ERROR %s" % (r["tag"], r["err"]))
        continue
    print("%-10s 总%6.2fs  思考%5d字(%s tok)  答案%4d字  命中正确方向=%s"
          % (r["tag"], r["wall"], r["think_chars"], r["think_tok"],
             r["answer_chars"], "是" if r["hit"] else "否"))
    print("           答案: %s" % (r["answer"][:160].replace("\n", " ") or "(空)"))
print("=" * 80)
