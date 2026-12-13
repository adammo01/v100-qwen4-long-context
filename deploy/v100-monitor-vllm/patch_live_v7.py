# -*- coding: utf-8 -*-
"""prefill 期间输出速度必须是 0：此时 KV 增速吃掉的是 prompt token，没有输出。"""
import io, shutil, sys, time

P = "/home/ubuntu/v100-monitor/agent.py"
OLD = """    elif _r and (now - _r[0] < 120.0):
        dec = _r[1]"""
NEW = """    elif pre > 0:
        dec = 0.0          # 正在 prefill：token 进的是 prompt，没有输出
    elif _r and (now - _r[0] < 120.0):
        dec = _r[1]"""

def main():
    src = io.open(P, encoding="utf-8").read()
    if OLD not in src:
        print("MISS")
        return 2
    shutil.copyfile(P, P + ".bak-live7-" + time.strftime("%Y%m%d-%H%M%S"))
    io.open(P, "w", encoding="utf-8", newline="").write(src.replace(OLD, NEW, 1))
    print("patched")
    return 0

if __name__ == "__main__":
    sys.exit(main())
