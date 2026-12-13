#!/usr/bin/env python3
"""最终策略验证：按请求类型分流 —— Agent(有工具) 用 JevStyle，纯聊天用规则层
同时统计实际调用率与延迟成本
"""
import sys
import time

sys.path.insert(0, "/home/ubuntu/bin")
from think_router import decide as rule_decide
from test_jev_hard import CASES, summarize, OPTIONS

TH = 0.30


def has_tools(body):
    return bool(body.get("tools"))


def main():
    from jev_style import JevStyle, choice
    data = []
    with JevStyle(base_url="http://127.0.0.1:8765", timeout=60.0) as model:
        for name, body, want in CASES:
            r_need, reasons, r_score = rule_decide(body)[:3]
            t = time.time()
            try:
                res = model.decide(summarize(body), {"route": choice(
                    "这个请求需要开启深度推理（多花时间思考）吗？", OPTIONS)})
                p = float(res["answers"]["route"]["probabilities"].get("deep", 0))
            except Exception:
                p = -1
            dt = time.time() - t
            data.append({"name": name, "want": want, "rule": r_need,
                         "score": r_score, "p": p, "dt": dt,
                         "tools": has_tools(body)})

    n = len(data)
    print("=== 策略对比（阈值 %.2f，漏判代价更高）===" % TH)
    print("%-34s %-10s %-6s %-6s %s" % ("策略", "准确率", "漏判", "误判", "JevStyle 调用率"))
    print("-" * 82)

    def report(label, pred_fn, use_model_fn):
        ok = miss = fp = called = 0
        for d in data:
            pred, used = pred_fn(d), use_model_fn(d)
            called += used
            if pred == d["want"]:
                ok += 1
            elif d["want"] and not pred:
                miss += 1
            else:
                fp += 1
        print("%-34s %-10s %-6d %-6d %.0f%%" % (
            label, "%d/%d=%.0f%%" % (ok, n, 100.0 * ok / n), miss, fp,
            100.0 * called / n))

    # 基准
    report("① 规则层单用（永不调模型）",
           lambda d: d["rule"], lambda d: False)
    report("② JevStyle 单用（每请求都调）",
           lambda d: d["p"] >= TH, lambda d: True)
    report("③ 融合OR（任一判思考即开）",
           lambda d: d["rule"] or d["p"] >= TH, lambda d: True)
    # 分流：Agent 用模型，聊天用规则
    report("④ Agent→模型 / 聊天→规则",
           lambda d: (d["p"] >= TH) if d["tools"] else d["rule"],
           lambda d: d["tools"])
    # 分流 + 规则强信号跳过模型
    report("⑤ ④ + 规则强信号跳过模型",
           lambda d: (d["p"] >= TH) if (d["tools"] and abs(d["score"]) < 2)
           else d["rule"],
           lambda d: d["tools"] and abs(d["score"]) < 2)

    print()
    print("=== 明细（策略④）===")
    print("%-16s %-6s %-8s %-6s %-6s %s" % ("用例", "期望", "类型", "规则", "jev", "最终"))
    for d in data:
        pred = (d["p"] >= TH) if d["tools"] else d["rule"]
        mark = "" if pred == d["want"] else "  ← 错"
        print("%-16s %-6s %-8s %-6s %-6.2f %s%s" % (
            d["name"], "思考" if d["want"] else "不思考",
            "Agent" if d["tools"] else "聊天",
            "思考" if d["rule"] else "不思考", d["p"],
            "思考" if pred else "不思考", mark))

    lat = sorted(d["dt"] for d in data if d["dt"] > 0)
    if lat:
        print()
        print("JevStyle 单次延迟: 中位 %.2fs  最慢 %.2fs" % (lat[len(lat) // 2], lat[-1]))
        agent_ratio = sum(1 for d in data if d["tools"]) / n
        print("若按策略④：约 %.0f%% 的请求付这 0.7s；Agent 请求本体通常 3-10s，"
              "占比约 %.0f%%-%.0f%%" % (
                  agent_ratio * 100, 0.7 / 10 * 100, 0.7 / 3 * 100))


if __name__ == "__main__":
    main()
