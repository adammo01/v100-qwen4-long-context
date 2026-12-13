"""Qwen4-35B-A3B-NVFP4 (TP2+MTP4) 真实业务负载测试
输出每个用例的 TTFT / 解码 tok/s / 完成原因 / 输出样本，便于人工验质
"""
import json, time, threading, urllib.request, sys

BASE = "http://127.0.0.1:8084"
MODEL = "Qwen4-35B-A3B-NVFP4"


def post_stream(messages, max_tokens=400, thinking=False, extra=None, timeout=900):
    payload = {
        "model": MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": thinking},
    }
    if extra:
        payload.update(extra)
    req = urllib.request.Request(
        BASE + "/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    ttft = None
    ct = None
    pt = None
    chunks = []
    finish = None
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                d = json.loads(data)
            except Exception:
                continue
            if d.get("usage"):
                ct = d["usage"].get("completion_tokens")
                pt = d["usage"].get("prompt_tokens")
            chs = d.get("choices") or []
            if chs:
                if chs[0].get("finish_reason"):
                    finish = chs[0]["finish_reason"]
                delta = chs[0].get("delta") or {}
                txt = delta.get("content") or delta.get("reasoning_content") or ""
                if txt:
                    if ttft is None:
                        ttft = time.perf_counter() - t0
                    chunks.append(txt)
    total = time.perf_counter() - t0
    return {
        "ttft": ttft, "total": total, "ct": ct, "pt": pt,
        "finish": finish, "text": "".join(chunks),
    }


def fmt(name, r, extra=""):
    if not isinstance(r, dict):
        print(f"  {name:22s} ERR {r}")
        return
    ct = r["ct"] or 0
    ttft = r["ttft"] or 0.0
    dec = (ct - 1) / max(r["total"] - ttft, 1e-6) if ct else 0.0
    print(f"  {name:22s} TTFT={ttft*1000:7.1f}ms  总={r['total']:6.2f}s  "
          f"out={ct:4d}tok  解码={dec:6.1f} t/s  pt={r['pt']}  {r['finish']} {extra}")
    return dec


CASES = [
    ("代码-算法实现", "用 Python 写一个带路径压缩与按秩合并的并查集，支持 union/find/connected，"
                     "并给出解决「岛屿数量」问题的完整可运行代码。只给代码，不要解释。", 420),
    ("中文-长文写作", "请写一篇约 600 字的中文短文，主题是「为什么固态硬盘的写入放大会影响寿命」，"
                     "面向非技术读者，要求有比喻、分点、有结论。", 520),
    ("数学-多步推理", "一个水池有甲乙两个进水管和一个出水管。甲管单开 4 小时注满，乙管单开 6 小时注满，"
                     "出水管单开 8 小时放空。三管同时开，多少小时注满？请给出计算过程。", 400),
    ("结构化-JSON输出", "把下面这段招聘信息抽取成 JSON，字段为 title, company, salary_min, salary_max, "
                       "city, years_required, skills(数组)。输出只含 JSON："
                       "「字节跳动招聘高级后端工程师，北京，5年以上经验，月薪 40k-70k，要求熟悉 Go、Kubernetes、MySQL」", 300),
    ("英文-技术解释", "Explain in about 250 words how tensor parallelism splits a transformer layer across GPUs, "
                     "and why it needs an all-reduce after each attention and MLP block.", 400),
]


print("=" * 100)
print("A) 单路 · 五类真实任务（关闭思考，纯输出速度）")
print("=" * 100)
singles = {}
for name, prompt, mt in CASES:
    try:
        r = post_stream([{"role": "user", "content": prompt}], max_tokens=mt, thinking=False)
        d = fmt(name, r)
        singles[name] = (r, d)
    except Exception as e:
        print(f"  {name:22s} EXC {e}")

print()
print("=" * 100)
print("B) 输出样本抽检（判断质量，不只速度）")
print("=" * 100)
for name in ("代码-算法实现", "结构化-JSON输出", "数学-多步推理"):
    if name in singles:
        t = singles[name][0]["text"]
        print(f"--- {name} ---")
        print(t[:700].replace("\n\n", "\n"))
        print()

print()
print("=" * 100)
print("C) 多轮对话（4 轮，上下文累积）")
print("=" * 100)
msgs = []
turns = [
    "我在写一个物联网平台，需要设计设备鉴权方案。给三种可选方案，每种一句话。",
    "第二种方案展开说，说清密钥怎么下发和轮换。",
    "如果设备是低功耗 MCU、只有 64KB RAM，上面的方案要怎么简化？",
    "把你的结论压缩成 5 条实施清单。",
]
for i, t in enumerate(turns, 1):
    msgs.append({"role": "user", "content": t})
    try:
        r = post_stream(msgs, max_tokens=350, thinking=False)
        fmt(f"轮{i}", r, f"(history={len(msgs)}msg)")
        msgs.append({"role": "assistant", "content": r["text"]})
    except Exception as e:
        print(f"  轮{i} EXC {e}")
        break

print()
print("=" * 100)
print("D) 并发混合负载（每路任务不同，模拟真实多用户）")
print("=" * 100)
MIX = [
    "写一个二分查找的 Python 实现，含边界处理，只给代码。",
    "解释 TCP 三次握手为什么不能是两次，200 字。",
    "把 2026 年 12 月 5 日换算成 Unix 时间戳，并说明计算方法。",
    "用 SQL 写出「每个城市订单额排名前 3 的客户」，用窗口函数。",
    "写一首七言绝句，主题是冬天的服务器机房。",
    "解释 MoE 模型中专家路由的负载不均衡问题及两种缓解手段。",
    "把「库存不足，请稍后重试」翻译成英文、日文、德文。",
    "给出快速排序在最坏情况下的复杂度，并说明如何避免。",
]

for conc in (4, 8):
    results = []
    lock = threading.Lock()

    def worker(p, slot):
        try:
            r = post_stream([{"role": "user", "content": p}], max_tokens=300, thinking=False)
            with lock:
                results.append(r)
        except Exception as e:
            with lock:
                results.append({"err": str(e)})

    t0 = time.perf_counter()
    ths = [threading.Thread(target=worker, args=(MIX[i % len(MIX)], i)) for i in range(conc)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    wall = time.perf_counter() - t0
    ok = [r for r in results if "err" not in r]
    tot_tok = sum((r["ct"] or 0) for r in ok)
    decs = [((r["ct"] or 0) - 1) / max(r["total"] - (r["ttft"] or 0), 1e-6) for r in ok if r["ct"]]
    lat = sorted(r["total"] for r in ok)
    print(f"  并发={conc}: 成功 {len(ok)}/{conc}  墙钟={wall:.2f}s  "
          f"聚合={tot_tok/wall:.1f} t/s  单路解码均={sum(decs)/len(decs) if decs else 0:.1f} t/s")
    if lat:
        print(f"           延迟 min={lat[0]:.2f}s  p50={lat[len(lat)//2]:.2f}s  max={lat[-1]:.2f}s")

print()
print("=" * 100)
print("E) 长上下文 prefill（约 30K token 输入，验证 32K 窗口边缘）")
print("=" * 100)
# 造一段长文档，中间埋唯一事实
filler = ("分布式系统设计中，一致性哈希用于在节点增减时最小化数据迁移量。"
          "虚拟节点可以缓解数据倾斜，但会增加元数据开销。"
          "Raft 通过任期和日志复制保证线性一致性，选举超时通常取 150-300ms。")
doc = []
for i in range(240):
    doc.append(f"[第{i+1}段] {filler}")
doc.append("【埋点】本项目内部代号是 HALCYON-7734，部署窗口为每周二凌晨 2:30。")
for i in range(240):
    doc.append(f"[补第{i+1}段] {filler}")
long_text = "\n".join(doc)
try:
    r = post_stream(
        [{"role": "user", "content": long_text + "\n\n只回答一个问题：本项目的内部代号是什么？直接给代号。"}],
        max_tokens=60, thinking=False, timeout=1200)
    d = fmt("长上下文检索", r)
    print(f"  输入 token={r['pt']}  prefill 速度={ (r['pt'] or 0)/max(r['ttft'] or 1e-6,1e-6):.0f} t/s")
    print(f"  回答: {r['text'].strip()[:120]}")
    print(f"  判定: {'✅ 正确' if 'HALCYON' in r['text'].upper() else '❌ 未命中'}")
except Exception as e:
    print(f"  长上下文 EXC {e}")

print()
print("=" * 100)
print("F) 开启思考模式（真实默认用法，看思考链速度与质量）")
print("=" * 100)
try:
    r = post_stream([{"role": "user", "content": "有 3 个开关控制 1 盏灯，至少一个开启时灯亮。"
                                               "给出所有使灯亮的状态组合数，并列出。"}],
                    max_tokens=800, thinking=True)
    fmt("思考模式-组合数学", r)
    print(f"  输出片段: {r['text'].strip()[:300]}")
except Exception as e:
    print(f"  思考模式 EXC {e}")

print()
print("DONE")
