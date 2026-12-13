#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上下文用量账本 —— SQLite 存储 + ninfer 日志增量采集 + 分桶聚合。

数据来源：ninfer 的 systemd 日志。每个请求结束都会打一行：

    [2026-11-29 01:54:36.957] [info] ninfer-serve: [req 12] done finish=tool_calls
      tool_calls=1 prompt=100512 gen=17 cache=98596 reuse=append_frontier
      ttft=6380ms prefill=934.2tok/s decode=85.4tok/s wall=6.57s
      speculative=mtp 5.25tok/round (85.0%)

口径（三个原始事实，不做任何加权）：
    prompt  本轮实际送进模型的上下文长度，**含**缓存命中部分
    cache   其中命中前缀缓存、不需要重算 prefill 的 token 数
    gen     本轮生成的 token 数

派生：
    上下文处理量 = prompt + gen          ← "每小时处理多少上下文"就指这个
    真正计算量   = (prompt - cache) + gen ← 缓存命中部分不重算 prefill
    缓存命中率   = cache / prompt

只用 Python 标准库（sqlite3 在标准库内）。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time

# ---------------------------------------------------------------- 日志解析

# 行首时间戳是可选的：日志若被 systemd 加过前缀也能吃下
RE_LINE = re.compile(
    r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:\.(\d{1,6}))?\]\s+\[info\]\s+ninfer-serve:\s+"
    r"\[req\s+(\d+)\]\s+done\s+(.*)$"
)
RE_FINISH = re.compile(r"finish=(\S+)")
RE_PROMPT = re.compile(r"\bprompt=(\d+)")
RE_GEN = re.compile(r"\bgen=(\d+)")
RE_CACHE = re.compile(r"\bcache=(\d+)")
RE_REUSE = re.compile(r"reuse=(\S+)")
RE_TTFT = re.compile(r"ttft=(\d+)ms")
RE_DECODE = re.compile(r"decode=([\d.]+)tok/s")
RE_WALL = re.compile(r"wall=([\d.]+)s")
RE_SPEC = re.compile(r"speculative=mtp\s+([\d.]+)tok/round\s+\(([\d.]+)%\)")

DEFAULT_LOG = "/home/ubuntu/ninfer/logs/systemd-ninfer.log"


def parse_line(line):
    """解析一行 done 日志；不是 done 行或字段残缺返回 None。

    硬断电会在日志里留下 NUL 字节（文件系统块未刷），常挂在下一行行首，
    表现为 `^\\x00[2026-...]`。只剥行首的坏字节，不动机身内容：
    行中间的 NUL 意味着这行本身已被写坏，宁可丢这一条也不猜数字。
    """
    line = line.rstrip("\r\n").lstrip("\x00\ufffd \t")
    m = RE_LINE.match(line)
    if not m:
        return None
    ts_text, frac, req_no, rest = m.group(1), m.group(2) or "0", m.group(3), m.group(4)
    mp, mg = RE_PROMPT.search(rest), RE_GEN.search(rest)
    if not mp or not mg:
        return None
    try:
        ts = int(time.mktime(time.strptime(ts_text, "%Y-%m-%d %H:%M:%S")))
    except Exception:
        return None
    ts = ts + (int(frac.ljust(3, "0")[:3]) / 1000.0 if frac else 0.0)

    def num(rx, cast=float, default=None):
        mm = rx.search(rest)
        if not mm:
            return default
        try:
            return cast(mm.group(1))
        except Exception:
            return default

    spec = RE_SPEC.search(rest)
    return {
        "ts": ts,
        "ts_text": ts_text,
        "req_no": int(req_no),
        "finish": (RE_FINISH.search(rest).group(1) if RE_FINISH.search(rest) else "?"),
        "prompt_tok": int(mp.group(1)),
        "gen_tok": int(mg.group(1)),
        "cached_tok": num(RE_CACHE, int, 0) or 0,
        "reuse": num(RE_REUSE, str, "?"),
        "ttft_ms": num(RE_TTFT, int, None),
        "decode_tps": num(RE_DECODE, float, None),
        "wall_s": num(RE_WALL, float, None),
        "spec_round": float(spec.group(1)) if spec else None,
        "spec_pct": float(spec.group(2)) if spec else None,
    }


