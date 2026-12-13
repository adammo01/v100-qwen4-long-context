# -*- coding: utf-8 -*-
"""修正 vLLM 口径三处：
  1) decode 改「Δ生成token / Δ解码秒数」= 真实解码速率（窗口法会把短生成稀释一半）
  2) 前缀命中改累计值（帧内无请求时会变 null）
  3) 最近完成请求保持 60s（否则只在一帧内可见）
"""
import io
import shutil
import sys
import time

P = "/home/ubuntu/v100-monitor/agent.py"

OLD_GLOBALS = '''_vllm_ema = {}      # port -> prefill 速率 EMA（KV 按 2048 block 量化，需平滑）
_vllm_hist = {}     # port -> deque[(ts, gen_tokens)]：decode 5s 滑动窗口'''
NEW_GLOBALS = '''_vllm_ema = {}      # port -> prefill 速率 EMA（KV 按 2048 block 量化，需平滑）
_vllm_hist = {}     # port -> deque[(ts, gen_tokens)]：decode 5s 滑动窗口
_vllm_ratio = {}    # port -> (ts, tok/s)：最近一次完成请求的真实解码速率
_vllm_last = {}     # port -> (ts, dict)：最近完成请求，保持 60s 供页面读取'''

OLD_DEC = '''    # ---- decode：5s 滑动窗口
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
            dec = d_gen / span'''

NEW_DEC = '''    # ---- decode：优先「Δ生成token ÷ Δ解码秒数」= 真实解码速率
    # 累计计数器在请求结束时才跳，5s 窗口会把 2s 的生成稀释成一半（实测 139→64），
    # 所以用请求级聚合比值，并在 120s 内保持（长生成期间没有新完成也仍是真实值）。
    gen = m.get("vllm:generation_tokens_total", 0.0)
    h = _vllm_hist.get(port)
    if h is None:
        h = _vllm_hist[port] = collections.deque(maxlen=64)
    h.append((now, gen))
    while h and now - h[0][0] > 5.0:
        h.popleft()
    win = 0.0
    if len(h) >= 2:
        span = h[-1][0] - h[0][0]
        d_gen = h[-1][1] - h[0][1]
        if span > 0.5 and d_gen > 0:
            win = d_gen / span
    dec = win
    d_gen_sum = m.get("vllm:request_generation_tokens_sum", 0.0) - prevm.get(
        "vllm:request_generation_tokens_sum", 0.0
    )
    d_dec_s = m.get("vllm:request_decode_time_seconds_sum", 0.0) - prevm.get(
        "vllm:request_decode_time_seconds_sum", 0.0
    )
    if d_gen_sum > 0 and d_dec_s > 0:
        _vllm_ratio[port] = (now, d_gen_sum / d_dec_s)
    _r = _vllm_ratio.get(port)
    _running = int(m.get("vllm:num_requests_running", 0.0))
    if _r and (now - _r[0] < 120.0) and (_running > 0 or win > 0):
        dec = _r[1]'''

OLD_HIT = '''    q_cnt = m.get("vllm:prefix_cache_queries_total", 0.0) - prevm.get("vllm:prefix_cache_queries_total", 0.0)
    c_cnt = m.get("vllm:prompt_tokens_cached_total", 0.0) - prevm.get("vllm:prompt_tokens_cached_total", 0.0)
    cache_hit = round(c_cnt / q_cnt * 100.0, 1) if q_cnt > 0 else None'''

NEW_HIT = '''    # 前缀命中用累计值：帧内无请求时差值为 0，页面会闪成 null
    q_all = m.get("vllm:prefix_cache_queries_total", 0.0)
    c_all = m.get("vllm:prompt_tokens_cached_total", 0.0)
    cache_hit = round(c_all / q_all * 100.0, 1) if q_all > 0 else None'''

OLD_RECENT_TAIL = '''    drafts = m.get("vllm:spec_decode_num_drafts_total", 0.0)'''

NEW_RECENT_TAIL = '''    # 最近完成请求保持 60s：完成事件只在某一帧出现，否则页面一闪就没
    if recent is not None:
        _vllm_last[port] = (now, dict(recent))
        recent["age_s"] = 0.0
    else:
        _last = _vllm_last.get(port)
        if _last and now - _last[0] < 60.0:
            recent = dict(_last[1])
            recent["age_s"] = round(now - _last[0], 1)

    drafts = m.get("vllm:spec_decode_num_drafts_total", 0.0)'''


def main():
    src = io.open(P, encoding="utf-8").read()
    bak = P + ".bak-live2-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copyfile(P, bak)
    miss = []
    for old, new in ((OLD_GLOBALS, NEW_GLOBALS), (OLD_DEC, NEW_DEC),
                     (OLD_HIT, NEW_HIT), (OLD_RECENT_TAIL, NEW_RECENT_TAIL)):
        if old not in src:
            miss.append(old.strip().splitlines()[0][:70])
            continue
        src = src.replace(old, new, 1)
    if miss:
        print("MISS:")
        for m in miss:
            print("   ", m)
        return 2
    io.open(P, "w", encoding="utf-8", newline="").write(src)
    print("patched agent.py backup=%s" % bak)
    for must in ("_vllm_ratio", "_vllm_last", "d_dec_s", "q_all", "age_s"):
        print("contains %-12s %s" % (must, must in src))
    return 0


if __name__ == "__main__":
    sys.exit(main())
