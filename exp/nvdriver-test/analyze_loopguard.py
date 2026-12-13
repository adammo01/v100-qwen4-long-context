#!/usr/bin/env python3
"""读 loopguard.jsonl，量化它对请求体的改写强度，并归因 ledger_replay_error。"""
import json
import statistics
from collections import Counter

P = "/home/ubuntu/logs/loopguard.jsonl"

err = Counter()
comp = []
sess = Counter()
prethink = Counter()

for ln in open(P, encoding="utf-8", errors="replace"):
    try:
        d = json.loads(ln)
    except Exception:
        continue
    e = d.get("event")
    if e == "ledger_replay_error":
        err[d.get("err")] += 1
    elif e == "ctx_compress":
        comp.append(d)
        sess[str(d.get("session"))[:48]] += 1
    elif e == "pre_think":
        prethink[d.get("level") or d.get("lv") or "?"] += 1

print("=== ledger_replay_error 归因 (总 %d) ===" % sum(err.values()))
for k, v in err.most_common(8):
    print("  %-6d | %s" % (v, str(k)[:150]))
print()

print("=== ctx_compress 统计 ===")
print("  次数: %d" % len(comp))
if comp:
    pb = sorted(int(c.get("prompt_before") or 0) for c in comp)
    sv = sorted(int(c.get("chars_saved") or 0) for c in comp)
    pa = sorted(int(c.get("prompt_after") or 0) for c in comp)
    print("  prompt_before  p50=%s p90=%s max=%s" % (
        format(pb[len(pb) // 2], ","), format(pb[int(len(pb) * 0.9)], ","), format(pb[-1], ",")))
    print("  prompt_after   p50=%s p90=%s max=%s" % (
        format(pa[len(pa) // 2], ","), format(pa[int(len(pa) * 0.9)], ","), format(pa[-1], ",")))
    print("  chars_saved    p50=%s max=%s 合计=%s" % (
        format(sv[len(sv) // 2], ","), format(sv[-1], ","), format(sum(sv), ",")))
    print("  tool_msgs>0 占比: %.1f%%" % (100.0 * sum(1 for c in comp if (c.get("tool_msgs") or 0) > 0) / len(comp)))
    print("  pinned=True 占比: %.1f%%" % (100.0 * sum(1 for c in comp if c.get("pinned")) / len(comp)))
    print()
    print("  最近 8 条:")
    for c in comp[-8:]:
        print("    %s pb=%-7s pa=%-7s tool_msgs=%-3s saved=%-7s n_msgs=%-4s" % (
            c.get("ts"), c.get("prompt_before"), c.get("prompt_after"),
            c.get("tool_msgs"), c.get("chars_saved"), c.get("n_msgs")))
print()

print("=== ctx_compress 会话 TOP 8 ===")
for k, v in sess.most_common(8):
    print("  %-5d | %s" % (v, k))
print()

print("=== pre_think 档位分布 ===")
for k, v in prethink.most_common(8):
    print("  %-12s %d" % (k, v))
