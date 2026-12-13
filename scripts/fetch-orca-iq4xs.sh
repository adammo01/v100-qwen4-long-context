#!/usr/bin/env bash
# 下载 Qwen3.8-Flash-Next-Uncensored 的 IQ4_XS（98.42 GB，单文件）到 V100-S23
#
# 来源：mradermacher/Qwen3.8-Flash-Next-Uncensored-GGUF
#   - base_model: orcarouter/Qwen3.8-Flash-Next-Uncensored（abliterated，149 个 residual 张量）
#   - quantized_by: mradermacher（HF 官方社区量化镜像）
#   - gated: False → 匿名可下载，不需要 HF token
#   - 单文件（不分片），免去 PLE 表分片定位
#
# 用法（在服务器上跑）：
#   bash fetch-orca-iq4xs.sh
#
# 实测：服务器经本机代理 9.3 MB/s → 98.42 GB 约 3 小时
set -euo pipefail

REPO="mradermacher/Qwen3.8-Flash-Next-Uncensored-GGUF"
FILE="Qwen3.8-Flash-Next-Uncensored.IQ4_XS.gguf"
DEST="${DEST:-/home/ubuntu/models/orca-iq4_xs}"
VENV_PY="/home/ubuntu/Strata/.venv/bin/python3"

export https_proxy="${https_proxy:-http://192.168.1.3:10808}"
export http_proxy="${http_proxy:-http://192.168.1.3:10808}"
export HF_HUB_ENABLE_HF_TRANSFER="0"
# 🔴 关键：禁用 xet。xet 客户端默认 64 并发，单条代理隧道（V2Ray）扛不住，
# 实测带宽从 9.3MB/s 掉到 2MB/s 并卡死在 futex_wait_queue。经典 HTTP 单流才稳。
export HF_HUB_DISABLE_XET=1

mkdir -p "$DEST"
TARGET="$DEST/$FILE"

echo "[1/3] 下载 $FILE (98.42 GB) -> $DEST"
# 🔴 用 aria2c 而不是 hf_hub：
#   - hf_hub 的 xet 客户端默认 64 并发，单条代理隧道扛不住，实测带宽掉到 2MB/s 并卡死；
#     禁用 xet 后 hf_hub 直接拒绝下载超大文件（"too large to be downloaded using the regular method"）
#   - aria2c 8 连接走 CDN 直链，实测 73 MiB/s，ETA 20 分钟
if [[ -f "$TARGET" && -f "$TARGET.aria2" ]]; then
  echo "     发现 .aria2 控制文件，续传"
  RESUME_ARGS=(--continue=true)
elif [[ -f "$TARGET" ]]; then
  echo "     目标已存在且完整，跳过下载"
  RESUME_ARGS=()
else
  RESUME_ARGS=()
fi

if [[ ${#RESUME_ARGS[@]} -gt 0 || ! -f "$TARGET" ]]; then
  aria2c -x 8 -s 8 -k 16M     --file-allocation=none     --auto-file-renaming=false --allow-overwrite=true     --console-log-level=notice --summary-interval=60     -d "$DEST" -o "$FILE"     "https://huggingface.co/mradermacher/Qwen3.8-Flash-Next-Uncensored-GGUF/resolve/main/$FILE"
fi

echo "[2/3] 校验"
ls -la "$TARGET"
EXPECT=98421788672
ACTUAL=$(stat -c %s "$TARGET")
if [[ "$ACTUAL" != "$EXPECT" ]]; then
  echo "WARN: 大小与 HF 列表 ($EXPECT) 不符，实际 $ACTUAL" >&2
else
  echo "   大小与 HF 列表一致"
fi

echo "[3/3] 用 gguf-py 扫描 tensor，定位 PLE 表"
"$VENV_PY" - "$TARGET" <<'PYEOF'
import sys
sys.path.insert(0, "/home/ubuntu/Strata/third_party/llama.cpp/gguf-py")
import gguf

path = sys.argv[1]
r = gguf.GGUFReader(path)
print(f"tensors={len(r.tensors)} kv={len(r.fields)}")

def sval(k):
    if k not in r.fields:
        return None
    f = r.fields[k]
    try:
        parts = f.parts
        return bytes(parts[-1]).decode("utf-8", "replace") if parts else None
    except Exception:
        return None

for k in ("general.architecture", "general.name", "general.file_type"):
    print(f"  {k} = {sval(k)}")

hits = []
for t in r.tensors:
    n = t.name
    if "per_layer_token_embd" in n or n in ("token_embd.weight", "output.weight"):
        hits.append((n, list(t.shape), t.tensor_type))
print("--- 关键 tensor ---")
for n, sh, tt in hits:
    print(f"  {n} dims={sh} type={tt}")
print("PLE 表存在:", any("per_layer_token_embd" in n for n, _, _ in hits))
PYEOF

echo "DONE"
