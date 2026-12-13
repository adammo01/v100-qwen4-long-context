"""验证 max-num-seqs=8 是否真生效：12 路并发时 num_requests_waiting 应 > 0。"""
import json, threading, time, urllib.request

VLLM = "http://127.0.0.1:8084"
MODEL = "Qwen4-35B-A3B-NVFP4"
CONC = 12

peak = {"running": 0, "waiting": 0}
stop = {"v": False}
res = []
lock = threading.Lock()


def metrics():
    try:
        with urllib.request.urlopen(VLLM + "/metrics", timeout=3) as r:
            t = r.read().decode("utf-8", "replace")
    except Exception:
        return None, None
    run = wait = None
    for ln in t.splitlines():
        if ln.startswith("vllm:num_requests_running{"):
            run = float(ln.rsplit("}", 1)[1].strip())
        elif ln.startswith("vllm:num_requests_waiting{"):
            wait = float(ln.rsplit("}", 1)[1].strip())
    return run, wait


def watch():
    while not stop["v"]:
        r, w = metrics()
        if isinstance(r, float):
            peak["running"] = max(peak["running"], int(r))
        if isinstance(w, float):
            peak["waiting"] = max(peak["waiting"], int(w))
        time.sleep(0.4)


def one(i):
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content":
                      "用中文写 200 字，说明第 %d 路请求在队列中的调度行为。" % i}],
        "max_tokens": 200, "temperature": 0.0, "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(VLLM + "/v1/chat/completions",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    ct = None
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            for raw in r:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                b = line[5:].strip()
                if b == "[DONE]":
                    break
                try:
                    d = json.loads(b)
                except Exception:
                    continue
                if d.get("usage"):
                    ct = d["usage"].get("completion_tokens")
        with lock:
            res.append((ct, time.perf_counter() - t0))
    except Exception as e:
        with lock:
            res.append((None, str(e)[:50]))


threading.Thread(target=watch, daemon=True).start()
time.sleep(0.8)
t0 = time.perf_counter()
ths = [threading.Thread(target=one, args=(i,)) for i in range(CONC)]
for t in ths:
    t.start()
for t in ths:
    t.join()
wall = time.perf_counter() - t0
stop["v"] = True
time.sleep(0.2)

ok = [(c, w) for c, w in res if isinstance(w, float)]
print("=" * 70)
print(f"{CONC} 路并发：成功 {len(ok)}/{CONC}  墙钟 {wall:.2f}s")
print(f"  num_requests_running 峰值 = {peak['running']}")
print(f"  num_requests_waiting 峰值 = {peak['waiting']}")
if peak["waiting"] > 0 and peak["running"] >= 8:
    print("  ⇒ 排队确实发生，running 被钉在 8，说明 --max-num-seqs=8 生效")
elif peak["running"] >= CONC:
    print("  ⇒ 全部同时运行，max-num-seqs 未被 8 限制")
else:
    print("  ⇒ 证据不足，需再看日志")
