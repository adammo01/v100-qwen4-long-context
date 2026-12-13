#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V100 单并发速度基准。

权威数字全部取自 ninfer 自己打的 `[req N] done` 行（ttft / prefill / decode /
speculative 接受率 / reuse），客户端只看墙钟做交叉校验。

用法：
  python3 bench_single.py decode [ctx_tok] [out_tok] [reps]
  python3 bench_single.py prefill [ctx_tok]
  python3 bench_single.py cache [ctx_tok]        # A/B/A 往返，看长 prompt 能否被复用
  python3 bench_single.py grow [ctx_tok]         # 增长会话，看 cache 是否追到上一轮
  python3 bench_single.py sanity                 # 三问答，检查输出是否退化
"""
import json
import os
import re
import statistics
import sys
import time
import urllib.request

LOG = "/home/ubuntu/ninfer/logs/systemd-ninfer.log"
BASE = "http://127.0.0.1:8082"

RE_DONE = re.compile(
    r"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d+\] \[info\] ninfer-serve: \[req (\d+)\] done "
    r"finish=(\S+)(?: tool_calls=\d+)? prompt=(\d+) gen=(\d+) cache=(\d+) reuse=(\S+) ttft=(\d+)ms"
    r"(?: prefill=(\S+) decode=(\S+)tok/s wall=(\S+)s)?"
    r"(?: speculative=(\S+) ([\d.]+)tok/round \(([\d.]+)%\))?")

FILLER_BLOCK = """
### 3.2 Retry and backoff
All outbound calls go through the shared client. The client applies a capped
exponential backoff, records the attempt count on the current span, and never
retries on 4xx except 429. Callers may override the budget per call but not
above the process-wide cap.

    def fetch(url, *, attempts=4, base=0.2, cap=8.0):
        delay = base
        for i in range(attempts):
            try:
                return _get(url)
            except RetryableError:
                if i == attempts - 1:
                    raise
                time.sleep(min(delay, cap) + random.uniform(0, delay * 0.1))
                delay *= 2

### 3.3 Idempotency
Writes must carry an Idempotency-Key header. The gateway keeps the key mapping
for 24 hours and replays the original response on a duplicate key. The mapping
is stored in the same transaction as the business row, so a crash between the
two cannot produce a half-applied write.

### 3.4 Connection reuse
Keep-alive is enabled with a 90 second idle timeout. The pool is per-process and
per-host, sized to twice the worker count. DNS results are cached for 30 seconds
and refreshed in the background so a slow resolver never blocks a request path.

### 3.5 Timeouts
Every hop has an explicit budget: connect 1s, read 15s, total 30s. The total
budget is propagated downstream as a deadline header, and a downstream hop that
cannot finish in time fails fast instead of holding the connection open.
"""

CODE_TASK = """
Question: using the handbook above as background only, write a complete and
self-contained Python 3 implementation that solves the N-Queens problem with
bitwise operations. Requirements:
  1. a function `solve(n)` returning every distinct solution as a tuple of
     column indices;
  2. bit masks for columns and both diagonals, with no recursion depth tricks;
  3. a short Chinese comment on every non-obvious line;
  4. a `__main__` block that prints the count and the first three boards.
