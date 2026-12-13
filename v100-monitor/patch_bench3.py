#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""让每一路压测用**不同的游戏主题**，并把 theme 带到 done 事件里给前端显示。"""
import io

P = "/home/ubuntu/v100-monitor/web.py"
s = io.open(P, encoding="utf-8").read()
orig = s

# ── 1) 主题池 + prompt 占位符 ──
old = '''TASK_PROMPTS = {
    "count": "从 1 开始依次输出整数，每行一个，一直输出到被截断为止。不要任何解释、不要省略号。",
    "game": ("用单个 HTML 文件写一个可玩的贪吃蛇小游戏，内联 CSS 和 JS，"
             "不要任何外部依赖，打开就能玩，要有计分、暂停和重开。"
             "只输出完整 HTML 代码，不要解释、不要 markdown 围栏。"),
}'''
new = '''# 每路取不同主题，避免并发时产出雷同
GAME_THEMES = [
    "贪吃蛇", "打砖块 breakout", "俄罗斯方块", "2048", "扫雷",
    "五子棋", "飞机大战", "跳一跳", "连连看", "迷宫寻路",
    "乒乓球 pong", "Flappy Bird 像素鸟", "翻牌记忆配对", "接水果",
    "躲避障碍赛车", "太空射击", "推箱子", "弹球打靶",
]

TASK_PROMPTS = {
    "count": "从 1 开始依次输出整数，每行一个，一直输出到被截断为止。不要任何解释、不要省略号。",
    "game": ("用单个 HTML 文件写一个可玩的「{theme}」小游戏，内联 CSS 和 JS，"
             "不要任何外部依赖，打开就能玩，要有计分和重开按钮。"
             "代码尽量紧凑（总长控制在 300 行内），只输出完整 HTML，不要解释、不要 markdown 围栏。"),
}'''
assert old in s, "TASK_PROMPTS 未匹配"
s = s.replace(old, new, 1)

# ── 2) bench_worker 接收 theme 并在 done 里带回 ──
old = '''def bench_worker(i, prompt, out_tokens, mode, q):'''
new = '''def bench_worker(i, prompt, out_tokens, mode, q, theme=None):'''
assert old in s, "bench_worker 签名未匹配"
s = s.replace(old, new, 1)

old = '''    q.put({
        "kind": "done", "i": i, "mode": mode,'''
new = '''    q.put({
        "kind": "done", "i": i, "mode": mode, "theme": theme,'''
assert old in s, "done 事件未匹配"
s = s.replace(old, new, 1)

# ── 3) bench_run：每路独立 prompt + 独立主题 ──
old = '''    filler = _fill_words(ctx)
    prompt = (filler + "\\n\\n" + TASK_PROMPTS[mode]) if filler else TASK_PROMPTS[mode]
    q = queue.Queue()'''
new = '''    filler = _fill_words(ctx)
    base_prompt = TASK_PROMPTS[mode]
    # 每路不同主题（mode=count 时主题无意义，用编号占位保持签名一致）
    jobs = []
    for i in range(n):
        theme = GAME_THEMES[i % len(GAME_THEMES)] if mode == "game" else None
        task = base_prompt.replace("{theme}", theme) if theme else base_prompt
        jobs.append(((filler + "\\n\\n" + task) if filler else task, theme))
    q = queue.Queue()'''
assert old in s, "prompt 构造段未匹配"
s = s.replace(old, new, 1)

old = '''    for i in range(n):
        threading.Thread(target=bench_worker,
                         args=(i, prompt, out, mode, q), daemon=True).start()'''
new = '''    for i, (p, theme) in enumerate(jobs):
        threading.Thread(target=bench_worker,
                         args=(i, p, out, mode, q, theme), daemon=True).start()'''
assert old in s, "线程启动段未匹配"
s = s.replace(old, new, 1)

# start 事件带上主题清单，前端可先显示
old = '''    emit({"kind": "start", "n": n, "ctx": ctx, "out": out, "mode": mode})'''
new = '''    emit({"kind": "start", "n": n, "ctx": ctx, "out": out, "mode": mode,
          "themes": [t for _, t in jobs]})'''
assert old in s, "start 事件未匹配"
s = s.replace(old, new, 1)

assert s != orig
io.open(P, "w", encoding="utf-8").write(s)
print("已改 4 处：主题池 / worker 带 theme / 每路独立 prompt / start 带主题清单")
