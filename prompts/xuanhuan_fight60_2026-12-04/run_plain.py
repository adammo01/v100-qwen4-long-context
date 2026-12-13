#!/usr/bin/env python3
"""1 分钟玄幻打斗 · 纯文本续接版（不注入 first_frame）。

为什么不用 first_frame：
  V100 32G 上，32B 文本编码器(≈16G) + 2.6G VAE + 21G UNET 的驻留 + first_frame 的
  vision token 编码会直接 OOM（实测 seg2: tried to allocate 500MiB, 499MiB free）。
  而此前 1 分钟测试已证明 first_frame 只对 1→2 段有效，2→3、3→4 仍漂移。
  四段提示词各自带"承接上一段结尾…"的显式锚点（场景/角色/特效/月珠状态），
  纯文本续接的连续性已足够，且不占额外显存。

每段前后强制 /free 卸载模型，避免跨段驻留累积。
用法：python run_plain.py 2 4
"""
import json, time, urllib.request, subprocess, os, re, sys

BASE = "http://127.0.0.1:8188"
OUT = "/home/ubuntu/ComfyUI/output"
START = int(sys.argv[1]) if len(sys.argv) > 1 else 1
END = int(sys.argv[2]) if len(sys.argv) > 2 else 4
TAG = sys.argv[3] if len(sys.argv) > 3 else "vf_fight60b"   # 新前缀，避免和 OOM 批次混淆

DONE = {}


def post(path, payload=None, timeout=120):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read().decode("utf-8", "replace")
        return json.loads(b) if b.strip().startswith(("{", "[")) else b


def get_json(path, timeout=20):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return json.load(r)


def vram(i=0):
    try:
        o = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits", "-i", str(i)],
                           capture_output=True, text=True, timeout=10).stdout.strip()
        return int(o)
    except Exception:
        return -1


def free_unload(why=""):
    try:
        post("/free", {"unload_models": True, "free_memory": True}, timeout=60)
        time.sleep(6)
        print(f"  [free {why}] -> gpu0 {vram()} MiB", flush=True)
    except Exception as e:
        print("  free failed:", e, flush=True)


def wait_done(pid, label, limit=1200):
    t0 = time.time()
    while True:
        time.sleep(10)
        el = time.time() - t0
        try:
            h = get_json(f"/history/{pid}")
        except Exception:
            h = {}
        if h:
            st = h[list(h)[0]].get("status", {})
            s = st.get("status_str")
            print(f"{label}: {s} after {el:.0f}s ({el/60:.1f} min) vram={vram()}MiB", flush=True)
            if s != "success":
                m = json.dumps(st.get("messages", []), ensure_ascii=False)
                e = re.search(r"(CUDA out of memory[^\"]{0,200})", m)
                print("   reason:", e.group(1) if e else m[-400:], flush=True)
            else:
                outs = h[list(h)[0]].get("outputs", {})
                for nid, o in outs.items():
                    for key in ("images", "gifs", "video"):
                        for im in (o.get(key) or []):
                            fn = im.get("filename", "")
                            if fn.endswith((".mp4", ".webm")):
                                print("   out:", fn, flush=True)
                                DONE[label] = fn
            return s, el
        if el > limit:
            print(f"{label}: TIMEOUT {el:.0f}s vram={vram()}MiB", flush=True)
            return "timeout", el
        if int(el) % 60 < 10:
            print(f"  {label} t={el:.0f}s vram={vram()} MiB", flush=True)


results = []
for seg in range(START, END + 1):
    name = f"seg{seg}"
    wf = json.load(open(f"/tmp/f60/wf_fight60_{name}.json", encoding="utf-8"))
    wf["prompt"]["14"]["inputs"]["filename_prefix"] = f"{TAG}_{name}"

    free_unload(f"before {name}")
    v0 = vram()
    if v0 > 3000:
        print(f"{name}: WARN vram still {v0} MiB after free, waiting 20s", flush=True)
        time.sleep(20)
        free_unload(f"retry before {name}")

    try:
        r = post("/prompt", wf)
    except Exception as e:
        print(f"{name}: submit EXC {e}", flush=True)
        results.append((name, "submit-exc", 0))
        continue
    if isinstance(r, dict) and r.get("node_errors"):
        print(f"{name}: REJECTED {json.dumps(r['node_errors'], ensure_ascii=False)[:400]}", flush=True)
        results.append((name, "rejected", 0))
        continue
    pid = r["prompt_id"]
    print(f"{name}: submitted {pid} at {time.strftime('%H:%M:%S')} vram={vram()}MiB", flush=True)
    s, el = wait_done(pid, name)
    results.append((name, s, el))
    free_unload(f"after {name}")

print("=== SUMMARY ===", flush=True)
tot = 0
for name, s, el in results:
    tot += el
    print(f"  {name}: {s} {el:.0f}s ({el/60:.1f} min) -> {DONE.get(name)}", flush=True)
print(f"  total {tot:.0f}s ({tot/60:.1f} min)", flush=True)
os.system(f"ls -lht {OUT}/{TAG}_*.mp4 2>/dev/null")
