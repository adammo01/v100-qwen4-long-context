#!/usr/bin/env python3
"""1 分钟玄幻打斗（4×362f，4 步，一采）串行执行器。

- seg1 直接出片
- seg2/3/4 用上一段末帧注入 first_frame 保证视觉连续
- 每段结束 /free 卸载模型清显存，避免累积 OOM
用法：python run_fight60.py [起始段=1] [结束段=4]
"""
import json, time, urllib.request, subprocess, os, re, sys

BASE = "http://127.0.0.1:8188"
OUT = "/home/ubuntu/ComfyUI/output"
INP = "/home/ubuntu/ComfyUI/input"
VENV_PY = "/home/ubuntu/comfy-venv/bin/python"

START = int(sys.argv[1]) if len(sys.argv) > 1 else 1
END = int(sys.argv[2]) if len(sys.argv) > 2 else 4

# 每段完成后输出的成品名（prefix_00001_.mp4）；seg1 用固定改名保证链式引用稳定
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


def extract_last_frame(src, dst):
    code = (
        "import av\n"
        f"c=av.open({src!r})\n"
        "last=None\n"
        "for f in c.decode(video=0):\n"
        "    last=f\n"
        f"last.to_image().save({dst!r})\n"
        "print('saved')\n"
    )
    subprocess.run([VENV_PY, "-c", code], check=True, capture_output=True)


def wait_done(pid, label, limit=2400):
    t0 = time.time()
    last = -1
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
            print(f"{label}: {s} after {el:.0f}s ({el/60:.1f} min)", flush=True)
            if s != "success":
                m = json.dumps(st.get("messages", []), ensure_ascii=False)
                e = re.search(r"(CUDA out of memory[^\"]{0,200})", m)
                print("   reason:", e.group(1) if e else m[-400:], flush=True)
            else:
                outs = h[list(h)[0]].get("outputs", {})
                for nid, o in outs.items():
                    if isinstance(o, dict) and "images" in o:
                        for im in o["images"]:
                            if str(im.get("filename", "")).endswith(".mp4"):
                                print("   out:", im["filename"], flush=True)
                                DONE[label] = im["filename"]
                    if isinstance(o, dict) and "gifs" in o:
                        for im in o["gifs"]:
                            print("   out(gif):", im["filename"], flush=True)
                            DONE[label] = im["filename"]
            return s, el
        if el > limit:
            print(f"{label}: TIMEOUT {el:.0f}s vram={vram()}MiB", flush=True)
            return "timeout", el
        if int(el) % 60 < 10 and int(el) != last:
            last = int(el)
            print(f"  {label} t={el:.0f}s vram={vram()} MiB", flush=True)


results = []
prev_mp4 = None
for seg in range(START, END + 1):
    name = f"seg{seg}"
    wf_path = f"/tmp/f60/wf_fight60_{name}.json"
    wf = json.load(open(wf_path, encoding="utf-8"))

    # 续跑时（脚本重启）自己找上一段产物
    if seg > 1 and prev_mp4 is None:
        import glob
        cand = sorted(glob.glob(os.path.join(OUT, f"vf_fight60_seg{seg-1}_*.mp4")),
                      key=os.path.getmtime)
        if cand:
            prev_mp4 = os.path.basename(cand[-1])
            print(f"{name}: recovered prev = {prev_mp4}", flush=True)

    if seg > 1 and prev_mp4:
        src = os.path.join(OUT, prev_mp4)
        if not os.path.exists(src):
            print(f"{name}: ABORT, missing prev {src}", flush=True)
            results.append((name, "missing-prev", 0))
            break
        png = f"fight60_{name}_first.png"
        dst = os.path.join(INP, png)
        try:
            extract_last_frame(src, dst)
            print(f"{name}: first_frame <- {png} ({os.path.getsize(dst)} bytes)", flush=True)
            wf["prompt"]["20"] = {"class_type": "LoadImage", "inputs": {"image": png}}
            wf["prompt"]["8"]["inputs"]["first_frame"] = ["20", 0]
        except Exception as e:
            print(f"{name}: frame extract FAILED {e}", flush=True)
            results.append((name, "frame-fail", 0))
            break

    t0 = time.time()
    r = post("/prompt", wf)
    if isinstance(r, dict) and r.get("node_errors"):
        print(f"{name}: REJECTED {json.dumps(r['node_errors'], ensure_ascii=False)[:400]}", flush=True)
        results.append((name, "rejected", 0))
        break
    pid = r["prompt_id"]
    print(f"{name}: submitted {pid} at {time.strftime('%H:%M:%S')} vram={vram()}MiB", flush=True)
    s, el = wait_done(pid, name)
    results.append((name, s, el))
    prev_mp4 = DONE.get(name)

    try:
        post("/free", {"unload_models": True, "free_memory": True}, timeout=60)
        time.sleep(8)
        print(f"  freed -> gpu0 {vram()} MiB", flush=True)
    except Exception as e:
        print("  free failed:", e, flush=True)

print("=== SUMMARY ===", flush=True)
total = 0
for name, s, el in results:
    total += el
    print(f"  {name}: {s} {el:.0f}s ({el/60:.1f} min) -> {DONE.get(name)}", flush=True)
print(f"  total {total:.0f}s ({total/60:.1f} min)", flush=True)
os.system("ls -lht ~/ComfyUI/output/vf_fight60_*.mp4 2>/dev/null")
