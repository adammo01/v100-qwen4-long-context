"""并发下监控是否正确：8 路并发时 active 应为 8，decode 应≈聚合吞吐。"""
import json, threading, time, urllib.request

VLLM = "http://127.0.0.1:8084"
MON = "http://127.0.0.1:8770"
MODEL = "Qwen4-35B-A3B-NVFP4"
CONC = 8

mon = []
stop = {"v": False}
res = []
lock = threading.Lock()


def sample():
    while not stop["v"]:
        try:
            with urllib.request.urlopen(MON + "/api/snapshot", timeout=3) as r:
                d = json.loads(r.read().decode())
            e = d.get("engine") or {}
            mon.append((round(time.time(), 2), e.get("decode"), e.get("active"), e.get("waiting"), e.get("kv")))
        except Exception:
            mon.append((round(time.time(), 2), None, None, None, None))
        time.sleep(1.0)


def one(i):
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content":
                      "用中文写约 350 字，说明第 %d 号并发请求下张量并行的通信开销来源。" % i}],
        "max_tokens": 350, "temperature": 0.0, "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(VLLM + "/v1/chat/completions",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    ct = None
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            for raw in r:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if body == "[DONE]":
                    break
                try:
                    d = json.loads(body)
                except Exception:
                    continue
                if d.get("usage"):
                    ct = d["usage"].get("completion_tokens")
        with lock:
            res.append((ct, time.perf_counter() - t0))
    except Exception as e:
        with lock:
            res.append((None, str(e)[:60]))


threading.Thread(target=sample, daemon=True).start()
time.sleep(1.2)
t0 = time.perf_counter()
ths = [threading.Thread(target=one, args=(i,)) for i in range(CONC)]
for t in ths:
    t.start()
for t in ths:
    t.join()
wall = time.perf_counter() - t0
stop["v"] = True
time.sleep(0.3)

ok = [(c, w) for c, w in res if isinstance(w, float)]
tot = sum(c or 0 for c, _ in ok)
print("=" * 74)
print(f"并发 {CONC}：成功 {len(ok)}/{CONC}  墙钟 {wall:.2f}s  聚合 {tot/wall:.1f} tok/s")
print("=" * 74)
print(f"  {'ts':>12} {'decode':>8} {'active':>7} {'waiting':>8} {'kv%':>7}")
for ts, dec, act, wt, kv in mon:
    print(f"  {ts:>12} {str(dec):>8} {str(act):>7} {str(wt):>8} {str(kv):>7}")
vals = [m[1] for m in mon if isinstance(m[1], (int, float))]
acts = [m[2] for m in mon if isinstance(m[2], int)]
if vals:
    print()
    print(f"  监控 decode max={max(vals):.1f}  非零帧={sum(1 for v in vals if v>0)}/{len(vals)}")
    print(f"  监控 active max={max(acts) if acts else 0}")
    print(f"  对比：聚合吞吐 {tot/wall:.1f} tok/s vs 监控峰值 {max(vals):.1f} tok/s")
