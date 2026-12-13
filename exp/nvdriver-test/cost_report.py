#!/usr/bin/env python3
"""按客户端指纹统计 TTFT 与实际重算 prefill 量，折成 GPU 小时。"""
import json
import statistics
from collections import defaultdict

LOG = "/home/ubuntu/ninfer/logs/requests.jsonl"
TAIL_MB = 100
PREFILL_TPS = 1750.0   # 实测：stock 1810 / boost 1851，取保守值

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
        t = d.get("timings_seconds") or {}
        s = r.get("sampling") or {}
        recs.append(dict(
            sig="t%.2f_p%.2f" % (round(float(s.get("temperature") or 0), 2),
                                 round(float(s.get("top_p") or 0), 2)),
            mc=r.get("message_count") or 0,
            prompt=res.get("prompt_tokens") or 0,
            comp=res.get("computed_prefill_tokens") or 0,
            hit=res.get("prefix_cache_hit_tokens") or 0,
            path=res.get("prefix_reuse_path"),
            ttft=t.get("ttft"),
            prefill=t.get("prefill"),
        ))

def med(xs):
    xs = [x for x in xs if x]
    return statistics.median(xs) if xs else 0

print("PREFILL_TPS = %.0f tok/s（实测基线）\n" % PREFILL_TPS)
print("=== 实际重算 prefill 的总量（这才是真花掉的算力） ===")
print("  %-14s %6s %14s %14s %10s %12s" % ("client", "n", "输入tok", "重算tok", "命中%", "重算GPU时"))
tot = {}
for sig, label in (("t1.00_p0.95", "WorkBuddy"), ("t0.70_p0.80", "DSH")):
    rs = [r for r in recs if r["sig"] == sig]
    pr = sum(r["prompt"] for r in rs)
    cp = sum(r["comp"] for r in rs)
    ht = sum(r["hit"] for r in rs)
    gh = cp / PREFILL_TPS / 3600.0
    tot[label] = (pr, cp, ht, gh)
    print("  %-14s %6d %14s %14s %9.1f%% %11.2f h"
          % (label, len(rs), format(pr, ","), format(cp, ","),
             100.0 * ht / max(pr, 1), gh))

if "WorkBuddy" in tot and "DSH" in tot:
    pr_w, cp_w, ht_w, gh_w = tot["WorkBuddy"]
    pr_d, cp_d, ht_d, gh_d = tot["DSH"]
    rate_d = ht_d / max(pr_d, 1)
    ideal = pr_w * (1 - rate_d)
    save = cp_w - ideal
    print()
    print("  若 WorkBuddy 达到 DSH 的命中率 %.1f%%：" % (100 * rate_d))
    print("    重算量 %s -> %s，省 %s tok = %.2f GPU 小时(%.0f%%)"
          % (format(int(cp_w), ","), format(int(ideal), ","), format(int(save), ","),
             save / PREFILL_TPS / 3600.0, 100.0 * save / max(cp_w, 1)))

print()
print("=== TTFT 对比（长会话 mc>=40，用户感知的「第一字延迟」） ===")
print("  %-14s %6s %12s %12s %12s" % ("client", "n", "ttft_p50", "ttft_p90", "prefill_p50"))
for sig, label in (("t1.00_p0.95", "WorkBuddy"), ("t0.70_p0.80", "DSH")):
    rs = [r for r in recs if r["sig"] == sig and r["mc"] >= 40 and r["ttft"]]
    ts = sorted(r["ttft"] for r in rs)
    ps = sorted(r["prefill"] for r in rs if r["prefill"])
    if not ts:
        continue
    print("  %-14s %6d %11.1fs %11.1fs %11.1fs"
          % (label, len(rs), ts[len(ts) // 2], ts[int(len(ts) * 0.9)],
             ps[len(ps) // 2] if ps else 0))
