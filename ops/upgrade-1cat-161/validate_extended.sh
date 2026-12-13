#!/usr/bin/env bash
set -euo pipefail
state=/home/ubuntu/upgrade-1cat-20261210
py=/home/ubuntu/vllm-161-venv/bin/python
suite=/home/ubuntu/qwen4-longctx-qualification-20261205
cd "$state"
deadline=$((SECONDS + 900))
until test -f "$state/QUALIFIED"; do
    test ! -f "$state/ROLLED_BACK"
    if (( SECONDS > deadline )); then
        echo 'Main qualification did not complete within 15 minutes' >&2
        exit 1
    fi
    sleep 2
done
$py "$state/benchmark.py" --context-target 519000 --high-only --single-only --repeats 1 --out "$state/candidate-long-high.json" > "$state/candidate-long-high.log" 2>&1
$py "$suite/qualify.py" --targets 260000 --seed 2026121003 --concurrency 2 --out "$state/candidate-independent.jsonl" > "$state/candidate-independent.log" 2>&1
date -Is > "$state/EXTENDED_QUALIFIED"
