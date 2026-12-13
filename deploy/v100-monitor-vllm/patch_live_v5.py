# -*- coding: utf-8 -*-
"""修空闲矛盾：活跃=0 时仍显示上一次 decode 速率，而 phase 写「空闲」。
规则改为：无活跃请求且距上次完成 >2s → decode 归零。"""
import io
import shutil
import sys
import time

P = "/home/ubuntu/v100-monitor/agent.py"

OLD_AT = '''_vllm_ratio = {}    # port -> (ts, tok/s)：最近一次完成请求的真实解码速率'''
NEW_AT = '''_vllm_ratio = {}    # port -> (ts, tok/s)：最近一次完成请求的真实解码速率
_vllm_done_at = {}  # port -> ts：最近一次有请求完成的时刻（判空闲用）'''

OLD_SET = '''    if d_gen_sum > 0 and d_dec_s > 0:
        _vllm_ratio[port] = (now, d_gen_sum / d_dec_s)'''
NEW_SET = '''    if d_gen_sum > 0:
        _vllm_done_at[port] = now
    if d_gen_sum > 0 and d_dec_s > 0:
        _vllm_ratio[port] = (now, d_gen_sum / d_dec_s)'''

OLD_USE = '''    _r = _vllm_ratio.get(port)
    _running = int(m.get("vllm:num_requests_running", 0.0))
    if _r and (now - _r[0] < 120.0) and (_running > 0 or win > 0):
        dec = _r[1]'''
NEW_USE = '''    _r = _vllm_ratio.get(port)
    _running = int(m.get("vllm:num_requests_running", 0.0))
    _fresh = (now - _vllm_done_at.get(port, 0.0)) < 2.0
    if _running == 0 and not _fresh:
        dec = 0.0          # 空闲就必须归零，否则数字与「空闲」文案自相矛盾
    elif _r and (now - _r[0] < 120.0):
        dec = _r[1]'''

OLD_FAIL = '''    m = vllm_scrape(port)
    if m is None:
        _vllm_prev.pop(port, None)
        _vllm_hist.pop(port, None)
        _vllm_ema.pop(port, None)
        return None'''
NEW_FAIL = '''    m = vllm_scrape(port)
    if m is None:
        _vllm_prev.pop(port, None)
        _vllm_hist.pop(port, None)
        _vllm_ema.pop(port, None)
        _vllm_acc.pop(port, None)
        _vllm_ratio.pop(port, None)
        _vllm_done_at.pop(port, None)
        return None'''


def main():
    src = io.open(P, encoding="utf-8").read()
    bak = P + ".bak-live5-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copyfile(P, bak)
    miss = []
    for old, new in ((OLD_AT, NEW_AT), (OLD_SET, NEW_SET), (OLD_USE, NEW_USE), (OLD_FAIL, NEW_FAIL)):
        if old not in src:
            miss.append(old.strip().splitlines()[0][:70])
            continue
        src = src.replace(old, new, 1)
    if miss:
        print("MISS:")
        for m in miss:
            print("   ", m)
        return 2
    io.open(P, "w", encoding="utf-8", newline="").write(src)
    print("patched agent.py backup=%s" % bak)
    print("contains _vllm_done_at", "_vllm_done_at" in src)
    return 0


if __name__ == "__main__":
    sys.exit(main())
