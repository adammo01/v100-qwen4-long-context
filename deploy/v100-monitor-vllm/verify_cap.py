"""验证压测页 engine_max 现在等于引擎真实 --max-num-seqs（8），不是 KV 算出的 23。"""
import json, urllib.request

URL = "http://127.0.0.1:8770/api/bench/stream?n=1&ctx=short&out=32&mode=count"
with urllib.request.urlopen(urllib.request.Request(URL), timeout=300) as r:
    buf = b""
    start = None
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
            if d.get("kind") == "start":
                start = d
                break
        if start:
            break

print("start 帧：")
if start:
    for k in ("engine", "engine_base", "engine_model", "engine_max", "n"):
        print(f"  {k:14s} = {start.get(k)}")
    em = start.get("engine_max")
    print()
    if em == 8:
        print("✅ engine_max=8，与进程 --max-num-seqs=8 一致（不再是 KV 算出的 23）")
    elif em == 23:
        print("❌ 仍是 23，动态读取没生效")
    else:
        print(f"⚠ engine_max={em}，与预期 8 不符，需查进程参数解析")
else:
    print("  ❌ 未收到 start 帧")
