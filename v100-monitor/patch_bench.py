#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 v100-monitor/web.py 增加并发压测：/bench 页面 + /api/bench/stream SSE。

设计要点：
- 并发从服务端发起（线程池），不受浏览器同源 6 连接限制
- 流式读取（read1）以拿到真实 TTFT
- 直连 ninfer(8082)，绕过 loopguard 的注入，测的是引擎本身
- 全局记住最近一次 C1 基线，用于算加速比
"""
import io, re

P = "/home/ubuntu/v100-monitor/web.py"
s = io.open(P, encoding="utf-8").read()
orig = s

# ── 1) 依赖与常量 ──
if "import urllib.request" not in s:
    s = s.replace("import time\n", "import time\nimport urllib.error\nimport urllib.request\n", 1)

anchor = 'INDEX_PATH = os.path.join(BASE, "index.html")'
assert anchor in s, "INDEX_PATH 锚点未找到"
consts = anchor + '''
BENCH_HTML_PATH = os.path.join(BASE, "bench.html")

# 压测直连推理引擎（绕过 loopguard 的注入，测引擎本身）
LLM_UPSTREAM = os.environ.get("LLM_UPSTREAM", "http://127.0.0.1:8082")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3.8-27b")

CTX_PRESETS = {"short": 500, "mid": 8000, "long": 32000}
TOKENS_PER_WORD = 5.4          # 实测：w0 w1 ... 约 5.4 token/词

TASK_PROMPTS = {
    "count": "从 1 开始依次输出整数，每行一个，一直输出到被截断为止。不要任何解释、不要省略号。",
    "game": ("用单个 HTML 文件写一个可玩的贪吃蛇小游戏，内联 CSS 和 JS，"
             "不要任何外部依赖，打开就能玩，要有计分、暂停和重开。"
             "只输出完整 HTML 代码，不要解释、不要 markdown 围栏。"),
}

BENCH_BASELINE = {"tok_s": None}   # 最近一次 C1 的聚合吞吐，用于算加速比
'''
s = s.replace(anchor, consts, 1)

# ── 2) 压测函数（插在 def main 之前） ──
anchor = "def main():"
assert anchor in s, "main 锚点未找到"
funcs = '''def _fill_words(n_tokens):
    """生成约 n_tokens 个 token 的填充文本（英文编号词，token 比稳定）。"""
    n_words = max(1, int(n_tokens / TOKENS_PER_WORD))
    return " ".join("w%d" % i for i in range(n_words))


def bench_worker(i, prompt, out_tokens, mode, q):
    """单个压测请求：流式读，逐块累计，拿到 TTFT 与真实 token 数。"""
    body = {
        "model": LLM_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": out_tokens,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    req = urllib.request.Request(
        LLM_UPSTREAM.rstrip("/") + "/v1/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"}, method="POST")

    t0 = time.time()
    t_first = None
    parts = []
    n_delta = 0
    usage = None
    finish = None
    err = None
    last_emit = 0.0

    try:
        with urllib.request.urlopen(req, timeout=1800) as r:
            reader = getattr(r, "read1", None) or r.read
            buf = b""
            while True:
                chunk = reader(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\\n" in buf:
                    line, buf = buf.split(b"\\n", 1)
                    line = line.strip()
                    if not line.startswith(b"data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == b"[DONE]" or not payload:
                        continue
                    try:
                        d = json.loads(payload)
                    except Exception:
                        continue
                    if t_first is None:
                        t_first = time.time()
                    if d.get("usage"):
                        usage = d["usage"]
                    for ch in (d.get("choices") or []):
                        if ch.get("finish_reason"):
                            finish = ch["finish_reason"]
                        delta = ch.get("delta") or {}
                        c = delta.get("content") or delta.get("reasoning_content")
                        if c:
                            parts.append(c)
                            n_delta += 1
                    now = time.time()
                    if now - last_emit > 0.5:
                        last_emit = now
                        q.put({"kind": "progress", "i": i, "tokens": n_delta,
                               "elapsed": round(now - t0, 2)})
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, str(e)[:180])

    wall = time.time() - t0
    text = "".join(parts)
    gen = (usage or {}).get("completion_tokens") or n_delta
    q.put({
        "kind": "done", "i": i, "mode": mode,
        "tokens": gen, "wall": round(wall, 2),
        "ttft": round(t_first - t0, 3) if t_first else None,
        "tok_s": round(gen / wall, 1) if wall > 0 else 0,
        "finish": finish, "error": err,
        "text": text if mode == "game" else None,
        "html_bytes": len(text) if mode == "game" else 0,
    })


def bench_run(handler, qs):
    """SSE：起 N 个线程并发跑，边跑边推。"""
    def arg(k, d):
        v = qs.get(k)
        return v[0] if v else d

    try:
        n = max(1, min(32, int(arg("n", "4"))))
        out = max(16, min(16384, int(arg("out", "512"))))
        ctx_raw = arg("ctx", "mid")
        ctx = CTX_PRESETS.get(ctx_raw)
        if ctx is None:
            ctx = max(100, min(120000, int(ctx_raw)))
        mode = arg("mode", "count")
        if mode not in TASK_PROMPTS:
            mode = "count"
    except Exception as e:
        handler._send(400, json.dumps({"kind": "error", "msg": "参数错误: %r" % (e,)},
                                      ensure_ascii=False),
                      "application/json; charset=utf-8")
        return

    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache, no-transform")
    handler.send_header("Connection", "keep-alive")
    handler.send_header("X-Accel-Buffering", "no")
    handler.end_headers()

    def emit(obj):
        handler.wfile.write(("data: " + json.dumps(obj, ensure_ascii=False) + "\\n\\n").encode("utf-8"))
        handler.wfile.flush()

    filler = _fill_words(ctx)
    prompt = (filler + "\\n\\n" + TASK_PROMPTS[mode]) if filler else TASK_PROMPTS[mode]
    t_start = time.time()
    emit({"kind": "start", "n": n, "ctx": ctx, "out": out, "mode": mode})

    for i in range(n):
        threading.Thread(target=bench_worker,
                         args=(i, prompt, out, mode, q), daemon=True).start()

    results = []
    try:
        while len(results) < n:
            try:
                msg = q.get(timeout=10)
            except queue.Empty:
                handler.wfile.write(b": keepalive\\n\\n")
                handler.wfile.flush()
                continue
            if msg.get("kind") == "done":
                results.append(msg)
            emit(msg)

        wall = time.time() - t_start
        ok = [r for r in results if not r["error"]]
        total = sum(r["tokens"] for r in ok)
        per = [r["tok_s"] for r in ok]
        agg = round(total / wall, 1) if wall > 0 else 0

        if n == 1 and agg:
            BENCH_BASELINE["tok_s"] = agg
        base = BENCH_BASELINE.get("tok_s")
        speedup = round(agg / base, 2) if (base and n > 1 and agg) else None

        emit({"kind": "summary", "wall": round(wall, 2),
              "total_tokens": total, "agg_tok_s": agg,
              "per_req_avg": round(sum(per) / len(per), 1) if per else 0,
              "speedup": speedup, "baseline_tok_s": base,
              "ok": len(ok), "n": n})
    except Exception:
        pass


def main():'''
s = s.replace(anchor, funcs, 1)

# ── 3) 路由：/bench 页面 ──
anchor = '''        if path == "/api/stream":'''
assert anchor in s, "/api/stream 锚点未找到"
bench_route = '''        if path in ("/bench", "/bench.html"):
            try:
                with open(BENCH_HTML_PATH, "rb") as f:
                    body = f.read()
            except Exception as e:
                self._send(500, "bench.html 读取失败: %r" % (e,), "text/plain; charset=utf-8")
                return
            self._send(200, body, "text/html; charset=utf-8")
            return

        if path == "/api/bench/stream":
            from urllib.parse import urlparse, parse_qs
            bench_run(self, parse_qs(urlparse(self.path).query))
            return

'''
s = s.replace(anchor, bench_route + anchor, 1)

assert s != orig
io.open(P, "w", encoding="utf-8").write(s)
print("web.py 已改：+3 依赖/常量, +3 函数, +2 路由")
