#!/usr/bin/env python3
"""用两条硬判据反查「哪个采样指纹是 WorkBuddy」：
   1) media_item_count>0 —— WorkBuddy 侧贴过剪贴板截图
   2) 最近 N 分钟的 message_count 峰值 —— 当前 WorkBuddy 会话已达 560+ 条

用法: python3 identify_client.py [最近分钟数, 默认 60]
"""
import json
import sys
import datetime as dt
from collections import Counter, defaultdict

LOG = "/home/ubuntu/ninfer/logs/requests.jsonl"
RECENT_MIN = int(sys.argv[1]) if len(sys.argv) > 1 else 60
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
            ts=d.get("timestamp_unix_ms") or 0,
            mc=r.get("message_count") or 0,
            tc=r.get("tool_count") or 0,
            rot=r.get("requested_output_tokens") or 0,
            media=r.get("media_item_count") or 0,
            choice=r.get("tool_choice"),
            et=bool(r.get("enable_thinking")),
            pt=bool(r.get("preserve_thinking")),
            sig="t%.2f_p%.2f_k%s" % (round(float(s.get("temperature") or 0), 2),
                                     round(float(s.get("top_p") or 0), 2),
                                     s.get("top_k")),
            prompt=res.get("prompt_tokens") or 0,
            hit=res.get("prefix_cache_hit_tokens") or 0,
            path=res.get("prefix_reuse_path"),
        ))

print("records: %d" % len(recs))
fmt = lambda t: dt.datetime.fromtimestamp(t / 1000).strftime("%m-%d %H:%M:%S")

print("\n=== 判据 1: media_item_count>0 的指纹归属 ===")
by = defaultdict(int)
for r in recs:
    if r["media"] > 0:
        by[r["sig"]] += 1
tot = sum(by.values())
print("  带图请求总数: %d" % tot)
for k, v in sorted(by.items(), key=lambda kv: -kv[1]):
    print("  %-22s %5d  (%.1f%%)" % (k, v, 100.0 * v / max(tot, 1)))

print("\n=== 判据 2: 各指纹的 message_count 峰值 / 时间范围 ===")
g = defaultdict(list)
for r in recs:
    g[r["sig"]].append(r)
for k, v in sorted(g.items(), key=lambda kv: -len(kv[1])):
    mcs = [x["mc"] for x in v]
    ts = [x["ts"] for x in v if x["ts"]]
    print("  %-22s n=%-5d mc_max=%-4d mc_p95=%-4d 首次=%s 末次=%s"
          % (k, len(v), max(mcs), sorted(mcs)[int(len(mcs) * 0.95)],
             fmt(min(ts)) if ts else "-", fmt(max(ts)) if ts else "-"))

print("\n=== 判据 3: 最近 %d 分钟的请求（逐条） ===" % RECENT_MIN)
now = max(r["ts"] for r in recs if r["ts"])
cut = now - RECENT_MIN * 60 * 1000
recent = [r for r in recs if r["ts"] >= cut]
print("  最近窗口内 %d 条，按时间倒序前 25 条:" % len(recent))
for r in sorted(recent, key=lambda x: -x["ts"])[:25]:
    print("  %s  sig=%-20s mc=%-4d tc=%-3d rot=%-6d media=%-2d prompt=%-7s hit=%-7s %s"
          % (fmt(r["ts"]), r["sig"], r["mc"], r["tc"], r["rot"], r["media"],
             format(r["prompt"], ","), format(r["hit"], ","), r["path"]))

print("\n=== 判据 4: tc=25 大请求族的指纹对照（关键对照组） ===")
big = [r for r in recs if r["tc"] in (25, 26, 36) and r["prompt"] > 30000]
g2 = defaultdict(list)
for r in big:
    g2[(r["sig"], r["tc"])].append(r)
for k, v in sorted(g2.items(), key=lambda kv: -len(kv[1])):
    hit = sum(x["hit"] for x in v)
    pr = sum(x["prompt"] for x in v)
    fr = sum(1 for x in v if x["path"] == "full_reset")
    print("  %-24s n=%-4d prompt_sum=%-13s hit%%=%5.1f full_reset=%d(%.1f%%) mc_max=%d"
          % (str(k), len(v), format(pr, ","), 100.0 * hit / max(pr, 1),
             fr, 100.0 * fr / len(v), max(x["mc"] for x in v)))
