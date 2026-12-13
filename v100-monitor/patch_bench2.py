#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修 bench：① TTFT 只在首个有内容的 delta 记录；② summary 后主动关连接。"""
import io

P = "/home/ubuntu/v100-monitor/web.py"
s = io.open(P, encoding="utf-8").read()
orig = s

# ── 1) TTFT：只在真正有 token 时记录 ──
old = '''                    if t_first is None:
                        t_first = time.time()
                    if d.get("usage"):'''
new = '''                    if d.get("usage"):'''
assert old in s, "TTFT 前置段未匹配"
s = s.replace(old, new, 1)

old = '''                        if c:
                            parts.append(c)
                            n_delta += 1'''
new = '''                        if c:
                            parts.append(c)
                            n_delta += 1
                            # TTFT 只认第一个**有内容**的块：ninfer 会先发一个
                            # delta={"content":"","role":"assistant"} 的空帧，
                            # 若在它上面记时，TTFT 会谎报成 0.004s。
                            if t_first is None:
                                t_first = time.time()'''
assert old in s, "delta 段未匹配"
s = s.replace(old, new, 1)

# ── 2) summary 后关闭连接，否则 HTTP/1.1 keep-alive 会让客户端一直等 ──
old = '''              "speedup": speedup, "baseline_tok_s": base,
              "ok": len(ok), "n": n})
    except Exception:
        pass'''
new = '''              "speedup": speedup, "baseline_tok_s": base,
              "ok": len(ok), "n": n})
    except Exception:
        pass
    finally:
        try:
            handler.close_connection = True
        except Exception:
            pass'''
assert old in s, "summary 段未匹配"
s = s.replace(old, new, 1)

assert s != orig
io.open(P, "w", encoding="utf-8").write(s)
print("已修 2 处：TTFT 记点 / summary 后关连接")
