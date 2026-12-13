#!/usr/bin/env python3
"""按采样指纹交叉 prefix_reuse_path，判断哪个客户端的历史是纯追加、哪个一直在改历史。"""
import json
import statistics
from collections import Counter, defaultdict

LOG = "/home/ubuntu/ninfer/logs/requests.jsonl"
TAIL_MB = 100

recs = []
with open(LOG, "rb") as f:
    f.seek(max(0, f.seek(0, 2) - TAIL_MB * 1024 * 1024))
    f.readline()
    for ln in f:
        try:
            d = json.loads(ln)
        except Exception:
            continue
        if d.get("event") != "request_done":
            continue
        r = d.get("request") or {}
        res = d.get("result") or {}
        s = r.get("sampling") or {}
        recs.append(dict(
            mc=r.get("message_count") or 0,
            tc=r.get("tool_count") or 0,
            rot=r.get("requested_output_tokens") or 0,
            sig="t%.2f_p%.2f" % (round(float(s.get("temperature") or 0), 2),
                                 round(float(s.get("top_p") or 0), 2)),
            seed=(s.get("seed") is not None),
            prompt=res.get("prompt_tokens") or 0,
            comp=res.get("computed_prefill_tokens") or 0,
            hit=res.get("prefix_cache_hit_tokens") or 0,
            path=res.get("prefix_reuse_path"),
            ts=d.get("timestamp_unix_ms") or 0,
        ))

print("records: %d" % len(recs))
print()

main = [r for r in recs if r["sig"] in ("t1.00_p0.95", "t0.70_p0.80")]
print("=== 两个主客户端的复用路径分布 ===")
for sig in ("t1.00_p0.95", "t0.70_p0.80"):
    rs = [r for r in main if r["sig"] == sig]
    tot = len(rs)
    print("\n  【%s】 n=%d" % (sig, tot))
    for k, v in Counter(r["path"] for r in rs).most_common():
        print("     %-30s %5d  %5.1f%%" % (str(k), v, 100.0 * v / tot))
    pr = sum(r["prompt"] for r in rs)
    ht = sum(r["hit"] for r in rs)
    cp = sum(r["comp"] for r in rs)
    print("     输入合计=%s  命中=%s (%.1f%%)  实际重算=%s"
          % (format(pr, ","), format(ht, ","), 100.0 * ht / max(pr, 1), format(cp, ",")))
    print("     seed 下发率: %.1f%%" % (100.0 * sum(1 for r in rs if r["seed"]) / tot))
    print("     message_count p50=%d max=%d" % (
        statistics.median([r["mc"] for r in rs]), max(r["mc"] for r in rs)))
    print("     tool_count 分布: %s" % Counter(r["tc"] for r in rs).most_common(5))

print()
print("=== 只看长会话 (mc>=40) 的对比：谁的历史在变 ===")
for sig in ("t1.00_p0.95", "t0.70_p0.80"):
    rs = [r for r in main if r["sig"] == sig and r["mc"] >= 40]
    if not rs:
        continue
    pr = sum(r["prompt"] for r in rs)
    ht = sum(r["hit"] for r in rs)
    print("  %-14s n=%-5d 输入=%-12s 命中=%5.1f%%  full_reset=%d  平均命中=%s  token/请求"
          % (sig, len(rs), format(pr, ","), 100.0 * ht / max(pr, 1),
             sum(1 for r in rs if r["path"] == "full_reset"),
             format(int(ht / len(rs)), ",")))
    for k, v in Counter(r["path"] for r in rs).most_common():
        print("        %-30s %5d  %5.1f%%" % (str(k), v, 100.0 * v / len(rs)))

print()
print("=== 同一 message_count 区间内的命中率（排除长度差异） ===")
buckets = [(40, 60), (60, 80), (80, 110), (110, 9999)]
for lo, hi in buckets:
    print("  mc %d-%d:" % (lo, hi))
    for sig in ("t1.00_p0.95", "t0.70_p0.80"):
        rs = [r for r in main if r["sig"] == sig and lo <= r["mc"] < hi]
        if not rs:
            print("     %-14s (无样本)" % sig)
            continue
        pr = sum(r["prompt"] for r in rs)
        ht = sum(r["hit"] for r in rs)
        print("     %-14s n=%-4d 输入=%-11s 命中=%5.1f%%  prompt_p50=%s"
              % (sig, len(rs), format(pr, ","), 100.0 * ht / max(pr, 1),
                 format(int(statistics.median([r["prompt"] for r in rs])), ",")))
