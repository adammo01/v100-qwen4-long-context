#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
关掉 loopguard 的「自动开思考」—— 实测代价不可接受。

证据（2026-11-27 22:40-22:48 真实流量）：
  think=False 的步间隔 4-10s；think=True 的步 39-157s
  ninfer: requested_output_tokens=16384(客户端指定)，思考吃掉预算 → 答案几乎为空
  下一步 prompt 多出上万 token → prefill 6-8s，累计 40-160s/次
  [req 103] error client disconnected ← 客户端等不及主动断开

保留能力：inject（循环检测注入提示）仍然生效，它是零延迟的。
"""
import io

P = "tools/loopguard.py"
s = io.open(P, encoding="utf-8").read()
orig = s

# ── 1) 事前判断：受 --auto-think 控制 ──
old = '''                if "enable_thinking" not in body:'''
new = '''                if ARGS.auto_think == "on" and "enable_thinking" not in body:'''
assert old in s, "pre_think 条件未匹配"
s = s.replace(old, new, 1)

# ── 2) inject 时的思考升级：同样受控 ──
old = '''                    body["enable_thinking"] = True
                    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                           "event": act, "path": path,
                           "thinking_upgraded": True}'''
new = '''                    # 思考升级默认关闭：实测一次思考 40-160s，且会吃光客户端给的
                    # 输出预算（16384）导致答案为空，反而更卡。
                    if ARGS.auto_think == "on":
                        body["enable_thinking"] = True
                    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                           "event": act, "path": path,
                           "thinking_upgraded": ARGS.auto_think == "on"}'''
assert old in s, "inject 思考升级段未匹配"
s = s.replace(old, new, 1)

# ── 3) 新增参数，默认 off ──
old = '''    ap.add_argument("--gate-timeout", type=int, default=3)'''
new = '''    ap.add_argument("--auto-think", default="off", choices=["on", "off"],
                    help="是否自动给请求开思考。off=不干预（默认）。"
                         "实测 on 的代价：一次思考 40-160s，且吃光输出预算致答案为空")
    ap.add_argument("--gate-timeout", type=int, default=3)'''
assert old in s, "参数段未匹配"
s = s.replace(old, new, 1)

# ── 4) 启动横幅带上状态，便于核对 ──
old = '''    print("loopguard on :%d -> %s (limit=%d) log=%s"
          % (ARGS.port, ARGS.upstream, ARGS.limit, LOG_PATH), flush=True)'''
new = '''    print("loopguard on :%d -> %s (limit=%d family=%d auto_think=%s gate=%s) log=%s"
          % (ARGS.port, ARGS.upstream, ARGS.limit, ARGS.family_limit,
             ARGS.auto_think, ARGS.gate_mode, LOG_PATH), flush=True)'''
assert old in s, "启动横幅未匹配"
s = s.replace(old, new, 1)

assert s != orig
io.open(P, "w", encoding="utf-8").write(s)
print("已改 4 处：pre_think 受控 / inject 升级受控 / 新增 --auto-think / 横幅带状态")
