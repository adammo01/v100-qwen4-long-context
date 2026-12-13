"""验证 8770 压测页已切到 vLLM：start 帧的引擎信息 + done 帧的速度是否真实。"""
import json, urllib.request

URL = "http://127.0.0.1:8770/api/bench/stream?n=8&ctx=short&out=300&mode=count"

req = urllib.request.Request(URL)
start = None
dones = []
summary = None

with urllib.request.urlopen(req, timeout=900) as r:
    buf = b""
    while True:
        chunk = r.read(4096)
        if not chunk:
            break
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            try:
                d = json.loads(line[5:].strip())
            except Exception:
                continue
            k = d.get("kind")
            if k == "start":
                start = d
            elif k == "done":
                dones.append(d)
            elif k == "summary":
                summary = d

print("=" * 80)
print("start 帧（引擎信息）")
print("=" * 80)
if start:
    for key in ("engine", "engine_base", "engine_model", "engine_max", "n", "ctx", "out", "mode"):
        print(f"  {key:14s} = {start.get(key)}")
else:
    print("  ❌ 没有收到 start 帧")

print()
print("=" * 80)
print(f"done 帧（{len(dones)} 个）")
print("=" * 80)
print(f"  {'#':>2} {'tok':>5} {'wall':>7} {'ttft':>7} {'tok_s':>8} {'decode_s':>9}  finish/err")
for d in sorted(dones, key=lambda x: x.get("i", 0)):
    print(f"  {d.get('i'):>2} {str(d.get('tokens')):>5} {str(d.get('wall')):>7} "
          f"{str(d.get('ttft')):>7} {str(d.get('tok_s')):>8} {str(d.get('decode_s')):>9}  "
          f"{d.get('finish') or d.get('error')}")

if dones:
    toks = sum(d.get("tokens") or 0 for d in dones)
    wall = max((d.get("wall") or 0) for d in dones)
    print()
    print(f"  聚合：{toks} tok / {wall:.2f}s = {toks/wall:.1f} tok/s（按最慢一路的墙钟）")

if summary:
    print()
    print("=" * 80)
    print("summary 帧")
    print("=" * 80)
    for key in ("wall", "agg", "ttft_p50", "ttft_min", "ttft_max", "queued", "n"):
        if key in summary:
            print(f"  {key:10s} = {summary.get(key)}")
