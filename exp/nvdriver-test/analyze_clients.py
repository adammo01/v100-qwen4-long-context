#!/usr/bin/env python3
"""按请求参数指纹区分调用方，并统计各自的缓存命中与 full_reset 占比。

数据源: ~/ninfer/logs/requests.jsonl 的 request_done 事件（含 result 明细）。
用法: python3 analyze_clients.py [日志回读 MB, 默认 80]
"""
import json
import sys
import statistics
from collections import Counter, defaultdict

LOG = "/home/ubuntu/ninfer/logs/requests.jsonl"
TAIL_MB = int(sys.argv[1]) if len(sys.argv) > 1 else 80


def load():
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
                mc=r.get("message_count") or 0,
                tc=r.get("tool_count") or 0,
                rot=r.get("requested_output_tokens") or 0,
                et=bool(r.get("enable_thinking")),
                pt=bool(r.get("preserve_thinking")),
                stream=bool(r.get("stream")),
                choice=r.get("tool_choice"),
                media=r.get("media_item_count") or 0,
                temp=round(float(s.get("temperature") or 0), 2),
                topk=s.get("top_k"),
                topp=round(float(s.get("top_p") or 0), 2),
                prompt=res.get("prompt_tokens") or 0,
                comp=res.get("computed_prefill_tokens") or 0,
                hit=res.get("prefix_cache_hit_tokens") or 0,
                path=res.get("prefix_reuse_path"),
                ts=d.get("timestamp_unix_ms") or 0,
                ttft=t.get("ttft"),
            ))
    return recs


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else 0


def agg(rs):
    tp = sum(r["prompt"] for r in rs)
    th = sum(r["hit"] for r in rs)
    tc = sum(r["comp"] for r in rs)
    fr = [r for r in rs if r["path"] == "full_reset"]
    return dict(
        n=len(rs),
        prompt_med=med([r["prompt"] for r in rs]),
        prompt_sum=tp,
        hit_sum=th,
        comp_sum=tc,
        hit_rate=100.0 * th / max(tp, 1),
        fr_n=len(fr),
        fr_share=100.0 * len(fr) / max(len(rs), 1),
        fr_prompt=sum(r["prompt"] for r in fr),
        mc_med=med([r["mc"] for r in rs]),
        mc_max=max((r["mc"] for r in rs), default=0),
        ttft_med=med([r["ttft"] for r in rs]),
    )


def table(title, groups):
    print("=== %s ===" % title)
    hdr = "  %-26s %5s %10s %13s %9s %10s %8s %8s %8s"
    print(hdr % ("key", "n", "prompt_med", "prompt_sum", "hit%", "full_reset", "fr%", "mc_med", "ttft"))
    for k, v in groups:
        a = agg(v)
        print("  %-26s %5d %10s %13s %8.1f%% %6d/%-5.1f%% %6d %8.0fs"
              % (str(k), a["n"], format(int(a["prompt_med"]), ","),
                 format(a["prompt_sum"], ","), a["hit_rate"],
                 a["fr_n"], a["fr_share"], int(a["mc_med"]),
                 (a["ttft_med"] or 0) / 1000.0))
    print()


def main():
    recs = load()
    print("records: %d" % len(recs))
    ts = [r["ts"] for r in recs if r["ts"]]
    if ts:
        import datetime as dt
        lo = dt.datetime.fromtimestamp(min(ts) / 1000)
        hi = dt.datetime.fromtimestamp(max(ts) / 1000)
        print("时间范围: %s -> %s" % (lo.strftime("%Y-%m-%d %H:%M"), hi.strftime("%Y-%m-%d %H:%M")))
    print()

    print("=== prefix_reuse_path 总览 ===")
    for k, v in Counter(r["path"] for r in recs).most_common():
        print("  %-32s %5d  %5.1f%%" % (str(k), v, 100.0 * v / len(recs)))
    print()
    a_all = agg(recs)
    print("总体: prompt_sum=%s hit_sum=%s hit_rate=%.1f%% full_reset=%d(%.1f%%)"
          % (format(a_all["prompt_sum"], ","), format(a_all["hit_sum"], ","),
             a_all["hit_rate"], a_all["fr_n"], a_all["fr_share"]))
    print()

    sig = lambda r: "t%.2f_p%.2f_k%s" % (r["temp"], r["topp"], r["topk"])
    g = defaultdict(list)
    for r in recs:
        g[sig(r)].append(r)
    table("采样指纹分组", sorted(g.items(), key=lambda kv: -len(kv[1])))

    g2 = defaultdict(list)
    for r in recs:
        g2[r["tc"]].append(r)
    table("tool_count 分组", sorted(g2.items(), key=lambda kv: -len(kv[1]))[:12])

    g3 = defaultdict(list)
    for r in recs:
        g3[(sig(r), r["tc"])].append(r)
    table("采样指纹 x tool_count (前 16)", sorted(g3.items(), key=lambda kv: -len(kv[1]))[:16])

    print("=== full_reset 的 prompt 分布（浪费的 prefill 量） ===")
    fr = [r for r in recs if r["path"] == "full_reset"]
    if fr:
        ps = sorted(r["prompt"] for r in fr)
        print("  n=%d  sum=%s" % (len(fr), format(sum(ps), ",")))
        for q in (0.5, 0.9, 0.99):
            print("  p%d = %s" % (int(q * 100), format(ps[min(len(ps) - 1, int(len(ps) * q))], ",")))
        print("  max = %s" % format(ps[-1], ","))
        big = [p for p in ps if p > 50000]
        print("  >50K: %d 条, 占 full_reset 输入量 %.1f%%"
              % (len(big), 100.0 * sum(big) / max(sum(ps), 1)))
    print()

    print("=== full_reset 按采样指纹拆开 ===")
    g4 = defaultdict(list)
    for r in fr:
        g4[sig(r)].append(r)
    for k, v in sorted(g4.items(), key=lambda kv: -sum(x["prompt"] for x in kv[1])):
        print("  %-20s n=%-5d prompt_sum=%-13s prompt_med=%s"
              % (k, len(v), format(sum(x["prompt"] for x in v), ","),
                 format(int(med([x["prompt"] for x in v])), ",")))


if __name__ == "__main__":
    main()
