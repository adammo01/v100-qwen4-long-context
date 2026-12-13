#!/bin/bash
# 核对 serve unit 的「名字」与「实际配置的模型」是否一致。
# 防的是这一类复发：unit 名 swift-iq4-serve，--config 却指向 IQ3 配置文件。
#
# 2026-11-26 改动：IQ3 模型已删除，swift-iq3-serve.service 已随之移除。
#   原版把「unit 不存在」当 SKIP 放行（exit 0），等于用假绿掩盖了「服务单元已被删」；
#   现改为 FAIL —— unit 缺失本身就是待处理的状态，不能算「全部一致」。
#
# 只读，不改任何东西。退出码：0 全部一致 / 1 有错配或缺失。
set -uo pipefail

python3 - <<'PY'
import json
import pathlib
import re
import sys

UNIT_DIR = pathlib.Path("/etc/systemd/system")
# 期望存在的 serve unit（IQ3 已于 2026-11-26 随模型删除而移除）
PAIRS = [
    ("swift-iq4-serve.service", "iq4"),
]

bad = 0
print(f"{'unit':<26} {'enabled/active':<18} {'期望':<6} {'model_name':<24} {'ctx':<9} 判定")
print("-" * 110)

for unit_name, expect in PAIRS:
    p = UNIT_DIR / unit_name
    if not p.is_file():
        print(f"{unit_name:<26} {'-':<18} {expect:<6} {'<unit 不存在>':<24} {'-':<9} FAIL")
        bad += 1
        continue

    text = p.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"--config\s+(\S+)", text)
    if not m:
        print(f"{unit_name:<26} {'-':<18} {expect:<6} {'<ExecStart 无 --config>':<24} {'-':<9} FAIL")
        bad += 1
        continue

    cfg_path = m.group(1)
    if not pathlib.Path(cfg_path).is_file():
        print(f"{unit_name:<26} {'-':<18} {expect:<6} {'<配置文件不存在>':<24} {'-':<9} FAIL")
        bad += 1
        continue

    try:
        d = json.loads(pathlib.Path(cfg_path).read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"{unit_name:<26} {'-':<18} {expect:<6} {'<配置读不出>':<24} {'-':<9} FAIL {exc}")
        bad += 1
        continue

    model = str(d.get("model_name", "?"))
    args = d.get("args") or []
    ctx = args[args.index("--max-context") + 1] if "--max-context" in args else "?"

    ok = expect in model.lower()
    print(f"{unit_name:<26} {'(见 systemctl)':<18} {expect:<6} {model:<24} {ctx:<9} {'OK' if ok else 'MISMATCH'}")
    if not ok:
        bad += 1

# 已删除的 unit 不应再出现
for gone in ("swift-iq3-serve.service",):
    if (UNIT_DIR / gone).is_file():
        print(f"{gone:<26} {'-':<18} {'-':<6} {'<模型已删，unit 应移除>':<24} {'-':<9} FAIL")
        bad += 1

print()
if bad:
    print(f"结果：{bad} 处异常 —— unit 与实际模型不一致，或该清理的 unit 还在。")
    sys.exit(1)
print("结果：全部一致。")
PY
