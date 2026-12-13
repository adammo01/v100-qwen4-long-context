#!/usr/bin/env python3
"""按 MAC 找 V100 当前 IP（DHCP，IP 会变，禁止写死）。

用法：
    python tools/find-v100.py                 # 默认找 00:e0:4c:9b:62:3e
    python tools/find-v100.py --mac xx:xx:..  # 指定 MAC
    python tools/find-v100.py --subnet 192.168.1

原理：并发 ping 全段刷新 ARP 表 → 按 MAC 反查 IP → 验证 22 端口。
退出码：0=找到，1=未找到。
"""
import argparse
import concurrent.futures
import re
import socket
import subprocess
import sys

DEFAULT_MAC = "00:e0:4c:9b:62:3e"
DEFAULT_SUBNET = "192.168.1"


def ping(ip: str) -> None:
    subprocess.run(
        ["ping", "-n", "1", "-w", "150", ip],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def arp_lines() -> list[str]:
    out = subprocess.run(["arp", "-a"], capture_output=True)
    return out.stdout.decode("utf-8", "replace").splitlines()


def port_open(ip: str, port: int = 22, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mac", default=DEFAULT_MAC)
    ap.add_argument("--subnet", default=DEFAULT_SUBNET)
    ap.add_argument("--port", type=int, default=22, help="要验证的服务端口（默认 22）")
    ap.add_argument("--extra-ports", default="", help="附加探测端口，逗号分隔，如 24,80")
    args = ap.parse_args()

    mac = args.mac.replace(":", "-").lower()
    ips = [f"{args.subnet}.{i}" for i in range(1, 255)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        list(ex.map(ping, ips))

    hits: list[str] = []
    for line in arp_lines():
        if mac in line.lower():
            m = re.search(r"(\d+\.\d+\.\d+\.\d+)", line)
            if m and m.group(1) not in hits:
                hits.append(m.group(1))

    if not hits:
        print("NOT_FOUND (MAC %s 不在 %s.0/24 的 ARP 表里)" % (args.mac, args.subnet))
        return 1

    # ARP 命中不等于在线：ARP 可能是缓存残留。必须验端口 / 可达性。
    extras = [int(x) for x in args.extra_ports.split(",") if x.strip().isdigit()]
    healthy = 0
    for ip in hits:
        open_port = args.port if port_open(ip, args.port) else None
        if open_port:
            print("FOUND %s  (端口 %d 开放)" % (ip, open_port))
            healthy += 1
        else:
            alive = subprocess.run(
                ["ping", "-n", "1", "-w", "600", ip],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ).returncode == 0
            if alive:
                print("FOUND %s  (在线，但端口 %d 关闭)" % (ip, args.port))
            else:
                print("STALE %s  (ARP 缓存残留，机器当前不在线)" % ip)
        for ep in extras:
            print("  端口 %d: %s" % (ep, "开放" if port_open(ip, ep) else "关闭"))
    return 0 if healthy else 2


if __name__ == "__main__":
    sys.exit(main())
