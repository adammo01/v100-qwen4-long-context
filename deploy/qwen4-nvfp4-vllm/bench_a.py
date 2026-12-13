import json, time, urllib.request

BASE = "http://127.0.0.1:8084"
MODEL = "Qwen4-35B-A3B-NVFP4"


def run(messages, max_tokens=400, thinking=False):
    payload = {
        "model": MODEL, "messages": messages, "max_tokens": max_tokens,
        "temperature": 0.0, "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": thinking},
    }
    req = urllib.request.Request(BASE + "/v1/chat/completions",
                                data=json.dumps(payload).encode(),
                                headers={"Content-Type": "application/json"})
    t0 = time.perf_counter(); ttft = None; ct = None; pt = None; ch = []; fin = None
    with urllib.request.urlopen(req, timeout=900) as r:
        for raw in r:
            l = raw.decode("utf-8", "ignore").strip()
            if not l.startswith("data:"):
                continue
            d0 = l[5:].strip()
            if d0 == "[DONE]":
                break
            try:
                d = json.loads(d0)
            except Exception:
                continue
            if d.get("usage"):
                ct = d["usage"].get("completion_tokens")
                pt = d["usage"].get("prompt_tokens")
            c = d.get("choices") or []
            if c:
                if c[0].get("finish_reason"):
                    fin = c[0]["finish_reason"]
                dl = c[0].get("delta") or {}
                t = dl.get("content") or dl.get("reasoning_content") or ""
                if t:
                    if ttft is None:
                        ttft = time.perf_counter() - t0
                    ch.append(t)
    return dict(ttft=ttft, total=time.perf_counter() - t0, ct=ct, pt=pt, fin=fin, text="".join(ch))


CASES = [
    ("代码-算法实现", "用 Python 写一个带路径压缩与按秩合并的并查集，支持 union/find/connected，并给出解决「岛屿数量」问题的完整可运行代码。只给代码，不要解释。", 420),
    ("中文-长文写作", "请写一篇约 600 字的中文短文，主题是「为什么固态硬盘的写入放大会影响寿命」，面向非技术读者，要求有比喻、分点、有结论。", 520),
    ("数学-多步推理", "一个水池有甲乙两个进水管和一个出水管。甲管单开 4 小时注满，乙管单开 6 小时注满，出水管单开 8 小时放空。三管同时开，多少小时注满？请给出计算过程。", 400),
    ("结构化-JSON输出", "把这段招聘信息抽取成 JSON，字段 title,company,salary_min,salary_max,city,years_required,skills(数组)。只输出 JSON：「字节跳动招聘高级后端工程师，北京，5年以上经验，月薪 40k-70k，要求熟悉 Go、Kubernetes、MySQL」", 300),
    ("英文-技术解释", "Explain in about 250 words how tensor parallelism splits a transformer layer across GPUs, and why it needs an all-reduce after each attention and MLP block.", 400),
]

print("=" * 92)
print("A) 单路 · 五类真实任务（关闭思考）")
print("=" * 92)
hdr = f"{'task':<16}{'TTFT':>10}{'total':>9}{'out_tok':>9}{'decode':>10}{'in_tok':>8}  finish"
print(hdr)
for name, p, mt in CASES:
    try:
        r = run([{"role": "user", "content": p}], mt, False)
        ct = r["ct"] or 0
        tf = r["ttft"] or 0
        dec = (ct - 1) / max(r["total"] - tf, 1e-6) if ct else 0
        print(f"{name:<16}{tf*1000:>9.1f}ms{r['total']:>8.2f}s{ct:>8d}{dec:>10.1f}{r['pt'] or 0:>8d}  {r['fin']}")
    except Exception as e:
        print(f"{name:<16} EXC {e}")

print()
print("=" * 92)
print("质量抽检：中文长文（看是否分点+比喻+结论，非技术读者可读）")
print("=" * 92)
r = run([{"role": "user", "content": CASES[1][1]}], 520, False)
print(r["text"][:900])
