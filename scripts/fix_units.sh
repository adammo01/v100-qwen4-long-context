#!/bin/bash
# V100-S23 unit 去漂移：两个 unit 各指自己的静态配置（幂等，可回滚）
set -euo pipefail

BK=/home/ubuntu/v100-backup-20261126
mkdir -p "$BK"

echo "===== 1. 备份现状 ====="
cp -a /etc/systemd/system/swift-iq3-serve.service "$BK"/ 2>/dev/null || true
cp -a /etc/systemd/system/swift-iq4-serve.service "$BK"/ 2>/dev/null || true
cp -a /home/ubuntu/bin/s23-1m-start.sh "$BK"/ 2>/dev/null || true
cp -a /home/ubuntu/bin/s23-iq4-start.sh "$BK"/ 2>/dev/null || true
cp -a /home/ubuntu/.newvis-pretest/runtime-serve.json "$BK"/ 2>/dev/null || true
cp -a /home/ubuntu/.newvis-pretest/base-config.json "$BK"/ 2>/dev/null || true
cp -a /home/ubuntu/.newvis-pretest/switch-serve.sh "$BK"/ 2>/dev/null || true
cp -a /home/ubuntu/AGENT-HANDOFF.md "$BK"/AGENT-HANDOFF.md.orig 2>/dev/null || true
ls -la "$BK"

echo "===== 2. 固化 IQ4 1M 静态配置 ====="
python3 - <<'PY'
import json, pathlib
src = pathlib.Path("/home/ubuntu/.newvis-pretest/runtime-serve.json")
d = json.loads(src.read_text(encoding="utf-8"))
if d.get("model_name") != "unsloth-ud-iq4_xs":
    raise SystemExit(f"ABORT: runtime-serve.json model_name={d.get('model_name')} 不是 IQ4，拒绝固化")
d["log"] = "/home/ubuntu/Strata/strata-unsloth-ud-iq4_xs-1m.log"
dst = pathlib.Path("/home/ubuntu/Strata/strata-unsloth-ud-iq4_xs-1m.json")
dst.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
a = d["args"]
print("IQ4_1M_WRITTEN:", dst)
print("  ctx=", a[a.index("--max-context") + 1],
      "spec=", a[a.index("--spec") + 1],
      "kv-resident=", a[a.index("--kv-resident") + 1],
      "rope=", a[a.index("--rope-scale") + 1])
PY

echo "===== 3. unit 各指自己的静态配置 ====="
python3 - <<'PY'
import re, pathlib
mapping = {
    "swift-iq3-serve.service": "/home/ubuntu/Strata/strata-swift-iq3_xxs.json",
    "swift-iq4-serve.service": "/home/ubuntu/Strata/strata-unsloth-ud-iq4_xs-1m.json",
}
for unit, cfg in mapping.items():
    src = pathlib.Path("/etc/systemd/system") / unit
    text = src.read_text(encoding="utf-8")
    if "--config" not in text:
        raise SystemExit(f"ABORT: {unit} 里没有 --config")
    new = re.sub(r"--config\s+\S+", f"--config {cfg}", text)
    (pathlib.Path("/tmp") / unit).write_text(new, encoding="utf-8")
    print("PATCHED", unit, "->", cfg)
PY

install -m 644 /tmp/swift-iq3-serve.service /etc/systemd/system/swift-iq3-serve.service
install -m 644 /tmp/swift-iq4-serve.service /etc/systemd/system/swift-iq4-serve.service
systemctl daemon-reload

echo "===== 4. 开机自启策略：IQ3 开、IQ4 关 ====="
systemctl enable swift-iq3-serve.service 2>&1 | tail -2
systemctl disable swift-iq4-serve.service 2>&1 | tail -2

echo "===== 5. 结果核对 ====="
grep -H "ExecStart" /etc/systemd/system/swift-iq3-serve.service /etc/systemd/system/swift-iq4-serve.service
for u in swift-iq3-serve swift-iq4-serve; do
  printf "%-20s %s/%s\n" "$u" "$(systemctl is-enabled $u 2>/dev/null)" "$(systemctl is-active $u 2>/dev/null)"
done
