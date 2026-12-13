#!/usr/bin/env bash
set -euo pipefail
state=/home/ubuntu/upgrade-1cat-20261210
py=/home/ubuntu/vllm-161-venv/bin/python
suite=/home/ubuntu/qwen4-longctx-qualification-20261205
seed=$($py -c 'import json; print(json.loads(open("/home/ubuntu/upgrade-1cat-20261210/baseline-8k.jsonl").readline())["args"]["seed"])')
cd "$state"
$py "$suite/qualify.py" --targets 8192 --seed "$seed" --concurrency 1 --warm --wait-ready 1200 --out "$state/candidate-8k.jsonl" > "$state/candidate-8k.log" 2>&1
$py "$state/benchmark.py" --out "$state/candidate.json" > "$state/candidate-bench.log" 2>&1
$py "$state/acceptance.py" > "$state/acceptance.log" 2>&1
$py -c 'from pathlib import Path; p=Path("/home/ubuntu/qwen4-longctx-qualification-20261205/check_native_vision.py"); s=p.read_text(); assert "images+[image]*2" in s; Path("native_vision_current_budget.py").write_text(s.replace("images+[image]*2", "images+[image]*3"))'
$py "$state/native_vision_current_budget.py" > "$state/native-vision.log" 2>&1
$py "$suite/check_admission_live.py" > "$state/admission.log" 2>&1
$py "$suite/qualify.py" --targets 260000 519000 --seed 2026121001 --concurrency 1 --warm --out "$state/candidate-long.jsonl" > "$state/candidate-long.log" 2>&1
$py "$suite/bench_mixed.py" --target 260000 --seed 2026121002 --out "$state/candidate-mixed.jsonl" > "$state/candidate-mixed.log" 2>&1
date -Is > "$state/QUALIFIED"
