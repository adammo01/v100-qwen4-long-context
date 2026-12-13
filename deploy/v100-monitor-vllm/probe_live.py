import json, time, urllib.request, threading

CAP = 874496  # 427 blocks x 2048（本实例 cache_config_info 实测值）


def scrape():
    t = urllib.request.urlopen("http://127.0.0.1:8084/metrics", timeout=5).read().decode()
    d = {}
    keys = (
        "vllm:kv_cache_usage_perc",
        "vllm:num_requests_running",
        "vllm:prompt_tokens_total",
        "vllm:generation_tokens_total",
        "vllm:iteration_tokens_total_sum",
        "vllm:iteration_tokens_total_count",
    )
    for ln in t.splitlines():
        if ln.startswith("#") or not ln.strip():
            continue
        if ln.startswith(keys):
            k = ln.split("{")[0]
            d[k] = float(ln.rsplit("}", 1)[1])
    return d


rows = []


def sampler():
    t0 = time.time()
    while time.time() - t0 < 45:
        try:
            d = scrape()
            d["t"] = round(time.time() - t0, 2)
            rows.append(d)
        except Exception as e:
            rows.append({"t": round(time.time() - t0, 2), "err": str(e)})
        time.sleep(0.5)


th = threading.Thread(target=sampler)
th.start()
time.sleep(2)

text = ("编号序列 甲7 " * 9000)
body = {
    "model": "Qwen4-35B-A3B-NVFP4",
    "messages": [{"role": "user", "content": text + "\n\n请用一句话总结上面文本的构成规律。"}],
    "max_tokens": 16,
    "temperature": 0,
}
req = urllib.request.Request(
    "http://127.0.0.1:8084/v1/chat/completions",
    data=json.dumps(body).encode(),
    headers={"Content-Type": "application/json"},
)
t1 = time.time()
resp = json.loads(urllib.request.urlopen(req, timeout=600).read())
el = time.time() - t1
th.join()

print("prompt_tokens=", resp["usage"]["prompt_tokens"], "elapsed=", round(el, 2))
prev = None
for d in rows:
    if "err" in d:
        print(d)
        continue
    kv = d.get("vllm:kv_cache_usage_perc", 0)
    run = d.get("vllm:num_requests_running", 0)
    pt = d.get("vllm:prompt_tokens_total", 0)
    gt = d.get("vllm:generation_tokens_total", 0)
    its = d.get("vllm:iteration_tokens_total_sum", 0)
    itc = d.get("vllm:iteration_tokens_total_count", 0)
    delta = ""
    d_iter = ""
    if prev:
        dt = d["t"] - prev["t"]
        if dt > 0:
            dkv = (kv - prev.get("vllm:kv_cache_usage_perc", 0)) * CAP / dt
            delta = "dKV_tok/s=%8.0f" % dkv
            dit = (its - prev.get("vllm:iteration_tokens_total_sum", 0)) / dt
            d_iter = "dITER_tok/s=%8.0f" % dit
    print(
        "t=%5.2f kv=%6.2f%% run=%d prompt=%7.0f gen=%5.0f itcnt=%4.0f  %s %s"
        % (d["t"], kv * 100, run, pt, gt, itc, delta, d_iter)
    )
    prev = d
