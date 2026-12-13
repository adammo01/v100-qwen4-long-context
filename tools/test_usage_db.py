# -*- coding: utf-8 -*-
"""usage_db 离线回归：解析 / 幂等 / 分桶 / 折算。"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "monitor"))
import usage_db as U

LINES = [
    "[2026-11-26 17:29:54.574] [info] ninfer-serve: loading model...",
    "[2026-11-26 17:37:35.799] [info] ninfer-serve: [req 1] done finish=output_limit prompt=13 gen=4 cache=13 reuse=restore_prefix_checkpoint ttft=133ms prefill=n/a decode=48.2tok/s wall=0.20s speculative=mtp 3.00tok/round (100.0%)",
    "[2026-11-26 17:38:49.043] [info] ninfer-serve: [req 2] done finish=output_limit prompt=32 gen=512 cache=0 reuse=full_reset ttft=492ms prefill=65.2tok/s decode=162.9tok/s wall=3.64s speculative=mtp 4.87tok/round (77.5%)",
    "[2026-11-27 19:10:02.106] [info] ninfer-serve: [req 25] done finish=tool_calls tool_calls=1 prompt=100512 gen=17 cache=98596 reuse=append_frontier ttft=6380ms prefill=934.2tok/s decode=85.4tok/s wall=6.57s speculative=mtp 5.25tok/round (85.0%)",
    "[2026-11-27 19:10:08.222] [info] ninfer-serve: [req 26] done finish=tool_calls tool_calls=1 prompt=100639 gen=77 cache=100528 reuse=append_frontier ttft=4794ms prefill=255.4tok/s decode=120.6tok/s wall=5.43s speculative=mtp 5.79tok/round (95.7%)",
    "[2026-11-29 01:54:36.957] [info] ninfer-serve: [req 12] done finish=cancelled prompt=5000 gen=0 cache=1000 reuse=full_reset ttft=800ms prefill=500.0tok/s decode=0.0tok/s wall=9.00s speculative=mtp 0.00tok/round (0.0%)",
    # 半截行（并发写导致），必须忽略
    "[2026-11-29 01:54:37.001] [info] ninfer-serve: [req 13] done finish=outp",
]


def main():
    tmp = tempfile.mkdtemp(prefix="usagedb-")
    log = os.path.join(tmp, "t.log")
    db = os.path.join(tmp, "t.db")
    body = "\n".join(LINES) + "\n"
    # 中间塞一个 NUL，模拟硬断电残留
    body = body.replace("[2026-11-27 19:10:08", "\x00[2026-11-27 19:10:08")
    with open(log, "wb") as f:
        f.write(body.encode("utf-8"))

    U.init_db(db)
    st = U.backfill(db, log)
    print("首次导入:", json.dumps(st, ensure_ascii=False))
    assert st["inserted"] == 5, st

    # 幂等：再跑一次不应重复
    st2 = U.backfill(db, log)
    print("二次导入:", json.dumps(st2, ensure_ascii=False))
    assert st2["inserted"] == 0, st2

    # 追加半行 + 新增完整行，看看增量是否只吃新行
    with open(log, "wb") as f:
        f.write(body.encode("utf-8"))
    with open(log, "ab") as f:
        f.write(b"[2026-11-29 02:00:00.000] [info] ninfer-serve: [req 14] do")   # 半行
    st3 = U.backfill(db, log)
    print("追加半行:", json.dumps(st3, ensure_ascii=False))
    assert st3["inserted"] == 0, st3

    with open(log, "ab") as f:
        f.write(b"ne finish=stop_token prompt=20000 gen=300 cache=19000 reuse=append_frontier "
                b"ttft=1200ms prefill=800.0tok/s decode=110.0tok/s wall=4.00s "
                b"speculative=mtp 5.00tok/round (90.0%)\n")
    st4 = U.backfill(db, log)
    print("补完半行:", json.dumps(st4, ensure_ascii=False))
    assert st4["inserted"] == 1, st4

    # 汇总
    r = U.query(db, None, None, "day")
    d = r["derived"]
    print("\n总量:", json.dumps({k: d[k] for k in (
        "req", "prompt_tok", "cached_tok", "uncached_tok", "gen_tok",
        "total_tok", "cache_hit_pct", "ds_yuan", "wb_credits")}, ensure_ascii=False))
    assert d["req"] == 6, d
    assert d["prompt_tok"] == 13 + 32 + 100512 + 100639 + 5000 + 20000, d["prompt_tok"]
    assert d["cached_tok"] == 13 + 0 + 98596 + 100528 + 1000 + 19000
    assert d["gen_tok"] == 4 + 512 + 17 + 77 + 0 + 300

    for unit in ("hour", "day", "week", "month", "minute"):
        q = U.query(db, None, None, unit)
        print("unit=%-6s 桶数=%d 首个=%s 末个=%s" % (
            unit, len(q["buckets"]),
            q["buckets"][0]["k"] if q["buckets"] else None,
            q["buckets"][-1]["k"] if q["buckets"] else None))
        assert q["buckets"], unit

    # week 桶必须是周一日期
    wk = [b["k"] for b in U.query(db, None, None, "week")["buckets"]]
    print("周桶:", wk)
    import time as _t
    for k in wk:
        wd = _t.strptime(k, "%Y-%m-%d")
        assert wd.tm_wday == 0, ("非周一", k)

    # 时间范围过滤
    lo = _t.mktime(_t.strptime("2026-11-27 00:00:00", "%Y-%m-%d %H:%M:%S"))
    hi = _t.mktime(_t.strptime("2026-11-28 00:00:00", "%Y-%m-%d %H:%M:%S"))
    q = U.query(db, lo, hi, "hour")
    print("11-27 当日:", q["derived"]["req"], "次", q["derived"]["total_tok"], "tok")
    assert q["derived"]["req"] == 2, q["derived"]["req"]

    # 快照
    snap = U.snapshot(db)
    print("快照 keys:", sorted(snap.keys()))
    print("all.req=%s month.req=%s" % (snap["all"]["req"], snap["month"]["req"]))

    # 单价写入
    p = U.set_pricing(db, {"ds_out": 16.0})
    assert p["ds_out"] == 16.0, p
    p2 = U.get_pricing(db)
    assert p2["ds_out"] == 16.0, p2
    print("单价持久化 OK:", p2["ds_out"])

    ev = U.query_events(db, None, None, 3)
    print("明细 3 条:", [e["ts_text"] for e in ev])

    print("\n全部通过 ✅")
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
