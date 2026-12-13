#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
修 loopguard 的致命缺陷：
1) STATE 半成品结构 -> KeyError: 'sig' -> 带 tool_calls 的请求全部断连
2) check() 抛异常时没有兜底 -> 连接直接断，客户端报"网络故障"
3) _relay 用 read(4096) -> SSE 流式被憋住凑满 4KB 才发，TTFT 被拖死
4) got is None 时整条 pop -> 连 gate/router 缓存一起清掉，冷却失效
"""
import io, sys

P = "tools/loopguard.py"
s = io.open(P, encoding="utf-8").read()
orig = s

# ── 1) 新增 _state()：唯一的状态初始化入口 ──
anchor = "def check(body):"
assert anchor in s, "未找到 def check(body):"
helper = '''def _state(key):
    """取会话状态，**保证结构完整**。

    历史 bug：pre_think 用 STATE.setdefault(_sk, {}) 只写 gate/router，
    随后 check() 读到同一 key 却没有 "sig" -> KeyError -> 连接被掐断，
    客户端表现为"网络故障"。所有写入/读取必须走这里。
    """
    st = STATE.get(key)
    if not isinstance(st, dict):
        st = {}
        STATE[key] = st
    st.setdefault("sig", None)
    st.setdefault("count", 0)
    st.setdefault("injected", 0)
    st.setdefault("started", time.time())
    return st


'''
s = s.replace(anchor, helper + anchor, 1)

# ── 2) check() 用 _state()，且 got is None 时只重置计数不清缓存 ──
old = '''    if got is None:
        with LOCK:
            STATE.pop(key, None)
        return "pass", None'''
new = '''    if got is None:
        # 只重置"连续相同"计数，**保留** gate/router 缓存
        # （整条 pop 会让 gate 缓存和 think_streak 反复归零，冷却形同失效）
        with LOCK:
            st = _state(key)
            st["sig"], st["count"] = None, 0
        return "pass", None'''
assert old in s, "got is None 段未匹配"
s = s.replace(old, new, 1)

old = '''        st = STATE.setdefault(key, {"sig": None, "count": 0, "injected": 0,
                                    "started": time.time()})
        if st["sig"] == sig:'''
new = '''        st = _state(key)
        if st["sig"] == sig:'''
assert old in s, "check 的 setdefault 未匹配"
s = s.replace(old, new, 1)

# ── 3) pre_think 的两处半成品写入改用 _state() ──
old = 'STATE.setdefault(_sk, {})["router"] = _new_rs'
assert old in s, "router 写入未匹配"
s = s.replace(old, 'with LOCK:\n                            _state(_sk)["router"] = _new_rs', 1)
# 上面原来已有 with LOCK: 包裹 -> 会变成双 with，检查
s = s.replace('''                        with LOCK:
                            with LOCK:
                            _state(_sk)["router"] = _new_rs''',
              '''                        with LOCK:
                            _state(_sk)["router"] = _new_rs''')

old = '''                                    with LOCK:
                                        STATE.setdefault(_sk, {})["gate"] = {
                                            "sig": _sig_now, "need": g_need,
                                            "mode": ARGS.gate_mode}'''
new = '''                                    with LOCK:
                                        _state(_sk)["gate"] = {
                                            "sig": _sig_now, "need": g_need,
                                            "mode": ARGS.gate_mode}'''
assert old in s, "gate 缓存写入未匹配"
s = s.replace(old, new, 1)

# ── 4) check() 调用点：任何异常都 fail-open，绝不掐断请求 ──
old = '''                act, info = check(body)'''
new = '''                # fail-open：判断层自身出错必须放行，代理的 bug 不该断用户的请求
                try:
                    act, info = check(body)
                except Exception as _e:
                    act, info = "pass", None
                    log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                         "event": "check_error", "err": "%s: %s" % (type(_e).__name__, _e)})'''
assert old in s, "check 调用点未匹配"
s = s.replace(old, new, 1)

# ── 5) _relay 用 read1，避免 SSE 被凑满 4KB 才下发 ──
old = '''        while True:
            chunk = resp.read(4096)'''
new = '''        # 用 read1：拿到多少发多少。用 read(n) 会阻塞到凑满 n 字节，
        # 流式响应的首 token 会被扣住（TTFT 从毫秒级变成数秒）。
        reader = getattr(resp, "read1", None) or resp.read
        while True:
            chunk = reader(4096)'''
assert old in s, "_relay 读取循环未匹配"
s = s.replace(old, new, 1)

assert s != orig
io.open(P, "w", encoding="utf-8").write(s)
print("已改 5 处")
