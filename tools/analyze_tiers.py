#!/usr/bin/env python3
"""分析 loopguard 日志：档位时间分布 + 客户端是否硬编码 thinking 参数。"""
import collections
import json
import os

PATH = os.path.expanduser("~/logs/loopguard.jsonl")
if not os.path.exists(PATH):
    print("日志不存在:", PATH)
    raise SystemExit(1)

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

print("日志总行数:", len(rows))
ev = collections.Counter(r.get("event") for r in rows)
print("事件分布:", dict(ev))

pre = [r for r in rows if r.get("event") == "pre_think"]
print("pre_think 总数:", len(pre))

# 客户端表态
client = [r for r in pre if r.get("think_level") == "client"]
print("客户端硬编码(level=client):", len(client), "条")

# 按小时分布
buckets = collections.Counter()
for r in pre:
    ts = (r.get("ts") or "")[:13]
    buckets[(ts, r.get("think_level"))] += 1
print("\n时间 × 档位:")
for k in sorted(buckets):
    print("  ", k[0], "→", k[1], buckets[k])

# 部署后（12:13 之后）
DEPLOY = "2026-11-28T12:13"
after = [r for r in pre if (r.get("ts") or "") >= DEPLOY]
print("\n部署后 pre_think:", len(after), "条")
if after:
    c = collections.Counter(r.get("think_level") for r in after)
    print("  档位:", dict(c))
    why = collections.Counter(str(r.get("think_why"))[:26] for r in after)
    print("  原因:")
    for k, v in why.most_common(6):
        print("   ", v, "次", k)

# low 的触发原因（全量）
low = [r for r in pre if r.get("think_level") == "low"]
if low:
    print("\nlow 触发原因（全量 %d 条）:" % len(low))
    for k, v in collections.Counter(
            str(r.get("think_why"))[:26] for r in low).most_common(8):
        print("   ", v, "次", k)

# 最近 5 条
print("\n最近 5 条 pre_think:")
for r in pre[-5:]:
    print("  ", r.get("ts"), r.get("think_level"),
          "| tools=%s" % r.get("has_tools"), "| first=%s" % r.get("first"),
          "| ulen=%s" % r.get("user_len"), "| ptok=%s" % r.get("prompt_tok"),
          "|", str(r.get("think_why"))[:34])
