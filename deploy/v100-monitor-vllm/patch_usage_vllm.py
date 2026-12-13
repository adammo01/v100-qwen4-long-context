# -*- coding: utf-8 -*-
"""把「上下文用量账本」的数据源从 ninfer 日志切到 vLLM /metrics。

改动三处：
  1) usage_db.init_db 迁移 n_req 列（旧行默认 1，vLLM 行写本批完成数）
  2) AGG_COLS 的 req 由 count(*) 改为 sum(n_req)，否则 vLLM 批次行会把请求数算成「批次数」
  3) 新增 VllmCollector：按 interval 差分累计计数器落一行/批
  4) web.py 启动时优先用 VllmCollector（vLLM 在线），否则回退日志采集器
"""
import io
import shutil
import sys
import time

U = "/home/ubuntu/v100-monitor/usage_db.py"
W = "/home/ubuntu/v100-monitor/web.py"

OLD_INIT = '''def init_db(path):
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()'''

NEW_INIT = '''def init_db(path):
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        # 旧库没有 n_req：补列并让历史行按「1 行 = 1 请求」计入
        cols = [r[1] for r in conn.execute("PRAGMA table_info(usage_event)").fetchall()]
        if "n_req" not in cols:
            conn.execute("ALTER TABLE usage_event ADD COLUMN n_req INTEGER NOT NULL DEFAULT 1")
        conn.execute("UPDATE usage_event SET n_req=1 WHERE n_req IS NULL")
        conn.commit()
    finally:
        conn.close()'''

OLD_AGG = '''AGG_COLS = (
    "count(*) AS req, "'''
NEW_AGG = '''AGG_COLS = (
    "coalesce(sum(n_req),0) AS req, "'''

VLLM_CLASS = '''# ---------------------------------------------------------------- vLLM 采集
class VllmCollector(threading.Thread):
    """差分 vLLM /metrics 累计计数器 → 落库（替代已下线的 ninfer 日志）。

    vLLM 不写逐请求日志，只暴露累计值，因此每个 interval 落一行，
    代表「这一批完成的请求」：
      n_req      本批完成请求数（request_prompt_tokens_count 差值）
      prompt_tok 本批 prompt token（request_prompt_tokens_sum 差值）
      gen_tok    本批生成 token（request_generation_tokens_sum 差值）
      cached_tok 本批命中前缀缓存的 token（prompt_tokens_cached_total 差值）
      ttft_ms    本批平均 TTFT
    这样 hour/today/周/月 的 token、成本、缓存命中率口径与 ninfer 时期一致。
    """

    daemon = True

    KEYS = {
        "done": "vllm:request_prompt_tokens_count",
        "ptok": "vllm:request_prompt_tokens_sum",
        "gtok": "vllm:request_generation_tokens_sum",
        "cached": "vllm:prompt_tokens_cached_total",
        "ttft": "vllm:time_to_first_token_seconds_sum",
        "pref": "vllm:request_prefill_time_seconds_sum",
        "dect": "vllm:request_decode_time_seconds_sum",
        "spec_acc": "vllm:spec_decode_num_accepted_tokens_total",
        "spec_draft": "vllm:spec_decode_num_draft_tokens_total",
        "spec_rounds": "vllm:spec_decode_num_drafts_total",
    }

    def __init__(self, db, port=8084, interval=5.0):
        super().__init__(name="vllm-usage-collector")
        self.db = db
        self.port = int(port)
        self.interval = interval
        self.prev = None
        self.stat = {"lines": 0, "inserted": 0, "last_scan": 0,
                     "last_ts": self._db_last_ts(), "err": None}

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

    def _scrape(self):
        import urllib.request
        try:
            req = urllib.request.Request("http://127.0.0.1:%d/metrics" % self.port)
            with urllib.request.urlopen(req, timeout=3.0) as r:
                text = r.read().decode("utf-8", "replace")
        except Exception:
            return None
        out = {k: 0.0 for k in self.KEYS}
        for line in text.splitlines():
            if not line or line[0] == "#":
                continue
            try:
                name, rest = line.split("{", 1)
                val = float(rest.rsplit("}", 1)[1].strip())
            except Exception:
                continue
            n = name.strip()
            for k, metric in self.KEYS.items():
                if n == metric:
                    out[k] = out[k] + val
        if not any(out.values()):
            return None
        return out

    def tick(self):
        m = self._scrape()
        if m is None:
            self.stat["err"] = "metrics 不可达"
            self.stat["last_scan"] = time.time()
            return
        if self.prev is None:
            self.prev = m
            self.stat["err"] = None
            self.stat["last_scan"] = time.time()
            return

        d = {k: m[k] - self.prev.get(k, 0.0) for k in m}
        self.prev = m
        self.stat["err"] = None
        self.stat["last_scan"] = time.time()

        n = int(d["done"])
        if n <= 0:
            return

        ts = time.time()
        ts_text = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
        row = {
            "ts": ts,
            "ts_text": ts_text,
            "req_no": 0,
            "finish": "vllm",
            "prompt_tok": int(d["ptok"]),
            "gen_tok": int(d["gtok"]),
            "cached_tok": int(d["cached"]),
            "reuse": None,
            "ttft_ms": int(d["ttft"] / n * 1000.0),
            "decode_tps": round(d["gtok"] / d["dect"], 1) if d["dect"] > 0 else None,
            "wall_s": round(d["pref"] + d["dect"], 3),
            "spec_round": round(d["spec_acc"] / d["spec_rounds"], 2) if d["spec_rounds"] > 0 else None,
            "spec_pct": round(d["spec_acc"] / d["spec_draft"] * 100.0, 1) if d["spec_draft"] > 0 else None,
            "src": "vllm",
            "n_req": n,
            "dedup": "vllm|%d|%d|%d" % (int(ts), n, int(d["ptok"])),
        }
        conn = connect(self.db)
        try:
            conn.execute(
                "INSERT OR IGNORE INTO usage_event"
                "(ts, ts_text, req_no, finish, prompt_tok, gen_tok, cached_tok, reuse,"
                " ttft_ms, decode_tps, wall_s, spec_round, spec_pct, src, n_req, dedup)"
                " VALUES(:ts,:ts_text,:req_no,:finish,:prompt_tok,:gen_tok,:cached_tok,"
                ":reuse,:ttft_ms,:decode_tps,:wall_s,:spec_round,:spec_pct,:src,:n_req,:dedup)",
                row,
            )
            conn.commit()
        finally:
            conn.close()
        self.stat["inserted"] += 1
        self.stat["last_ts"] = ts_text

    def run(self):
        while True:
            try:
                self.tick()
            except Exception as e:      # 采集不因单次失败退出
                self.stat["err"] = repr(e)
            time.sleep(self.interval)


'''

