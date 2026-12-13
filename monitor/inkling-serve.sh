#!/usr/bin/env bash
# Inkling 2 Mini (Uncensored) 启动脚本 —— V100-S23
#
# 用法:
#   ./inkling-serve.sh start      # 后台起 llama-server，监听 8090
#   ./inkling-serve.sh stop
#   ./inkling-serve.sh status
#   ./inkling-serve.sh test       # 冒烟测试
#   ./inkling-serve.sh logs       # 跟踪日志
#
# ⚠️ 与 ninfer-serve 互斥：两者都要占满 2×32GB 显存，必须先停 ninfer。
#    停之前请确认 ninfer 停得干净（Result=success 而不是 timeout）。
#
# 关键参数说明（都是实测踩过的坑，勿随意改）:
#   -c 8192 -np 2      每 slot 4096 ctx。ctx 再大（16384）compute buffer 要 20GB，
#                      装不下会退回单卡（19 tok/s → 6.4 tok/s）。
#   --reasoning-budget 128
#                      限制思考 token。不加时并发下思考能涨到 1400 token，
#                      把 max_tokens 吃光导致 content 为空。
#                      ⚠️ 不要加 --reasoning off：会让 chat template 失效，
#                      模型直接吐 <|message_model|> 内部标记。
#   --api-key          必填，无 key 返回 401。
set -uo pipefail

MODEL_DIR="$HOME/models/inkling"
BIN_DIR="$HOME/llama-b12776/llama-b12776"
MODEL="$MODEL_DIR/Inkling-2-Mini-Uncensored-AD-Q4_K.gguf"
MMPROJ="$MODEL_DIR/mmproj-Inkling-2-Mini-Uncensored-F16.gguf"
PORT="${INKLING_PORT:-8090}"
API_KEY="${INKLING_API_KEY:-inkling-v100-local}"
LOG="$MODEL_DIR/inkling-server.log"

NGL="${INKLING_NGL:-99}"
CTX="${INKLING_CTX:-8192}"
NP="${INKLING_NP:-2}"
THREADS="${INKLING_THREADS:-24}"
BUDGET="${INKLING_BUDGET:-128}"
SPLIT="${INKLING_SPLIT:-1,1}"

is_running() { pgrep -f "llama-server.*--port $PORT" > /dev/null 2>&1; }

precheck() {
  local bad=0
  [ -x "$BIN_DIR/llama-server" ] || { echo "缺少 $BIN_DIR/llama-server"; bad=1; }
  [ -f "$MODEL" ] || { echo "缺少模型 $MODEL"; bad=1; }
  [ -f "$MMPROJ" ] || { echo "缺少视觉投影 $MMPROJ"; bad=1; }
  # ninfer 占着显存会导致 cudaMalloc OOM
  if systemctl is-active --quiet ninfer-serve.service; then
    echo "⚠️  ninfer-serve 仍在运行，它占着 2×22GB 显存。"
    echo "    先执行: sudo systemctl stop ninfer-serve.service"
    bad=1
  fi
  return $bad
}

start() {
  if is_running; then echo "已在运行 (端口 $PORT)"; return 0; fi
  precheck || { echo "预检未通过"; return 1; }

  echo "启动中：port=$PORT ngL=$NGL ctx=$CTX slots=$NP budget=$BUDGET split=$SPLIT"
  nohup "$BIN_DIR/llama-server" \
    -m "$MODEL" \
    --mmproj "$MMPROJ" \
    --host 0.0.0.0 --port "$PORT" \
    -ngl "$NGL" -c "$CTX" -tb "$THREADS" \
    --split-mode layer --tensor-split "$SPLIT" -np "$NP" \
    --reasoning-budget "$BUDGET" --reasoning-format deepseek \
    --api-key "$API_KEY" \
    --alias inkling2-mini \
    > "$LOG" 2>&1 &

  for i in $(seq 1 60); do
    sleep 3
    if curl -s -m 2 "http://127.0.0.1:$PORT/health" | grep -q '"status"'; then
      echo "✅ 就绪：http://127.0.0.1:$PORT"
      echo "   API Key: $API_KEY"
      echo "   模型名 : inkling2-mini"
      if grep -q "failed to allocate" "$LOG" 2>/dev/null; then
        echo "⚠️  检测到显存分配失败，已退回单卡（速度会明显下降）。调小 ctx 或降低 slots。"
      fi
      return 0
    fi
    if ! is_running; then
      echo "❌ 启动失败，日志尾部："; tail -25 "$LOG"; return 1
    fi
  done
  echo "⚠️  180 秒未就绪，日志尾部："; tail -25 "$LOG"
  return 1
}

stop() {
  if is_running; then
    pkill -f "llama-server.*--port $PORT"
    for i in $(seq 1 20); do
      sleep 2
      is_running || { echo "已停止（等待 ${i}x2s）"; return 0; }
    done
    echo "⚠️  10 秒未退出，强制 kill"; pkill -9 -f "llama-server.*--port $PORT"
  else
    echo "未在运行"
  fi
}

status() {
  echo "--- 进程 ---"
  pgrep -af "llama-server.*--port $PORT" || echo "(未运行)"
  echo "--- 显存 ---"
  nvidia-smi --query-gpu=index,memory.used,memory.total --format=csv,noheader
  echo "--- 健康 ---"
  curl -s -m 3 "http://127.0.0.1:$PORT/health" || echo "(无响应)"
  echo
  echo "--- ninfer 状态 ---"
  systemctl is-active ninfer-serve.service 2>/dev/null || echo "(未知)"
}

test() {
  curl -s -m 180 "http://127.0.0.1:$PORT/v1/chat/completions" \
    -H "Authorization: Bearer $API_KEY" \
    -H "Content-Type: application/json" \
    -d '{"model":"inkling2-mini","messages":[{"role":"user","content":"用一句话说你是谁"}],"max_tokens":300}'
  echo
}

logs() { tail -f "$LOG"; }

case "${1:-start}" in
  start)  start ;;
  stop)   stop ;;
  status) status ;;
  test)   test ;;
  logs)   logs ;;
  *) echo "用法: $0 {start|stop|status|test|logs}"; exit 1 ;;
esac
