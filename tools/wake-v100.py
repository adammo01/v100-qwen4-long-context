#!/usr/bin/env python3
"""远程唤醒 v100-s23（WOL magic packet）。

2026-11-28 关机前已确认网卡 `Supports Wake-on: pumbg`，并临时设为 `wol g`。
注意：Ubuntu 重启后该设置会回到 `d`，届时需要重新执行：
    sudo ethtool -s enp5s0 wol g
若要从断电状态可靠唤醒，建议在 NetworkManager 连接里固化：
    nmcli connection modify "<连接名>" 802-3-ethernet.wake-on-lan magic

用法：
    python tools/wake-v100.py            # 广播到 192.168.1.255
    python tools/wake-v100.py 192.168.1.53   # 也可指定目标 IP（部分交换机支持单播唤醒）
"""
import socket
import sys
import time

MAC = "00:e0:4c:9b:62:3e"
BROADCAST = "192.168.1.255"
PORTS = (9, 7)


def magic(mac: str) -> bytes:
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    if len(raw) != 6:
        raise ValueError("MAC 地址格式不对: %s" % mac)
    return b"\xff" * 6 + raw * 16


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else BROADCAST
    pkt = magic(MAC)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    for port in PORTS:
        for _ in range(3):
            s.sendto(pkt, (target, port))
            time.sleep(0.15)
    s.close()
    print("已向 %s 发送 magic packet（MAC %s，端口 %s）" % (target, MAC, "/".join(map(str, PORTS))))
    print("开机约需 40-60 秒；可用 `ping 192.168.1.53` 观察，起来后再 `ssh ubuntu@192.168.1.53`")


if __name__ == "__main__":
    main()
