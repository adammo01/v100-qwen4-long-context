#!/bin/bash
# 迭代补齐 vllm CLI 的导入期依赖：抓 ModuleNotFoundError 的模块名 → 映射成 pip 包名 → 装
PIP=/home/ubuntu/vllm-venv/bin/pip
VLLM=/home/ubuntu/vllm-venv/bin/vllm
MIRROR="https://mirrors.aliyun.com/pypi/simple/"
cd /home/ubuntu || exit 1
for i in $(seq 1 15); do
  OUT=$("$VLLM" serve --help 2>&1)
  if echo "$OUT" | grep -q "usage: vllm serve"; then
    echo "OK_AT_ROUND_$i"
    exit 0
  fi
  MOD=$(echo "$OUT" | grep -oP "No module named '\K[^']+" | head -1)
  if [ -z "$MOD" ]; then
    echo "=== 非缺模块错误（第 $i 轮），停止 ==="
    echo "$OUT" | tail -25
    exit 1
  fi
  case "$MOD" in
    vllm*|torch*|transformers*)
      echo "=== 缺 $MOD 但属于核心包，停止（不该出现）==="
      echo "$OUT" | tail -15
      exit 1
      ;;
  esac
  PKG=${MOD//_/-}
  PKG=${PKG%%.*}
  echo "--- round $i: 缺 $MOD → pip install $PKG ---"
  "$PIP" install --no-cache-dir -q --timeout 60 --retries 5 -i "$MIRROR" --trusted-host mirrors.aliyun.com "$PKG" 2>&1 | tail -3
done
echo "=== 15 轮仍未就绪 ==="
"$VLLM" serve --help 2>&1 | tail -20
exit 2
