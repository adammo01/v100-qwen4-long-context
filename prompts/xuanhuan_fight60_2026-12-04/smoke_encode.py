#!/usr/bin/env python3
"""文本编码冒烟：只加载 CLIP(32B) + VAE，执行 MiniMaxH3ImageToVideo 的 tokenize/encode，
用 PreviewAny 收口，不加载 UNET、不采样。用于确认 ~2900 token 提示词不爆显存、不报长度错。"""
import json, time, urllib.request, subprocess, sys

BASE = "http://127.0.0.1:8188"
SEG = sys.argv[1] if len(sys.argv) > 1 else "1"
prompt = open(f"/tmp/f60/prompt_seg{SEG}.txt", encoding="utf-8").read()

wf = {
    "prompt": {
        "5": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": "qwen3vl_32b_minimax_h3-w4a8_convrot.safetensors", "type": "minimax"}},
        "6": {"class_type": "VAELoader",
              "inputs": {"vae_name": "minimax_h3_video_vae_int8_convrot.safetensors"}},
        "8": {"class_type": "MiniMaxH3ImageToVideo",
              "inputs": {"clip": ["5", 0], "vae": ["6", 0], "prompt": prompt,
                         "width": 832, "height": 480, "length": 362}},
        "99": {"class_type": "PreviewAny", "inputs": {"source": ["8", 0]}},
    }
}

def post(path, payload=None, timeout=120):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read().decode("utf-8", "replace")
        return json.loads(b) if b.strip().startswith(("{", "[")) else b

def vram(i=0):
    try:
        o = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits", "-i", str(i)],
                           capture_output=True, text=True, timeout=10).stdout.strip()
        return int(o)
    except Exception:
        return -1

print(f"prompt seg{SEG}: {len(prompt)} chars", flush=True)
t0 = time.time()
r = post("/prompt", wf)
if isinstance(r, dict) and r.get("node_errors"):
    print("REJECTED:", json.dumps(r["node_errors"], ensure_ascii=False)[:800], flush=True)
    sys.exit(1)
pid = r["prompt_id"]
print("submitted", pid, flush=True)
while True:
    time.sleep(4)
    el = time.time() - t0
    try:
        h = json.load(urllib.request.urlopen(f"{BASE}/history/{pid}", timeout=15))
    except Exception:
        h = {}
    if h:
        st = h[list(h)[0]].get("status", {})
        s = st.get("status_str")
        print(f"{s} after {el:.0f}s  vram={vram(0)}MiB", flush=True)
        if s != "success":
            print(json.dumps(st.get("messages", []), ensure_ascii=False)[:1500], flush=True)
        else:
            # 取出 PreviewAny 输出的字符串长度作为编码证据
            outs = h[list(h)[0]].get("outputs", {})
            print("outputs keys:", list(outs), flush=True)
        break
    if el > 600:
        print(f"TIMEOUT {el:.0f}s vram={vram(0)}MiB", flush=True)
        break
