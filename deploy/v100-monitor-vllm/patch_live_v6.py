# -*- coding: utf-8 -*-
"""prefill 判定下限从 600 提到 2000：decode 期间每 ~1-2s 也会分配一个 2048 block，
换算成 1400-2000 tok/s 的假 prefill，实测出现过 468 的读数。"""
import io, shutil, sys, time

P = "/home/ubuntu/v100-monitor/agent.py"
OLD = "            floor = max(600.0, 1.5 * dec)"
NEW = "            floor = max(2000.0, 2.0 * dec)   # decode 的块级抖动最高约 1.5k，必须压掉"

def main():
    src = io.open(P, encoding="utf-8").read()
    if OLD not in src:
        print("MISS")
        return 2
    shutil.copyfile(P, P + ".bak-live6-" + time.strftime("%Y%m%d-%H%M%S"))
    io.open(P, "w", encoding="utf-8", newline="").write(src.replace(OLD, NEW, 1))
    print("patched")
    return 0

if __name__ == "__main__":
    sys.exit(main())
