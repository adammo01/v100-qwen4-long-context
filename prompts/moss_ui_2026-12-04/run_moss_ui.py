#!/usr/bin/env python3
"""双卡并发跑两张 MOSS UI 设计稿（一采 28步/cfg3 + 二采 2x/3步/denoise0.15/cfg1.1）。"""
import json, time, urllib.request, subprocess, threading

JOBS = [
    ("uiA", 8188, "/tmp/f60/wf_uiA_8188.json"),
    ("uiB", 8189, "/tmp/f60/wf_uiB_8189.json"),
]
RES = {}


def post(port, path, payload=None, timeout=180):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read().decode("utf-8", "replace")
        return json.loads(b) if b.strip().startswith(("{", "[")) else b


def gj(port, path, timeout=20):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        return json.load(r)


def run(name, port, wf_path):
    t0 = time.time()
    # 先清显存，保证两卡起点一致
    try:
        post(port, "/free", {"unload_models": True, "free_memory": True}, timeout=90)
    except Exception as e:
        print(f"{name}: free failed {e}", flush=True)
    time.sleep(5)
    wf = json.load(open(wf_path, encoding="utf-8"))
    try:
        r = post(port, "/prompt", wf)
    except Exception as e:
        RES[name] = {"status": f"submit-exc {e}"}
        return
    if isinstance(r, dict) and r.get("node_errors"):
        RES[name] = {"status": "rejected", "err": json.dumps(r["node_errors"], ensure_ascii=False)[:300]}
        return
    pid = r["prompt_id"]
    print(f"{name}: submitted {pid} at {time.strftime('%H:%M:%S')}", flush=True)
    while True:
        time.sleep(5)
        el = time.time() - t0
        try:
            h = gj(port, f"/history/{pid}")
        except Exception:
            h = {}
        if h:
            st = h[list(h)[0]].get("status", {})
            s = st.get("status_str")
            info = {"status": s, "wall": round(el, 1)}
            if s == "success":
                outs = h[list(h)[0]].get("outputs", {})
                for nid, o in outs.items():
                    for im in (o.get("images") or []):
                        info["out"] = im.get("filename")
            else:
                info["err"] = json.dumps(st.get("messages", []), ensure_ascii=False)[-400:]
            RES[name] = info
            return
        if el > 900:
            RES[name] = {"status": "timeout", "wall": round(el, 1)}
            return
        if int(el) % 30 < 6:
            print(f"  {name} t={el:.0f}s", flush=True)


ths = []
for name, port, p in JOBS:
    th = threading.Thread(target=run, args=(name, port, p), daemon=True)
    th.start()
    ths.append(th)
for th in ths:
    th.join()

print("=== RESULT ===", flush=True)
for name, port, _ in JOBS:
    r = RES.get(name, {})
    print(f"{name} port={port} wall={r.get('wall')}s status={r.get('status')} out={r.get('out')}", flush=True)
    if r.get("err"):
        print("   ", r["err"][:300], flush=True)
