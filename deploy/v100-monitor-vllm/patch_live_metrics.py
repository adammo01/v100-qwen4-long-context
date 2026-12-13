# -*- coding: utf-8 -*-
"""把 v100-monitor 的 vLLM 采集升级为「实时」口径。

替换 agent.py 中从 "vLLM 实时速度" 分区标记到 detect_engine() 之间的整段，
新增：KV 增速实时 prefill、滑动窗口 decode、KV token 用量、前缀命中、最近完成请求聚合。
"""
import io
import os
import shutil
import sys

P = "/home/ubuntu/v100-monitor/agent.py"
START = "# ---------------------------------------------------------------- vLLM 实时速度"
END = "def detect_engine():"

NEW = '''# ---------------------------------------------------------------- vLLM 实时速度
_vllm_prev = {}     # port -> (ts, {metric: value})：帧间差分
_vllm_meta = {}     # port -> (ts, model, ctx)：模型名 60s 缓存
_vllm_ema = {}      # port -> prefill 速率 EMA（KV 按 2048 block 量化，需平滑）
_vllm_hist = {}     # port -> deque[(ts, gen_tokens)]：decode 5s 滑动窗口

VLLM_KEYS = (
    "vllm:prompt_tokens_total",
    "vllm:generation_tokens_total",
    "vllm:num_requests_running",
    "vllm:num_requests_waiting",
    "vllm:kv_cache_usage_perc",
    "vllm:spec_decode_num_drafts_total",
    "vllm:spec_decode_num_draft_tokens_total",
    "vllm:spec_decode_num_accepted_tokens_total",
    "vllm:request_success_total",
    # 前缀缓存
    "vllm:prefix_cache_queries_total",
    "vllm:prompt_tokens_cached_total",
    # 请求级聚合（请求结束时一次性累加，用于「最近完成请求」）
    "vllm:request_prompt_tokens_sum",
    "vllm:request_prompt_tokens_count",
    "vllm:time_to_first_token_seconds_sum",
    "vllm:request_prefill_time_seconds_sum",
    "vllm:request_decode_time_seconds_sum",
    "vllm:request_generation_tokens_sum",
    "vllm:request_queue_time_seconds_sum",
)


def vllm_scrape(port, timeout=1.5):
    """抓 vLLM /metrics，返回所需累计值；失败返回 None（不抛、不落文件）。

    Prometheus 文本形如：
      vllm:prompt_tokens_total{engine="0",model_name="X"} 307910.0
    多个 engine/model 标签按同名求和（TP 单进程通常只有 1 个）。
    额外从 vllm:cache_config_info 的标签里取 num_gpu_blocks * block_size，
    换算成 KV 池总 token 容量（上下文用量要按 token 显示，不能只给百分比）。
    """
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/metrics" % port)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode("utf-8", "replace")
    except Exception:
        return None
    out = {}
    for line in text.splitlines():
        if not line or line[0] == "#":
            continue
        try:
            name, rest = line.split("{", 1)
        except ValueError:
            continue
        n = name.strip()
        if n == "vllm:cache_config_info":
            try:
                blocks = int(re.search(r'num_gpu_blocks="(\\d+)"', rest).group(1))
                bsize = int(re.search(r'block_size="(\\d+)"', rest).group(1))
                out["cap_tokens"] = float(blocks * bsize)
                out["n_blocks"] = float(blocks)
            except Exception:
                pass
            continue
        if n not in VLLM_KEYS:
            continue
        try:
            out[n] = out.get(n, 0.0) + float(rest.rsplit("}", 1)[1].strip())
        except Exception:
            continue
    if "vllm:generation_tokens_total" not in out:
        return None
    return out


def vllm_meta(port):
    """模型 id 与 max_model_len，60s 缓存（/v1/models 响应很小但不必每帧取）。"""
    now = time.time()
    hit = _vllm_meta.get(port)
    if hit and now - hit[0] < 60:
        return hit[1], hit[2]
    model = ctx = None
    d = http_json(port, "/v1/models", 1.0)
    if isinstance(d, dict):
        items = d.get("data") or []
        if items and isinstance(items[0], dict):
            model = items[0].get("id")
            ctx = items[0].get("max_model_len")
    _vllm_meta[port] = (now, model, ctx)
    return model, ctx


def vllm_meter(port, now):
    """差分算 vLLM 实时速度（两个信号，口径不同）。

    decode：/metrics 的 generation_tokens_total 在**请求结束时**一次性累加，
      单点差分会出现「0,0,0,1200,0」的尖峰，所以用 5s 滑动窗口平均。
    prefill：prompt_tokens_total 同样是完成时累加（实测一次 +54,032），无法
      反映进行中的速度。真正实时的是 kv_cache_usage_perc：prefill 期间 KV
      按 2048 token/block 线性增长（实测 3.9k tok/s 时每 0.52s 加一块），
      差分即「本帧 KV 增速」，扣除 decode 自身带来的 KV 增长后就是 prefill。
      block 量化会让单帧抖动，故用 EMA 平滑；速率低于 600 tok/s 视为
      decode 的块级抖动，不记作 prefill。
    """
    m = vllm_scrape(port)
    if m is None:
        _vllm_prev.pop(port, None)
        _vllm_hist.pop(port, None)
        _vllm_ema.pop(port, None)
        return None

    prev = _vllm_prev.get(port)
    _vllm_prev[port] = (now, m)
    prevm = prev[1] if prev else {}

    cap = m.get("cap_tokens") or 0.0
    kvp = m.get("vllm:kv_cache_usage_perc", 0.0)
    kv_tok = int(round(kvp * cap)) if cap else None

    # ---- decode：5s 滑动窗口
    gen = m.get("vllm:generation_tokens_total", 0.0)
    h = _vllm_hist.get(port)
    if h is None:
        h = _vllm_hist[port] = collections.deque(maxlen=64)
    h.append((now, gen))
    while h and now - h[0][0] > 5.0:
        h.popleft()
    dec = 0.0
    if len(h) >= 2:
        span = h[-1][0] - h[0][0]
        d_gen = h[-1][1] - h[0][1]
        if span > 0.5 and d_gen > 0:
            dec = d_gen / span

    # ---- prefill：KV token 增速
    pre = 0.0
    if prev is not None and cap:
        dt = now - prev[0]
        if dt >= 0.05:
            d_kv = (kvp - prevm.get("vllm:kv_cache_usage_perc", 0.0)) * cap
            rate = d_kv / dt
            floor = max(600.0, 1.5 * dec)
            if rate > floor:
                old = _vllm_ema.get(port, rate)
                _vllm_ema[port] = old * 0.55 + rate * 0.45
                pre = max(0.0, _vllm_ema.get(port, 0.0) - dec)
            else:
                _vllm_ema[port] = 0.0

    # ---- 前缀缓存命中（窗口内 cached / queries）
    q_cnt = m.get("vllm:prefix_cache_queries_total", 0.0) - prevm.get("vllm:prefix_cache_queries_total", 0.0)
    c_cnt = m.get("vllm:prompt_tokens_cached_total", 0.0) - prevm.get("vllm:prompt_tokens_cached_total", 0.0)
    cache_hit = round(c_cnt / q_cnt * 100.0, 1) if q_cnt > 0 else None

    # ---- 最近完成请求（帧内完成数 >=1 才有意义）
    def dl(k):
        return m.get(k, 0.0) - prevm.get(k, 0.0)

    n_done = dl("vllm:request_prompt_tokens_count")
    recent = None
    if n_done >= 1:
        p_sum = dl("vllm:request_prompt_tokens_sum")
        pref_s = dl("vllm:request_prefill_time_seconds_sum")
        dec_s = dl("vllm:request_decode_time_seconds_sum")
        gen_sum = dl("vllm:request_generation_tokens_sum")
        ttft_s = dl("vllm:time_to_first_token_seconds_sum")
        q_s = dl("vllm:request_queue_time_seconds_sum")
        recent = {
            "n": int(n_done),
            "ttft_ms": int(round(ttft_s / n_done * 1000.0)),
            "queue_ms": int(round(q_s / n_done * 1000.0)),
            "prefill_tps": int(round(p_sum / pref_s)) if pref_s > 0 else None,
            "decode_tps": round(gen_sum / dec_s, 1) if dec_s > 0 else None,
            "prompt": int(p_sum / n_done),
            "gen": int(gen_sum / n_done),
        }

    drafts = m.get("vllm:spec_decode_num_drafts_total", 0.0)
    draft_tokens = m.get("vllm:spec_decode_num_draft_tokens_total", 0.0)
    accepted = m.get("vllm:spec_decode_num_accepted_tokens_total", 0.0)
    spec_pct = round(accepted / draft_tokens * 100.0, 1) if draft_tokens > 0 else None
    spec_tok = round(accepted / drafts, 2) if drafts > 0 else None

    model, ctx = vllm_meta(port)
    return {
        "kind": "vllm",
        "port": port,
        "model": model,
        "decode": round(dec, 1),
        "prefill": round(pre, 0),
        "active": int(m.get("vllm:num_requests_running", 0.0)),
        "waiting": int(m.get("vllm:num_requests_waiting", 0.0)),
        "kv": round(kvp * 100.0, 1),
        "kv_tok": kv_tok,
        "kv_cap": int(cap) if cap else None,
        "ctx": ctx,
        "spec_pct": spec_pct,
        "spec_tok": spec_tok,
        "cache_hit": cache_hit,
        "recent": recent,
        "slots": None,
    }


'''


def main():
    src = io.open(P, encoding="utf-8").read()
    i = src.find(START)
    j = src.find(END, i)
    if i < 0 or j < 0:
        print("MARKER_NOT_FOUND i=%d j=%d" % (i, j))
        return 2
    old = src[i:j]
    if "_vllm_hist" in old:
        print("ALREADY_PATCHED")
        return 0
    bak = P + ".bak-live-" + time_tag()
    shutil.copyfile(P, bak)
    out = src[:i] + NEW + src[j:]
    if "\nimport collections\n" not in out:
        out = out.replace("\nimport glob\n", "\nimport collections\nimport glob\n", 1)
    if "\nimport collections\n" not in out:
        print("IMPORT_INSERT_FAILED")
        return 3
    io.open(P, "w", encoding="utf-8", newline="").write(out)
    print("patched bytes=%d old=%d new=%d backup=%s" % (len(out), len(old), len(NEW), bak))
    for must in ("_vllm_hist", "kv_tok", "cap_tokens", "cache_hit", "recent"):
        print("contains %-12s %s" % (must, must in out))
    return 0


def time_tag():
    import datetime

    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


if __name__ == "__main__":
    sys.exit(main())
