# -*- coding: utf-8 -*-
"""两处文案：页脚数据源、口径说明（decode 已改为完成请求的解码速率）。"""
import io
import shutil
import sys
import time

P = "/home/ubuntu/v100-monitor/index.html"

PAIRS = [
    ("数据源 <b>nvidia-smi + /proc + ninfer 日志</b> · 1 Hz",
     "数据源 <b>nvidia-smi + /proc + vLLM /metrics</b> · 1 Hz"),
    ("口径 KV 增速 = prefill · 5s 窗口 = decode",
     "口径 KV增速=prefill · 完成请求解码速率=decode"),
]


def main():
    src = io.open(P, encoding="utf-8").read()
    shutil.copyfile(P, P + ".bak-text-" + time.strftime("%Y%m%d-%H%M%S"))
    miss = []
    for old, new in PAIRS:
        if old not in src:
            miss.append(old[:50])
            continue
        src = src.replace(old, new, 1)
    if miss:
        print("MISS:", miss)
        return 2
    io.open(P, "w", encoding="utf-8", newline="").write(src)
    print("text patched")
    return 0


if __name__ == "__main__":
    sys.exit(main())