Output only the code, no explanation before or after it.
"""

SANITY = [
    ("17 * 23 = ? reply with the number only", "391"),
    ("Capital of France? reply with the city name only", "Paris"),
    ("One-line Python expression sorting [3,1,2] ascending", "sorted"),
]


def filler(n_tok, nonce):
    """按 ~4 字符/token 生成填充上下文。真实长度以日志里的 prompt= 为准。"""
    head = "Document revision %s.\n" % nonce
    target = max(400, int(n_tok * 4))
    parts = [head]
    total = len(head)
    i = 0
    while total < target:
        blk = FILLER_BLOCK.replace("### 3.", "### %d." % i)
        parts.append(blk)
        total += len(blk)
        i += 1
    return "".join(parts)


def model_id():
    try:
        with urllib.request.urlopen(BASE + "/v1/models", timeout=10) as r:
            d = json.loads(r.read())
        data = d.get("data") or []
        if data:
            return data[0].get("id") or "default"
    except Exception:
        pass
    return "default"


def chat(prompt, max_tokens, model, timeout=900):
    body = {"model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": 0,
            "stream": False}
    req = urllib.request.Request(
        BASE + "/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    dt = time.time() - t0
    try:
        d = json.loads(raw)
    except Exception:
        d = {}
    return dt, d


def parse_since(off):
    with open(LOG, "rb") as f:
        f.seek(off)
        txt = f.read().decode("utf-8", "replace")
    rows = []
    for ln in txt.split("\n"):
        m = RE_DONE.search(ln)
        if not m:
            continue
        pf = m.group(9)
        rows.append({
            "ts": m.group(1), "req": int(m.group(2)), "finish": m.group(3),
            "prompt": int(m.group(4)), "gen": int(m.group(5)), "cache": int(m.group(6)),
            "reuse": m.group(7), "ttft_ms": int(m.group(8)),
            "prefill": (None if (not pf or pf == "n/a")
                        else float(pf.replace("tok/s", ""))),
            "decode": float(m.group(10)) if m.group(10) else None,
            "wall": float(m.group(11)) if m.group(11) else None,
            "spec_round": float(m.group(13)) if m.group(13) else None,
            "spec_pct": float(m.group(14)) if m.group(14) else None,
        })
    return rows


def wait_rows(off, timeout=120, min_prompt=0):
    end = time.time() + timeout
    while time.time() < end:
        rows = [r for r in parse_since(off) if r["prompt"] >= min_prompt]
        if rows:
            return rows
        time.sleep(0.6)
    return []


def run_one(prompt, max_tokens, model, label, min_prompt=200):
    off = os.path.getsize(LOG)
    dt, resp = chat(prompt, max_tokens, model)
    usage = (resp or {}).get("usage") or {}
    rows = wait_rows(off, timeout=120, min_prompt=min_prompt)
    if not rows:
        print("  %-8s NO DONE LINE (client %.1fs usage=%s)" % (label, dt, usage))
        return None
    r = rows[-1]
    r["client_wall"] = round(dt, 2)
    print("  %-8s prompt=%-6d cache=%-6d gap=%-6d %-26s ttft=%5.1fs prefill=%-7s decode=%-6s" % (
        label, r["prompt"], r["cache"], r["prompt"] - r["cache"], r["reuse"],
        r["ttft_ms"] / 1000.0,
        ("%.0f" % r["prefill"]) if r["prefill"] else "-",
        ("%.1f" % r["decode"]) if r["decode"] else "-"))
    return r


def summarize(name, rows):
    warm = [r for r in rows if r["reuse"] != "full_reset"] or rows
    dec_w = [r["decode"] for r in warm if r["decode"]]
    ttf = [r["ttft_ms"] / 1000.0 for r in rows]
    ttf_w = [r["ttft_ms"] / 1000.0 for r in warm]
    pf = [r["prefill"] for r in rows if r["prefill"]]
    sp = [r["spec_pct"] for r in rows if r["spec_pct"]]
    s = {
        "name": name, "n": len(rows),
        "decode_med": round(statistics.median(dec_w), 1) if dec_w else None,
        "decode_all": [round(r["decode"], 1) for r in rows if r["decode"]],
        "ttft_cold": round(ttf[0], 2) if ttf else None,
        "ttft_warm_med": round(statistics.median(ttf_w), 2) if ttf_w else None,
        "prefill_med": round(statistics.median(pf)) if pf else None,
        "mtp_med": round(statistics.median(sp), 1) if sp else None,
        "prompt": rows[0]["prompt"] if rows else None,
        "reuse": [r["reuse"] for r in rows],
    }
    print("  => decode_med=%s tok/s  ttft_cold=%ss  ttft_warm=%ss  prefill=%s tok/s  mtp=%s%%"
          % (s["decode_med"], s["ttft_cold"], s["ttft_warm_med"],
             s["prefill_med"], s["mtp_med"]))
    return s


def test_cache(ctx_tok, model):
    """A -> B -> A 往返。若第三跳仍是 full_reset，说明长上下文 KV 没被留住。"""
    print("[cache] %d tok 上下文往返 A>B>A" % ctx_tok)
    pa = filler(ctx_tok, "cacheA") + CODE_TASK
    pb = filler(ctx_tok, "cacheB") + CODE_TASK
    rows = []
    for p, tag in ((pa, "A1"), (pb, "B1"), (pa, "A2")):
        r = run_one(p, 8, model, tag)
        if r:
            rows.append(r)
    hit = [r for r in rows if r["reuse"] != "full_reset"]
    s = {"name": "cache", "prompt": rows[0]["prompt"] if rows else None,
         "ttft": [round(r["ttft_ms"] / 1000.0, 1) for r in rows],
         "reuse": [r["reuse"] for r in rows],
         "restored": len(hit), "n": len(rows),
         "ttft_a2": round(rows[2]["ttft_ms"] / 1000.0, 1) if len(rows) > 2 else None}
    print("  => 复用 %d/%d，第三跳 ttft=%ss" % (s["restored"], s["n"], s["ttft_a2"]))
    return s


def test_grow(base_tok, model, steps=4):
    """模拟 agent 增长会话：每轮把上一轮整段当前缀再追加内容。
    理想情况下第 N 轮的 cache 应等于第 N-1 轮的 prompt（gap≈0）；
    若 cache 卡死不动，gap 会逐轮变大——那就是状态检查点没往前走。"""
    print("[grow] 模拟增长会话：%d tok 起步，每轮追加约 1.6K" % base_tok)
    p = filler(base_tok, "grow%d" % base_tok) + \
        "\n\nTASK 1: write a python function that reverses a singly linked list. Code only."
    prompts = [p]
    for i in range(2, steps + 1):
        tail = ("\n\nASSISTANT: def rev(head):\n    prev = None\n    while head:\n"
                "        nxt = head.next\n        head.next = prev\n        prev = head\n"
                "        head = nxt\n    return prev\n\nTOOL result:\n"
                + filler(1600, "g%d" % i)
                + "\n\nTASK %d: add type hints and a docstring to that function. Code only." % i)
        p = p + tail
        prompts.append(p)
    rows = []
    for i, pr in enumerate(prompts, 1):
        r = run_one(pr, 8, model, "turn%d" % i)
        if r:
            rows.append(r)
    adv = sum(1 for i, r in enumerate(rows) if i > 0 and (r["prompt"] - r["cache"]) < 600)
    s = {"name": "grow", "n": len(rows),
         "prompt": [r["prompt"] for r in rows],
         "cache": [r["cache"] for r in rows],
         "gap": [r["prompt"] - r["cache"] for r in rows],
         "ttft": [round(r["ttft_ms"] / 1000.0, 1) for r in rows],
         "reuse": [r["reuse"] for r in rows],
         "advanced": adv}
    print("  => 贴住上一轮的轮数 %d/%d；ttft=%s" % (adv, max(0, len(rows) - 1), s["ttft"]))
    return s


def test_sanity(model):
    print("[sanity] 三问答，检查输出是否退化（同时看 finish_reason 与是否漏出 reasoning）")
    ok = 0
    for q, expect in SANITY:
        dt, resp = chat(q, 400, model)
        try:
            ch = resp["choices"][0]
            txt = ch["message"].get("content")
            fr = ch.get("finish_reason")
            rc = (ch["message"].get("reasoning_content") or "")
        except Exception:
            txt, fr, rc = "<no content>", "?", ""
        good = expect.lower() in (txt or "").lower()
        ok += 1 if good else 0
        print("  Q: %-40s -> %-30s fr=%-7s thinking=%-4s %s" % (
            q[:40], (txt or "")[:30].replace("\n", " "), fr,
            "yes" if rc else "no", "OK" if good else "MISS(expect %s)" % expect))
    print("  => %d/%d" % (ok, len(SANITY)))
    return {"name": "sanity", "ok": ok, "n": len(SANITY)}


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    model = model_id()
    print("model=%s  time=%s" % (model, time.strftime("%F %T")))
    out = {}
    if mode == "decode":
        ctx = int(sys.argv[2]) if len(sys.argv) > 2 else 32768
        nt = int(sys.argv[3]) if len(sys.argv) > 3 else 300
        reps = int(sys.argv[4]) if len(sys.argv) > 4 else 3
        print("[decode] 上下文 ~%d tok，输出 %d tok，重复 %d 次" % (ctx, nt, reps))
        p = filler(ctx, "d%d" % ctx) + CODE_TASK
        out["decode"] = summarize("decode", [
            r for r in (run_one(p, nt, model, "run%d" % (i + 1)) for i in range(reps)) if r])
    elif mode == "prefill":
        ctx = int(sys.argv[2]) if len(sys.argv) > 2 else 65536
        print("[prefill] 冷长上下文 ~%d tok，只出 4 tok" % ctx)
        p = filler(ctx, "p%d" % ctx) + "\n\nSummarize the material above in one word."
        out["prefill"] = summarize("prefill", [
            r for r in (run_one(p, 4, model, "cold"),) if r])
    elif mode == "cache":
        ctx = int(sys.argv[2]) if len(sys.argv) > 2 else 40000
        out["cache"] = test_cache(ctx, model)
    elif mode == "grow":
        ctx = int(sys.argv[2]) if len(sys.argv) > 2 else 68000
        out["grow"] = test_grow(ctx, model)
    elif mode == "sanity":
        out["sanity"] = test_sanity(model)
    else:
        print("unknown mode")
        return 2
    print("ALLJSON:" + json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
