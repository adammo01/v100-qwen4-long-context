#!/usr/bin/env python3
"""一次性：用密码登入 V100，安装 WorkBuddy 公钥，并抓取系统概况。
密码从环境变量 V100PW 读取，不落盘、不打印。
"""
import os
import sys

import paramiko

HOST = "192.168.1.83"
USER = "ubuntu"
PUBKEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJMK+ioN9B3r4kAniGP2Vo5My/PHOgu9zJzJkBSAUqur workbuddy@SK-20260105YZNU"

pw = os.environ.get("V100PW", "")
if not pw:
    print("NO_PASSWORD_ENV")
    sys.exit(3)

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect(HOST, username=USER, password=pw, timeout=15, allow_agent=False, look_for_keys=False)

install_cmd = (
    "mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
    "touch ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys && "
    f"grep -qF '{PUBKEY}' ~/.ssh/authorized_keys || echo '{PUBKEY}' >> ~/.ssh/authorized_keys; "
    "echo KEY_INSTALLED"
)
stdin, stdout, stderr = cli.exec_command(install_cmd, timeout=20)
print(stdout.read().decode(errors="replace").strip())
err = stderr.read().decode(errors="replace").strip()
if err:
    print("STDERR:", err[:400])

info_cmd = (
    "echo '== hostname =='; hostname; "
    "echo '== os =='; grep -E 'PRETTY_NAME|VERSION_ID' /etc/os-release; "
    "echo '== kernel =='; uname -r; "
    "echo '== whoami =='; whoami; id; "
    "echo '== disks =='; lsblk -o NAME,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINT; "
    "echo '== ip =='; ip -br addr | grep -v ' lo '; "
    "echo '== home =='; ls -la ~ | head -15; "
    "echo '== gpu =='; command -v nvidia-smi >/dev/null && nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader || echo 'nvidia-smi: NOT INSTALLED'"
)
stdin, stdout, stderr = cli.exec_command(info_cmd, timeout=40)
print(stdout.read().decode(errors="replace"))
err = stderr.read().decode(errors="replace").strip()
if err:
    print("STDERR:", err[:400])

cli.close()
