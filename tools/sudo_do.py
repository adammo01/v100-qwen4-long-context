#!/usr/bin/env python3
"""用主机侧固化凭据执行需要 root 的操作。密码不出现在命令行/输出里。

用法：sudo_do.py <要执行的 shell 命令...>
"""
import re, subprocess, sys, os

SRC = os.path.expanduser("~/bin/s23-kill.sh")

def get_pass():
    with open(SRC, "r", encoding="utf-8", errors="replace") as f:
        s = f.read()
    m = re.search(r"^\s*export\s+SUDO_PASS=(.+)$", s, re.M)
    if not m:
        return None
    v = m.group(1).strip()
    # 去掉成对的引号（单/双）
    for q in ('"', "'"):
        if len(v) >= 2 and v[0] == q and v[-1] == q:
            v = v[1:-1]
    return v

def main():
    if len(sys.argv) < 2:
        print("usage: sudo_do.py <command>")
        return 2
    cmd = " ".join(sys.argv[1:])
    pw = get_pass()
    if not pw:
        print("NO_CREDENTIAL")
        return 3
    p = subprocess.run(["sudo", "-S", "-p", "", "bash", "-c", cmd],
                       input=pw + "\n", text=True,
                       capture_output=True)
    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()
    if out:
        print(out)
    if p.returncode != 0:
        print("RC=%d %s" % (p.returncode, err[:300]))
    else:
        print("OK")
    return p.returncode

if __name__ == "__main__":
    sys.exit(main())
