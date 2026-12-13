#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""两处修复：
1) /api/bench/stop 真正取消服务端任务（之前只关前端 EventSource，后端线程还在烧算力）
2) 暴露 engine_max（max-concurrency），前端提示"N 路里只有 4 路真并行，其余排队"
"""
import io

P = "/home/ubuntu/v100-monitor/web.py"
s = io.open(P, encoding="utf-8").read()
orig = s

# ── 1) 全局状态 ──
old = '''BENCH_BASELINE = {"tok_s": None}   # 最近一次 C1 的聚合吞吐，用于算加速比'''
new = '''BENCH_BASELINE = {"tok_s": None}   # 最近一次 C1 的聚合吞吐，用于算加速比
# 取消信号：gen 变化或 stop=True 时 worker 主动退出。
# 之前只关前端 EventSource，后端线程仍会把 4096×8 跑完，白烧 100 秒算力。
BENCH_CTX = {"stop": False, "gen": 0}
# 引擎的 --max-concurrency，超过这个数的路数只会排队（不乱并行）
ENGINE_MAX_CONCURRENCY = int(os.environ.get("ENGINE_MAX_CONCURRENCY", "4"))'''
assert old in s, "BENCH_BASELINE 锚点未匹配"
s = s.replace(old, new, 1)

# ── 2) worker 加 gen 参数 + 循环内检查取消 ──
old = '''def bench_worker(i, prompt, out_tokens, mode, q, theme=None):'''
new = '''def bench_worker(i, prompt, out_tokens, mode, q, theme=None, gen=0):'''
assert old in s, "worker 签名未匹配"
s = s.replace(old, new, 1)

old = '''            buf = b""
            while True:
                chunk = reader(4096)'''
new = '''            buf = b""
            while True:
                if BENCH_CTX["stop"] or BENCH_CTX["gen"] != gen:
                    err = "已取消"
                    break
                chunk = reader(4096)'''
assert old in s, "读取循环未匹配"
s = s.replace(old, new, 1)

# ── 3) run 开始时重置信号 + 传 gen ──
old = '''    filler = _fill_words(ctx)
    base_prompt = TASK_PROMPTS[mode]'''
new = '''    BENCH_CTX["stop"] = False
    BENCH_CTX["gen"] += 1
    my_gen = BENCH_CTX["gen"]

    filler = _fill_words(ctx)
    base_prompt = TASK_PROMPTS[mode]'''
assert old in s, "run 起始段未匹配"
s = s.replace(old, new, 1)

old = '''        threading.Thread(target=bench_worker,
                         args=(i, p, out, mode, q, theme), daemon=True).start()'''
new = '''        threading.Thread(target=bench_worker,
                         args=(i, p, out, mode, q, theme, my_gen), daemon=True).start()'''
assert old in s, "线程启动未匹配"
s = s.replace(old, new, 1)

# ── 4) start 事件带 engine_max ──
old = '''    emit({"kind": "start", "n": n, "ctx": ctx, "out": out, "mode": mode,
          "themes": [t for _, t in jobs]})'''
new = '''    emit({"kind": "start", "n": n, "ctx": ctx, "out": out, "mode": mode,
          "themes": [t for _, t in jobs],
          "engine_max": ENGINE_MAX_CONCURRENCY})'''
assert old in s, "start 事件未匹配"
s = s.replace(old, new, 1)

# ── 5) stop 路由 ──
old = '''        if path == "/api/bench/stream":'''
new = '''        if path == "/api/bench/stop":
            BENCH_CTX["stop"] = True
            self._send(200, json.dumps({"ok": True, "msg": "已发送取消信号"},
                                       ensure_ascii=False),
                       "application/json; charset=utf-8")
            return

        if path == "/api/bench/stream":'''
assert old in s, "stream 路由未匹配"
s = s.replace(old, new, 1)

assert s != orig
io.open(P, "w", encoding="utf-8").write(s)
print("已改 5 处：取消信号 / worker 检查 / gen 传递 / engine_max / stop 路由")