OLD_WEB = '''            USAGE_COLLECTOR = usage_db.Collector(USAGE_DB, NINFER_LOG, interval=3.0)
            USAGE_COLLECTOR.tick()          # 先补历史（幂等，按 offset 续跑）'''

NEW_WEB = '''            if _probe_health(VLLM_PORT):
                # vLLM 在线：账本改读 /metrics 累计计数器（日志源已下线）
                USAGE_COLLECTOR = usage_db.VllmCollector(USAGE_DB, VLLM_PORT, interval=5.0)
                USAGE_COLLECTOR.tick()      # 先建基线，避免把历史累计记成一批
            else:
                USAGE_COLLECTOR = usage_db.Collector(USAGE_DB, NINFER_LOG, interval=3.0)
                USAGE_COLLECTOR.tick()      # 先补历史（幂等，按 offset 续跑）'''


def patch(path, pairs, must_all=True):
    src = io.open(path, encoding="utf-8").read()
    before = len(src)
    for old, new in pairs:
        if old not in src:
            print("MISS in %s: %r" % (path, old[:60]))
            if must_all:
                return False
            continue
        src = src.replace(old, new, 1)
    io.open(path, "w", encoding="utf-8", newline="").write(src)
    print("patched %s  %d -> %d bytes" % (path, before, len(src)))
    return True


def main():
    tag = time.strftime("%Y%m%d-%H%M%S")
    for p in (U, W):
        shutil.copyfile(p, p + ".bak-live-" + tag)
    ok = patch(U, [(OLD_INIT, NEW_INIT), (OLD_AGG, NEW_AGG)])
    if not ok:
        return 2
    src = io.open(U, encoding="utf-8").read()
    if "class VllmCollector" not in src:
        marker = "# ---------------------------------------------------------------- 聚合"
        if marker not in src:
            print("MARKER_AGG_MISSING")
            return 3
        src = src.replace(marker, VLLM_CLASS + marker, 1)
        io.open(U, "w", encoding="utf-8", newline="").write(src)
        print("inserted VllmCollector")
    ok = patch(W, [(OLD_WEB, NEW_WEB)])
    if not ok:
        return 4
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
