#!/usr/bin/env python3
"""阈值扫描 + 融合策略对比：找出最优的 JevStyle 阈值与规则/模型组合方式"""
import sys
import time

sys.path.insert(0, "/home/ubuntu/bin")
from think_router import decide as rule_decide
from test_jev_hard import CASES, summarize, OPTIONS

TAG = sys.argv[1] if len(sys.argv) > 1 else "all"


def main():
    from jev_style import JevStyle, choice
    data = []
    with JevStyle(base_url="http://127.0.0.1:8765", timeout=60.0) as model:
        for name, body, want in CASES:
            r_need, reasons, r_score = rule_decide(body)[:3]
            try:
                res = model.decide(summarize(body), {"route": choice(
                    "这个请求需要开启深度推理（多花时间思考）吗？", OPTIONS)})
                p = float(res["answers"]["route"]["probabilities"].get("deep", 0))
            except Exception:
                p = -1
            data.append((name, want, r_need, r_score, p))

    n = len(data)
    print("=== 1) JevStyle 单用：阈值扫描 ===")
    print("%-8s %-8s %-8s %s" % ("阈值", "准确率", "漏判", "误判(注:漏判代价更高)"))
    best = None
    for th in [0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60]:
        ok = miss = fp = 0
        for name, want, rn, rs, p in data:
            pred = p >= th
            if pred == want:
                ok += 1
            elif want and not pred:
                miss += 1
            else:
                fp += 1
        print("%-8.2f %-8s %-8d %d" % (th, "%d/%d=%.0f%%" % (ok, n, 100.0 * ok / n), miss, fp))
        # 目标：漏判最小优先，其次准确率
        key = (miss, -ok)
        if best is None or key < best[0]:
            best = (key, th, ok, miss, fp)
    print("→ 推荐阈值 %.2f（漏判 %d，准确率 %d/%d）" % (best[1], best[3], best[2], n))

    print()
    print("=== 2) 规则层单用 ===")
    ok = miss = fp = 0
    for name, want, rn, rs, p in data:
        if rn == want:
            ok += 1
        elif want and not rn:
            miss += 1
        else:
            fp += 1
    print("准确率 %d/%d=%.0f%%  漏判 %d  误判 %d" % (ok, n, 100.0 * ok / n, miss, fp))

    print()
    print("=== 3) 融合策略 ===")
    # A: OR  —— 任一判思考就开（偏向开，漏判最少）
    for label, fn in [
        ("A) OR (任一判思考即开)", lambda rn, rs, p: rn or p >= best[1]),
        ("B) AND(都判思考才开)", lambda rn, rs, p: rn and p >= best[1]),
        ("C) 规则优先(灰区才问模型)", lambda rn, rs, p: rn if abs(rs) >= 2 else (p >= best[1])),
        ("D) 高置信优先", lambda rn, rs, p: (p >= 0.70) or (rn and p >= 0.35)),
    ]:
        ok = miss = fp = 0
        for name, want, rn, rs, p in data:
            pred = fn(rn, rs, p)
            if pred == want:
                ok += 1
            elif want and not pred:
                miss += 1
            else:
                fp += 1
        print("%-28s 准确率 %d/%d=%.0f%%  漏判 %d  误判 %d" % (
            label, ok, n, 100.0 * ok / n, miss, fp))

    print()
    print("=== 4) 融合 C 的分歧样本明细 ===")
    for name, want, rn, rs, p in data:
        pred = rn if abs(rs) >= 2 else (p >= best[1])
        if pred != want:
            print("  %-16s 期望=%s 规则=%s(%d) jev=%.2f → 预测=%s" % (
                name, "思考" if want else "不思考",
                "思考" if rn else "不思考", rs, p, "思考" if pred else "不思考"))


if __name__ == "__main__":
    main()
