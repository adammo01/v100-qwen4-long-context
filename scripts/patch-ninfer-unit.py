#!/usr/bin/env python3
# 修改 ninfer-serve.service：加入 5 个参数（采样抑制 + 队列 + 请求日志）
# 只在原文件基础上插入，不改动任何既有参数
import sys

P = "/etc/systemd/system/ninfer-serve.service"
s = open(P).read()
orig = s

# ── 1) 采样参数：presence 从默认 1.50 降到 0.5，加 frequency-penalty 0.2
if "--presence-penalty" not in s:
    s = s.replace(
        "  --log-stats-interval-ms 1000",
        "  --presence-penalty 0.5 --frequency-penalty 0.2 \\\n  --log-stats-interval-ms 1000",
        1,
    )

# ── 2) 队列参数：显式设 pending 上限与超时（原未设，长请求 503）
if "--max-pending-requests" not in s:
    s = s.replace(
        "  --max-concurrency 2 --default-max-tokens 65536 --no-thinking",
        "  --max-concurrency 2 --max-pending-requests 32 --pending-timeout-ms 600000 \\\n"
        "  --default-max-tokens 65536 --no-thinking",
        1,
    )

# ── 3) 请求日志：可回放每轮完整 prompt
if "--request-log-jsonl" not in s:
    s = s.replace(
        "  --log-stats-interval-ms 1000",
        "  --request-log-jsonl /home/ubuntu/ninfer/logs/requests.jsonl \\\n"
        "  --log-stats-interval-ms 1000",
        1,
    )

if s == orig:
    print("NO_CHANGE（参数可能已存在）")
    sys.exit(1)

open(P, "w").write(s)

print("=== 修改后全文 ===")
print(s)