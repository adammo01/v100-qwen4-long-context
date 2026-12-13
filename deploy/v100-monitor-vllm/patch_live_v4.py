# -*- coding: utf-8 -*-
"""首帧守卫：监控重启后 prev=None，prevm 为空字典会把「累计值」当成增量，
导致最近完成请求/解码速率在首帧被灌入整段历史。"""
import io
import shutil
import sys
import time

P = "/home/ubuntu/v100-monitor/agent.py"

OLD_FRAME = '''    _frame = {k: m.get("vllm:" + k, 0.0) - prevm.get("vllm:" + k, 0.0) for k in _AK}
    acc.append((now, _frame))'''
NEW_FRAME = '''    if prev is None:      # 首帧只有基线，差分会把累计值当增量灌进窗口
        _frame = {k: 0.0 for k in _AK}
    else:
        _frame = {k: m.get("vllm:" + k, 0.0) - prevm.get("vllm:" + k, 0.0) for k in _AK}
    acc.append((now, _frame))'''

OLD_RATIO = '''    d_gen_sum = m.get("vllm:request_generation_tokens_sum", 0.0) - prevm.get(
        "vllm:request_generation_tokens_sum", 0.0
    )
    d_dec_s = m.get("vllm:request_decode_time_seconds_sum", 0.0) - prevm.get(
        "vllm:request_decode_time_seconds_sum", 0.0
    )'''
NEW_RATIO = '''    if prev is None:
        d_gen_sum = d_dec_s = 0.0
    else:
        d_gen_sum = m.get("vllm:request_generation_tokens_sum", 0.0) - prevm.get(
            "vllm:request_generation_tokens_sum", 0.0
        )
        d_dec_s = m.get("vllm:request_decode_time_seconds_sum", 0.0) - prevm.get(
            "vllm:request_decode_time_seconds_sum", 0.0
        )'''


def main():
    src = io.open(P, encoding="utf-8").read()
    bak = P + ".bak-live4-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copyfile(P, bak)
    miss = []
    for old, new in ((OLD_FRAME, NEW_FRAME), (OLD_RATIO, NEW_RATIO)):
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
    print("first-frame guards:", src.count("if prev is None"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
