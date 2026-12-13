#!/usr/bin/env python3
"""验证 gray 模式的整体链路：规则层 →（灰区）语义层 → 最终判定"""
import sys

sys.path.insert(0, "/home/ubuntu/bin")
from think_router import decide
from test_jev import CASES as BASE, summarize
from test_jev_hard import CASES as HARD

TH = 0.30


def main():
    from jev_style import JevStyle, choice
    from test_jev_hard import OPTIONS

    rows = []
    with JevStyle(base_url="http://127.0.0.1:8765", timeout=60.0) as m:
        for name, body, want in BASE + HARD:
            need, reasons, score, _ = decide(body, None)
            gate_called = False
            p = None
            # gray 档：只在 0 <= score < 2 时问语义模型
            if 0 <= score < 2:
                gate_called = True
                try:
                    res = m.decide(summarize(body), {"route": choice(
                        "这个请求需要开启深度推理（多花时间思考）吗？", OPTIONS)})
                    p = float(res["answers"]["route"]["probabilities"].get("deep", 0))
                except Exception:
                    p = None
                if p is not None and p >= TH:
                    need = True
            rows.append((name, want, need, score, gate_called, p))

    n = len(rows)
    ok = sum(1 for r in rows if r[2] == r[1])
    called = sum(1 for r in rows if r[4])
    print("%-18s %-6s %-6s %-5s %-6s %s" % ("用例", "期望", "判定", "分数", "问模型", "语义分"))
    print("-" * 76)
    for name, want, need, score, gc, p in rows:
        mark = "" if need == want else "  ← 错"
        print("%-18s %-6s %-6s %-5d %-6s %s%s" % (
            name, "思考" if want else "不思考",
            "思考" if need else "不思考", score,
            "是" if gc else "-", ("%.2f" % p) if p is not None else "-", mark))
    print("-" * 76)
    print("gray 整体准确率: %d/%d = %.0f%%" % (ok, n, 100.0 * ok / n))
    print("语义模型调用率: %d/%d = %.0f%%（其余由规则层直接判定，零延迟）"
          % (called, n, 100.0 * called / n))


if __name__ == "__main__":
    main()
