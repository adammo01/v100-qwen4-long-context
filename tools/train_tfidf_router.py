#!/usr/bin/env python3
"""用现有标注样本训练 TF-IDF + 逻辑回归，看能否用毫秒级延迟逼近 JevStyle 的准确率

⚠️ 样本量很小（28 条），结果只能看趋势，不能当生产准确率。
   用 leave-one-out 交叉验证，不要用训练集自评。
"""
import sys

sys.path.insert(0, "/home/ubuntu/bin")
from think_router import decide as rule_decide
from test_jev_hard import CASES as HARD, summarize as hard_summary
from test_jev import CASES as BASE

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import LeaveOneOut
from sklearn.pipeline import make_pipeline


def build_dataset():
    rows = []
    for name, body, want in BASE + HARD:
        desc = hard_summary(body)          # 用同一套摘要
        rows.append((name, desc, 1 if want else 0))
    return rows


def main():
    rows = build_dataset()
    texts = [r[1] for r in rows]
    ys = [r[2] for r in rows]
    print("样本数: %d（正例 %d / 负例 %d）" % (len(rows), sum(ys), len(ys) - sum(ys)))

    # leave-one-out：每次留一个样本当测试，最能暴露过拟合
    loo = LeaveOneOut()
    correct = 0
    wrong = []
    for tr, te in loo.split(texts):
        Xtr = [texts[i] for i in tr]
        ytr = [ys[i] for i in tr]
        Xte = [texts[i] for i in te]
        clf = make_pipeline(
            TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True),
            LogisticRegression(max_iter=2000, C=1.0, random_state=0),
        )
        clf.fit(Xtr, ytr)
        pred = int(clf.predict(Xte)[0])
        if pred == ys[te[0]]:
            correct += 1
        else:
            wrong.append((rows[te[0]][0], ys[te[0]], pred))

    n = len(rows)
    print("TF-IDF+LR 留一交叉验证: %d/%d = %.0f%%" % (correct, n, 100.0 * correct / n))
    if wrong:
        print("错判样本：")
        for name, want, pred in wrong:
            print("  %-16s 期望=%s 预测=%s" % (
                name, "思考" if want else "不思考", "思考" if pred else "不思考"))

    # 全量训练后的模型大小与延迟
    clf = make_pipeline(
        TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True),
        LogisticRegression(max_iter=2000, C=1.0, random_state=0),
    )
    clf.fit(texts, ys)
    import pickle
    blob = pickle.dumps(clf)
    print("模型大小: %.1f KB（JevStyle 权重 1.42 GB）" % (len(blob) / 1024))

    import time
    t = time.time()
    for _ in range(200):
        clf.predict([texts[0]])
    print("单次预测延迟: %.2f ms" % ((time.time() - t) / 200 * 1000))

    print()
    print("=== 对比总结 ===")
    print("%-28s %-12s %-12s" % ("方案", "留一准确率", "单次延迟"))
    print("-" * 56)
    ok = 0
    for name, body, want in BASE + HARD:
        rn, _, _ = rule_decide(body)[:3]
        ok += (rn == want)
    print("%-28s %-12s %-12s" % ("规则层", "%d/%d=%.0f%%" % (ok, n, 100.0 * ok / n), "微秒"))
    print("%-28s %-12s %-12s" % ("JevStyle@0.30", "15/16(困难集)", "~1000 ms"))
    print("%-28s %-12s %-12s" % ("TF-IDF+LR (留一)", "%d/%d=%.0f%%" % (correct, n, 100.0 * correct / n),
                                 "%.1f ms" % ((time.time() - t) / 200 * 1000)))


if __name__ == "__main__":
    main()