# ---------------------------------------------------------------- 数据库

SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_event (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         REAL    NOT NULL,
    ts_text    TEXT    NOT NULL,
    req_no     INTEGER NOT NULL,
    finish     TEXT,
    prompt_tok INTEGER NOT NULL,
    gen_tok    INTEGER NOT NULL,
    cached_tok INTEGER NOT NULL DEFAULT 0,
    reuse      TEXT,
    ttft_ms    INTEGER,
    decode_tps REAL,
    wall_s     REAL,
    spec_round REAL,
    spec_pct   REAL,
    src        TEXT,
    dedup      TEXT    NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage_event(ts);
CREATE TABLE IF NOT EXISTS usage_kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
"""

DEFAULT_PRICING = {
    # 外资/云厂商公开价（元 / 百万 token）。价格会变，页面可改，只作等价折算用。
    "ds_in_miss": 2.0,
    "ds_in_hit": 0.5,
    "ds_out": 8.0,
    # 积分单价：140 元 / 9000 积分（WorkBuddy 高级版连续包月）
    "wb_yuan_per_credit": 0.01556,
}


def db_path_default():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "usage.db")


def connect(path, readonly=False):
    if readonly:
        conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
    else:
        conn = sqlite3.connect(path, timeout=15)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
    conn.row_factory = sqlite3.Row
    return conn


def init_db(path):
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def get_pricing(path):
    out = dict(DEFAULT_PRICING)
    try:
        conn = connect(path, readonly=True)
        try:
            for r in conn.execute("SELECT k, v FROM usage_kv WHERE k LIKE 'price:%'"):
                key = r["k"][6:]
                if key not in DEFAULT_PRICING:
                    continue          # 旧版本留下的键，忽略
                try:
                    out[key] = float(r["v"])
                except Exception:
                    pass
        finally:
            conn.close()
    except Exception:
        pass
    return out


def set_pricing(path, updates):
    conn = connect(path)
    try:
        for k, v in updates.items():
            if k not in DEFAULT_PRICING:
                continue
            try:
                fv = float(v)
            except Exception:
                continue
            conn.execute(
                "INSERT INTO usage_kv(k, v) VALUES(?, ?) "
                "ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                ("price:" + k, repr(fv)),
            )
        conn.commit()
    finally:
        conn.close()
    return get_pricing(path)


# ---------------------------------------------------------------- 采集线程

class Collector(threading.Thread):
    """增量 tail ninfer 日志 → 落库。带 inode/offset 状态，重启不重复导入。"""

    daemon = True

    def __init__(self, db, log_path=DEFAULT_LOG, interval=3.0):
        super().__init__(name="usage-collector")
        self.db = db
        self.log_path = log_path
        self.interval = interval
        self.state_path = os.path.join(os.path.dirname(db), "usage_state.json")
        self.state = self._load_state()
        self.lock = threading.Lock()
        self.stat = {
            "lines": 0, "inserted": 0, "last_scan": 0,
            # state 里的 last_ts 只在"这次 tick 读到 done 行"时才写，
            # 空闲期会是 None；兜底查一次库，status 才不会看着像没采集。
            "last_ts": self.state.get("last_ts") or self._db_last_ts(),
            "err": None,
        }

    def _db_last_ts(self):
        try:
            conn = connect(self.db, readonly=True)
            try:
                r = conn.execute("SELECT max(ts_text) AS m FROM usage_event").fetchone()
                return r["m"] if r else None
            finally:
                conn.close()
        except Exception:
            return None

    # -------- 状态
    def _load_state(self):
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                st = json.load(f)
            if isinstance(st, dict):
                return st
        except Exception:
            pass
        return {}

    def _save_state(self):
        tmp = self.state_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f)
            os.replace(tmp, self.state_path)
        except Exception:
            pass

    # -------- 主循环
    def run(self):
        while True:
            try:
                self.tick()
            except Exception as e:      # 采集线程绝不能死
                self.stat["err"] = "%s: %s" % (type(e).__name__, str(e)[:160])
            time.sleep(self.interval)

    def tick(self):
        if not os.path.exists(self.log_path):
            self.stat["err"] = "日志不存在: %s" % self.log_path
            return
        st = self.state.setdefault(self.log_path, {})
        try:
            fst = os.stat(self.log_path)
        except Exception as e:
            self.stat["err"] = "stat 失败: %r" % (e,)
            return

        inode = getattr(fst, "st_ino", 0)
        offset = int(st.get("offset", 0))
        if st.get("inode") != inode or offset > fst.st_size:
            # 首次 / 轮转 / 被截断 → 从头重扫（dedup 唯一索引负责挡住重复）
            offset = 0
            st["inode"] = inode

        if fst.st_size == offset:
            self.stat["err"] = None
            self.stat["last_scan"] = time.time()
            return

        with open(self.log_path, "rb") as f:
            f.seek(offset)
            chunk = f.read(max(0, fst.st_size - offset))

        # offset 必须在**字节**上推进：先解码再编码回去，遇到多字节字符
        # 被块边界切断时长度会变（replace 产生的 U+FFFD 是 3 字节），offset 会漂。
        cut_b = chunk.rfind(b"\n")
        if cut_b < 0:
            return                       # 半行，下次再来
        consumed = cut_b + 1
        # 日志夹过 NUL 字节（硬断电残留），必须先按 utf-8 容错解码
        text = chunk[:consumed].decode("utf-8", "replace")
        lines = text.rstrip("\n").split("\n")

        rows = []
        for ln in lines:
            if "done finish=" not in ln:
                continue
            rec = parse_line(ln)
            if not rec:
                continue
            rec["src"] = os.path.basename(self.log_path)
            rec["dedup"] = "%s|%s|%s|%s" % (
                rec["ts_text"], rec["req_no"], rec["prompt_tok"], rec["gen_tok"])
            rows.append(rec)

        if rows:
            conn = connect(self.db)
            try:
                conn.executemany(
                    "INSERT OR IGNORE INTO usage_event"
                    "(ts, ts_text, req_no, finish, prompt_tok, gen_tok, cached_tok, reuse,"
                    " ttft_ms, decode_tps, wall_s, spec_round, spec_pct, src, dedup)"
                    " VALUES(:ts,:ts_text,:req_no,:finish,:prompt_tok,:gen_tok,:cached_tok,"
                    ":reuse,:ttft_ms,:decode_tps,:wall_s,:spec_round,:spec_pct,:src,:dedup)",
                    rows,
                )
                conn.commit()
            finally:
                conn.close()
            self.stat["inserted"] += len(rows)
            self.stat["last_ts"] = rows[-1]["ts_text"]

        self.stat["lines"] += len(lines)
        self.stat["last_scan"] = time.time()
        self.stat["err"] = None
        st["offset"] = offset + consumed
        st["last_ts"] = self.stat["last_ts"]
        self._save_state()


# ---------------------------------------------------------------- 聚合

BUCKET_EXPR = {
    "minute": "strftime('%Y-%m-%d %H:%M', ts, 'unixepoch', 'localtime')",
    "hour": "strftime('%Y-%m-%d %H:00', ts, 'unixepoch', 'localtime')",
    "day": "strftime('%Y-%m-%d', ts, 'unixepoch', 'localtime')",
    # 周一为一周起点：%w 是 0=周日，转成"距周一几天"再回退
    "week": ("date(ts, 'unixepoch', 'localtime', '-' || "
             "((cast(strftime('%w', ts, 'unixepoch', 'localtime') as integer) + 6) % 7)"
             " || ' days')"),
    "month": "strftime('%Y-%m', ts, 'unixepoch', 'localtime')",
}

AGG_COLS = (
    "count(*) AS req, "
    "coalesce(sum(prompt_tok),0) AS prompt_tok, "
    "coalesce(sum(cached_tok),0) AS cached_tok, "
    "coalesce(sum(gen_tok),0) AS gen_tok, "
    "coalesce(sum(prompt_tok - cached_tok),0) AS uncached_tok, "
    "coalesce(sum(prompt_tok + gen_tok),0) AS total_tok, "
    "coalesce(min(ts),0) AS t_first, coalesce(max(ts),0) AS t_last"
)


def _where(start, end):
    sql, args = "", []
    if start is not None:
        sql += " AND ts >= ?"
        args.append(start)
    if end is not None:
        sql += " AND ts < ?"
        args.append(end)
    return sql, args


def query(db, start=None, end=None, unit="hour", limit=3000):
    """返回 {totals, buckets, unit, start, end, pricing, derived}。"""
    pricing = get_pricing(db)
    conn = connect(db, readonly=True)
    try:
        w, args = _where(start, end)
        tot = conn.execute(
            "SELECT %s FROM usage_event WHERE 1=1%s" % (AGG_COLS, w), args
        ).fetchone()
        totals = dict(tot) if tot else {}

        expr = BUCKET_EXPR.get(unit) or BUCKET_EXPR["hour"]
        rows = conn.execute(
            "SELECT %s AS k, %s FROM usage_event WHERE 1=1%s GROUP BY k ORDER BY k DESC LIMIT ?"
            % (expr, AGG_COLS, w),
            args + [int(limit)],
        ).fetchall()
        buckets = [dict(r) for r in reversed(rows)]

        # 事件明细里的极值，用来解释"峰值小时"
        peak = conn.execute(
            "SELECT ts_text, prompt_tok, gen_tok, cached_tok, reuse FROM usage_event"
            " WHERE 1=1%s ORDER BY prompt_tok DESC LIMIT 1" % w, args
        ).fetchone()
    finally:
        conn.close()

    now = time.time()
    span_end = end if end is not None else now
    span_start = start if start is not None else (totals.get("t_first") or now)
    span_h = max(1e-9, (span_end - span_start) / 3600.0)

    t_first, t_last = totals.get("t_first") or 0, totals.get("t_last") or 0
    active_h = max(1e-9, (t_last - t_first) / 3600.0) if t_last > t_first else 0.0

    d = compute_derived(totals, pricing)
    d["span_hours"] = round(span_h, 3)
    d["active_hours"] = round(active_h, 3)
    d["per_hour_window"] = round(d["total_tok"] / span_h, 1)
    d["per_hour_active"] = round(d["total_tok"] / active_h, 1) if active_h else None
    d["prompt_per_hour"] = round(d["prompt_tok"] / span_h, 1)
    d["gen_per_hour"] = round(d["gen_tok"] / span_h, 1)

    return {
        "unit": unit,
        "start": start,
        "end": end,
        "now": now,
        "totals": totals,
        "derived": d,
        "buckets": buckets,
        "buckets_truncated": len(rows) >= int(limit),
        "peak_req": dict(peak) if peak else None,
        "pricing": pricing,
        "events": totals.get("req", 0),
    }


def query_events(db, start=None, end=None, limit=200):
    """明细：最近 N 次请求。"""
    conn = connect(db, readonly=True)
    try:
        w, args = _where(start, end)
        rows = conn.execute(
            "SELECT ts, ts_text, req_no, finish, prompt_tok, gen_tok, cached_tok, reuse,"
            " ttft_ms, decode_tps, wall_s, spec_round, spec_pct"
            " FROM usage_event WHERE 1=1%s ORDER BY ts DESC LIMIT ?" % w,
            args + [int(limit)],
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def compute_derived(totals, pricing):
    """把所有折算口径集中在一处，前端只负责展示。

    只保留**一个**折算链路：按 token 结构算出等价 API 成本，再除以积分单价得到
    "相当于用掉多少额度"。不再提供"每积分固定 N 个 token"那种口径——
    本机缓存命中率 86%，缓存读取在真实计费里几乎不花钱，用固定 token 当量折算
    会把成本低估一个数量级，比不折算更误导。
    """
    prompt = float(totals.get("prompt_tok") or 0)
    cached = float(totals.get("cached_tok") or 0)
    uncached = float(totals.get("uncached_tok") or 0)
    gen = float(totals.get("gen_tok") or 0)
    total = float(totals.get("total_tok") or 0)
    req = int(totals.get("req") or 0)

    hit = (cached / prompt) if prompt > 0 else 0.0

    ds = (uncached / 1e6 * pricing["ds_in_miss"]
          + cached / 1e6 * pricing["ds_in_hit"]
          + gen / 1e6 * pricing["ds_out"])

    ypc = float(pricing.get("wb_yuan_per_credit") or 0)
    credits = (ds / ypc) if ypc > 0 else 0.0
    # 单次请求的等价成本，用来判断"这一轮对话值多少钱"
    per_req = (ds / req) if req else 0.0

    return {
        "req": req,
        "prompt_tok": int(prompt),
        "cached_tok": int(cached),
        "uncached_tok": int(uncached),
        "gen_tok": int(gen),
        "total_tok": int(total),
        "cache_hit_rate": round(hit, 4),
        "cache_hit_pct": round(hit * 100, 2),
        "ds_yuan": round(ds, 4),
        "wb_credits": round(credits, 1),
        "ds_yuan_per_req": round(per_req, 5),
        "credits_per_req": round(credits / req, 3) if req else 0.0,
    }


def snapshot(db):
    """首页/总览用的固定窗口快照：最近1小时、今日、本周、本月、累计。

    不复用 query()：那边会为每个窗口跑一次 GROUP BY 和极值子查询，
    首页每 30 秒轮询一次，没必要。这里走 ts 索引做 5 次 AGG。
    """
    now = time.time()
    lt = time.localtime(now)
    hour_start = now - 3600
    day_start = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    monday = day_start - (lt.tm_wday * 86400)          # 本周一 00:00
    month_start = time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1))

    pricing = get_pricing(db)
    out = {"now": now, "pricing": pricing}

    conn = connect(db, readonly=True)
    try:
        for key, start in (("hour", hour_start), ("today", day_start),
                           ("week", monday), ("month", month_start)):
            row = conn.execute(
                "SELECT %s FROM usage_event WHERE ts >= ?" % AGG_COLS, (start,)
            ).fetchone()
            d = compute_derived(dict(row), pricing)
            span_h = max(1e-9, (now - start) / 3600.0)
            d["start"] = start
            d["span_hours"] = round(span_h, 3)
            d["per_hour_window"] = round(d["total_tok"] / span_h, 1)
            d["prompt_per_hour"] = round(d["prompt_tok"] / span_h, 1)
            d["gen_per_hour"] = round(d["gen_tok"] / span_h, 1)
            d["per_hour_active"] = None
            out[key] = d

        row = conn.execute("SELECT %s FROM usage_event" % AGG_COLS).fetchone()
        d = compute_derived(dict(row), pricing)
        t_first = row["t_first"] or 0
        t_last = row["t_last"] or 0
        span_h = max(1e-9, (now - t_first) / 3600.0) if t_first else 0.0
        active_h = max(1e-9, (t_last - t_first) / 3600.0) if t_last > t_first else 0.0
        d["start"] = None
        d["span_hours"] = round(span_h, 3)
        d["per_hour_window"] = round(d["total_tok"] / span_h, 1) if span_h else 0
        d["prompt_per_hour"] = round(d["prompt_tok"] / span_h, 1) if span_h else 0
        d["gen_per_hour"] = round(d["gen_tok"] / span_h, 1) if span_h else 0
        d["per_hour_active"] = round(d["total_tok"] / active_h, 1) if active_h else None
        out["all"] = d
        out["db"] = {"rows": int(row["req"] or 0), "last_ts": t_last}
    finally:
        conn.close()
    return out


def backfill(db, log_path=DEFAULT_LOG, verbose=False):
    """把日志现有内容一次性导入（幂等）。供 CLI 与首次启动预热用。"""
    c = Collector(db, log_path, interval=0)
    c.tick()
    c._save_state()
    if verbose:
        print(json.dumps(c.stat, ensure_ascii=False, indent=2))
    return c.stat


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["backfill", "snapshot", "query", "pricing"])
    ap.add_argument("--db", default=db_path_default())
    ap.add_argument("--log", default=DEFAULT_LOG)
    ap.add_argument("--unit", default="hour")
    ap.add_argument("--from", dest="frm", type=float, default=None)
    ap.add_argument("--to", dest="to", type=float, default=None)
    a = ap.parse_args()

    init_db(a.db)
    if a.cmd == "backfill":
        print(json.dumps(backfill(a.db, a.log, True), ensure_ascii=False, indent=2))
    elif a.cmd == "snapshot":
        print(json.dumps(snapshot(a.db), ensure_ascii=False, indent=2))
    elif a.cmd == "query":
        print(json.dumps(query(a.db, a.frm, a.to, a.unit), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(get_pricing(a.db), ensure_ascii=False, indent=2))
