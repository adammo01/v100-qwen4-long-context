#!/usr/bin/env python3
"""分析 high 档是否有效：升档之后问题解决了吗？

判据：high 之后的下一次决策如果回落到 micro/low ⇒ 问题解决（升档有效）；
      如果连续 high 或又触发 inject ⇒ 升档没救回来（纯浪费 60-90s）。
"""
import collections
import json
import os

PATH = os.path.expanduser("~/logs/loopguard.jsonl")
rows = []
with open(PATH, encoding="utf-8", errors="replace") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue

# 只看今天 13:29 之后（override 部署后）
DEPLOY = "2026-11-28T13:29"
seq = [r for r in rows
       if (r.get("ts") or "") >= DEPLOY
       and r.get("event") in ("pre_think", "inject", "inject_family")]

print("13:29 之后决策序列（共 %d 条）:" % len(seq))
print("-" * 78)
prev = None
high_streak = 0
stats = collections.Counter()

for r in seq:
    ev = r.get("event")
    lv = r.get("think_level") or ("inject" if ev == "inject" else "family")
    ts = (r.get("ts") or "")[11:]
    why = str(r.get("think_why") or "")[:38]
    ptok = r.get("prompt_tok")
    mark = ""
    if lv == "high":
        high_streak += 1
        if high_streak >= 2:
            mark = "  ← 连续 high（升档没救回来）"
            stats["high_failed"] += 1
        else:
            stats["high_first"] += 1
    else:
        if high_streak >= 1:
            stats["recovered"] += 1
        high_streak = 0
    print("%s %-7s ptok=%-7s %s%s" % (ts, lv, ptok, why, mark))

print("-" * 78)
print("high 首次触发: %d 次 | 之后回落(有效): %d 次 | 连续 high(未救回): %d 次"
      % (stats["high_first"], stats["recovered"], stats["high_failed"]))

# inject 的时间分布：是否集中在某段时间
inj = [r for r in rows if r.get("event") in ("inject", "inject_family")]
if inj:
    print("\ninject/inject_family 共 %d 次，时间分布:" % len(inj))
    for k, v in sorted(collections.Counter(
            (r.get("ts") or "")[:13] for r in inj).items()):
        print("  ", k, v, "次")
