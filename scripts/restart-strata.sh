#!/usr/bin/env bash
# 重启 Strata，参数完全由 spec json 控制（避免 shell 引号地狱与参数错位）
#
# spec json 字段：
#   ctx            : --max-context
#   kvres          : --kv-resident（0/空 = 不传）
#   spec           : --spec
#   suffix         : --suffix-draft（空 = 不传）
#   batch          : --batch N（空 = 不传）
#   batch_mtp      : 1 = 加 --batch-mtp
#   peer           : 1 = 用 --peer-device 1（与 layer-split 互斥）
#   layer_split    : auto / 具体层号（如 24）/ false = 不传
#   mtp_hnorm      : pooled | stream（空 = 不传）
#   spec_min_p     : 0.5 / 0.8
#   host_core      : first | last
#   prefill        : auto | 512
#   short_read     : 32（0 = 不传）
#   vram_reserve   : --vram-reserve-mib
#   remote_opt     : 1 = 加 --remote-expert-opt
#   flags          : 无值开关数组（如 ["--kv-grow"]）
#   env            : 额外环境变量（JSON 对象）
#   engine         : 引擎路径（默认 0.1.59）
#
# 用法: restart-strata.sh <tag> <spec.json>
set -uo pipefail
CFG=/home/ubuntu/Strata/strata-orca-iq4_xs.json
TAG="$1"; SPECFILE="$2"
LOG=/home/ubuntu/logs/serve-$TAG.log

ulimit -l unlimited 2>/dev/null || true

pkill -f "serve.server --engine strata" 2>/dev/null
for i in $(seq 1 25); do ss -lnt 2>/dev/null | grep -q ":8080" || break; sleep 1; done
sleep 3

python3 - "$CFG" "$SPECFILE" <<'PY'
import json, sys

cfg_path, spec_path = sys.argv[1], sys.argv[2]
spec = json.load(open(spec_path))
d = json.load(open(cfg_path))
d["exe"] = spec.get("engine", "/home/ubuntu/Strata/engine-cuda12/strata")

REBUILD = {
    "--max-context", "--kv-resident", "--spec", "--suffix-draft", "--batch",
    "--peer-device", "--layer-split", "--pcie-frac", "--spec-min-p",
    "--prefill", "--mtp-hnorm", "--host-core", "--short-read",
    "--vram-reserve-mib", "--remote-expert-opt",
}
NO_VALUE = {"--kv-grow", "--batch-mtp", "--remote-expert-opt"}

KNOWN_VALUE_FLAGS = {
    "--max-context","--kv-resident","--spec","--suffix-draft","--batch",
    "--peer-device","--layer-split","--pcie-frac","--spec-min-p","--prefill",
    "--mtp-hnorm","--host-core","--short-read","--vram-reserve-mib",
    "--pack","--native","--ple-gguf","--expert-profile","--expert-cache",
    "--mtp","--mtp-draft-vocab","--kv","--rope-scale","--conversation-cache-mib",
    "--model","--api-key","--host","--port","--tokenizer","--log","--cuda",
}

# 1) 移除需要重建的开关（连同值）
clean, i, args = [], 0, d["args"]
while i < len(args):
    a = args[i]
    if a in REBUILD:
        i += 2
        continue
    clean.append(a)
    i += 1

# 2) 清理孤儿值（无值开关后面挂着一个不属于它的 token）
fixed, i = [], 0
while i < len(clean):
    a = clean[i]
    fixed.append(a)
    nxt = clean[i + 1] if i + 1 < len(clean) else None
    if a in NO_VALUE and nxt is not None and nxt not in KNOWN_VALUE_FLAGS and not str(nxt).startswith("--"):
        print("FIX-ORPHAN: 移除", a, "后面错位的值", nxt)
        i += 2
        continue
    i += 1

def put(out, flag, value):
    if flag in out:
        j = len(out) - 1 - out[::-1].index(flag)
        del out[j:j + 2]
    out.append(flag)
    if value is not None:
        out.append(str(value))

out = list(fixed)

if spec.get("ctx"):
    put(out, "--max-context", spec["ctx"])
if spec.get("kvres"):
    put(out, "--kv-resident", spec["kvres"])
put(out, "--spec", spec.get("spec", "2"))
if spec.get("suffix"):
    put(out, "--suffix-draft", spec["suffix"])
if spec.get("spec_min_p"):
    put(out, "--spec-min-p", spec["spec_min_p"])
if spec.get("prefill"):
    put(out, "--prefill", spec["prefill"])
if spec.get("mtp_hnorm"):
    put(out, "--mtp-hnorm", spec["mtp_hnorm"])
if spec.get("host_core"):
    put(out, "--host-core", spec["host_core"])
if spec.get("short_read"):
    put(out, "--short-read", spec["short_read"])
if spec.get("vram_reserve"):
    put(out, "--vram-reserve-mib", spec["vram_reserve"])
if spec.get("batch"):
    put(out, "--batch", spec["batch"])
if spec.get("batch_mtp") and "--batch-mtp" not in out:
    out.append("--batch-mtp")
if spec.get("remote_opt") and "--remote-expert-opt" not in out:
    out.append("--remote-expert-opt")
if spec.get("peer"):
    put(out, "--peer-device", 1)
elif spec.get("layer_split") is not False:
    put(out, "--layer-split", spec.get("layer_split") or "auto")

for f in spec.get("flags", []):
    if f not in out:
        out.append(f)

d["args"] = out
json.dump(d, open(cfg_path, "w"), ensure_ascii=False, indent=2)
print("ARGS:", " ".join(out))
PY

export STRATA_EXPERIMENTAL_SM60=1 STRATA_SM70_TABLE=1 STRATA_CPU_IQ_ALL_EXACT1=1
export CUDA_VISIBLE_DEVICES=0,1
export PATH="/usr/local/cuda-12.9/bin:$PATH"
export LD_LIBRARY_PATH="/usr/local/cuda-12.9/lib64:${LD_LIBRARY_PATH:-}"

# spec 里额外指定的环境变量
if [[ -f "$SPECFILE" ]]; then
  python3 -c "
import json
s = json.load(open('$SPECFILE'))
for k, v in (s.get('env') or {}).items():
    print(f'{k}={v}')
" | while IFS= read -r line; do
    [[ -n "$line" ]] && export "$line"
  done
fi

cd /home/ubuntu/Strata
nohup /home/ubuntu/Strata/.venv/bin/python3 -m serve.server --engine strata --config "$CFG" --port 8080 > "$LOG" 2>&1 &
echo "PID=$! LOG=$LOG"
