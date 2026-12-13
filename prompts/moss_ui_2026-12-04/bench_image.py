#!/usr/bin/env python3
"""生图速度实测：8188(GPU0)=Qwen-Image-2.1，8189(GPU1)=MOSS-Image 并发跑。

每实例两轮：
  轮1 = 冷启动（模型未加载，含磁盘加载 + TE 编码 + 采样 + VAE）
  轮2 = 热态（模型常驻，换 prompt 逼 TE 重新编码，最接近真实使用）
并发跑以同时验证"双卡互不干扰"。
"""
import json, time, urllib.request, subprocess, sys, threading, re

TASKS = {
    "qwen": {
        "port": 8188,
        "wf": "/tmp/f60/wf_qwen_image.json",
        "rounds": [
            ("cold", "A cinematic still frame of a cyberpunk street surgeon operating by neon light, rain-streaked window, shallow depth of field, film grain, anamorphic lens"),
            ("warm", "A baroque still life of oxidized copper instruments on a dark oak table, single window light from the left, dust motes, macro detail, muted teal and amber"),
        ],
    },
    "moss": {
        "port": 8189,
        "wf": "/tmp/f60/wf_moss_test.json",
        "rounds": [
            ("cold", "A weathered fisherman mending a net on a wooden pier at dawn, dense fog over cold grey sea, cinematic wide shot, hyperdetailed skin texture"),
            ("warm", "Close-up portrait of a young woman with freckles in soft window light, natural skin texture, sharp eyes, neutral background, documentary photography"),
        ],
    },
}

LOG = {8188: "/home/ubuntu/comfy_8188.log", 8189: "/home/ubuntu/comfy_8189.log"}
RESULT = {}


def post(port, path, payload=None, timeout=120):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read().decode("utf-8", "replace")
        return json.loads(b) if b.strip().startswith(("{", "[")) else b


def get_json(port, path, timeout=20):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        return json.load(r)


def vram(i):
    try:
        return int(subprocess.run(["nvidia-smi", "--query-gpu=memory.used",
                                   "--format=csv,noheader,nounits", "-i", str(i)],
                                  capture_output=True, text=True, timeout=10).stdout.strip())
    except Exception:
        return -1


def log_tail(port, n=40):
    try:
        out = subprocess.run(["tail", "-n", str(n), LOG[port]], capture_output=True, text=True, timeout=10).stdout
        return out
    except Exception:
        return ""


def pick_stats(logtext):
    """从日志里抓 耗时 / s/it / 加载提示"""
    res = {}
    m = re.findall(r"Prompt executed in ([\d.]+) seconds", logtext)
    if m:
        res["prompt_executed_s"] = float(m[-1])
    m = re.findall(r"([\d.]+)s/it", logtext)
    if m:
        res["s_it"] = float(m[-1])
    m = re.findall(r"Requested to load (\w+)", logtext)
    if m:
        res["loaded"] = m[-3:]
    if "text encoder model load device: cuda" in logtext:
        res["te_device"] = "cuda"
    elif "text encoder model load device: cpu" in logtext:
        res["te_device"] = "cpu"
    return res


def run_round(name, cfg, label, text):
    port = cfg["port"]
    wf = json.load(open(cfg["wf"], encoding="utf-8"))
    p = wf.get("prompt", wf)
    # 换正向提示词
    for nid, node in p.items():
        if node.get("class_type") == "CLIPTextEncode":
            ins = node["inputs"]
            # 正向节点没有 negative 关键字标记，用第一个非负向文本替换
            cur = str(ins.get("text", ""))
            if not cur.startswith("低分辨率"):
                ins["text"] = text
                break
    # 换 seed，避免命中同 seed 结果
    for nid, node in p.items():
        if node.get("class_type") == "KSampler":
            node["inputs"]["seed"] = int(time.time()) % 1000000

    t0 = time.time()
    try:
        r = post(port, "/prompt", wf)
    except Exception as e:
        RESULT[(name, label)] = {"error": f"submit {e}", "wall": time.time() - t0}
        return
    if isinstance(r, dict) and r.get("node_errors"):
        RESULT[(name, label)] = {"error": json.dumps(r["node_errors"], ensure_ascii=False)[:300],
                                 "wall": time.time() - t0}
        return
    pid = r["prompt_id"]
    peak = 0
    while True:
        time.sleep(3)
        el = time.time() - t0
        peak = max(peak, vram(cfg["gpu"]))
        try:
            h = get_json(port, f"/history/{pid}")
        except Exception:
            h = {}
        if h:
            st = h[list(h)[0]].get("status", {})
            s = st.get("status_str")
            info = {"status": s, "wall": round(el, 2), "peak_vram_mib": peak}
            if s != "success":
                info["err"] = json.dumps(st.get("messages", []), ensure_ascii=False)[-400:]
            else:
                outs = h[list(h)[0]].get("outputs", {})
                for nid, o in outs.items():
                    for im in (o.get("images") or []):
                        info["out"] = im.get("filename")
                        break
            info.update(pick_stats(log_tail(port, 60)))
            RESULT[(name, label)] = info
            return
        if el > 900:
            RESULT[(name, label)] = {"status": "timeout", "wall": round(el, 2), "peak_vram_mib": peak}
            return


TASKS["qwen"]["gpu"] = 0
TASKS["moss"]["gpu"] = 1


def run_all_for(name, cfg):
    for label, text in cfg["rounds"]:
        t0 = time.time()
        run_round(name, cfg, label, text)
        RESULT[(name, label)]["started_at"] = time.strftime("%H:%M:%S", time.localtime(t0))


ths = []
for name, cfg in TASKS.items():
    th = threading.Thread(target=run_all_for, args=(name, cfg), daemon=True)
    th.start()
    ths.append(th)
for th in ths:
    th.join()

print("=== RESULT ===", flush=True)
for name in ("qwen", "moss"):
    for label, _ in TASKS[name]["rounds"]:
        r = RESULT.get((name, label), {})
        print(f"{name:5s} {label:4s} start={r.get('started_at','?'):9s} wall={r.get('wall'):>7}s "
              f"status={r.get('status')} s/it={r.get('s_it')} exec={r.get('prompt_executed_s')}s "
              f"peak={r.get('peak_vram_mib')}MiB te={r.get('te_device')}", flush=True)
        if r.get("out"):
            print(f"        out -> {r['out']}", flush=True)
        if r.get("err"):
            print(f"        ERR {r['err'][:300]}", flush=True)
