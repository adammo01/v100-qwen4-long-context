# -*- coding: utf-8 -*-
"""重排 decode/prefill：原实现 `elif pre > 0` 用了尚未赋值的 pre，每帧抛
UnboundLocalError，采集线程直接死掉（快照 ts 不再前进）。
改为：先估 decode_est → 用它扣掉 KV 里的 decode 部分算 prefill → 再定对外 decode。"""
import io
import shutil
import sys
import time

P = "/home/ubuntu/v100-monitor/agent.py"
START = "    # ---- decode：优先「Δ生成token ÷ Δ解码秒数」= 真实解码速率"
END = "    # ---- 前缀缓存命中（窗口内 cached / queries）"

NEW = '''    # ---- decode 估计（先算「引擎的解码速率」，与当前是否在 prefill 无关）
    # 累计计数器在请求结束时才跳，5s 窗口会把 2s 的生成稀释成一半（实测 139→64），
    # 所以优先用请求级聚合比值，并在 120s 内保持（长生成期间没有新完成也仍是真实值）。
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
    if prev is None:
        d_gen_sum = d_dec_s = 0.0
    else:
        d_gen_sum = m.get("vllm:request_generation_tokens_sum", 0.0) - prevm.get(
            "vllm:request_generation_tokens_sum", 0.0
        )
        d_dec_s = m.get("vllm:request_decode_time_seconds_sum", 0.0) - prevm.get(
            "vllm:request_decode_time_seconds_sum", 0.0
        )
    if d_gen_sum > 0:
        _vllm_done_at[port] = now
    if d_gen_sum > 0 and d_dec_s > 0:
        _vllm_ratio[port] = (now, d_gen_sum / d_dec_s)
    _r = _vllm_ratio.get(port)
    _running = int(m.get("vllm:num_requests_running", 0.0))
    _fresh = (now - _vllm_done_at.get(port, 0.0)) < 2.0
    dec_est = _r[1] if (_r and now - _r[0] < 120.0) else (win if win > 0 else 0.0)

    # ---- prefill：KV token 增速，扣掉 decode 自身带来的 KV 增长
    pre = 0.0
    if prev is not None and cap:
        dt = now - prev[0]
        if dt >= 0.05:
            d_kv = (kvp - prevm.get("vllm:kv_cache_usage_perc", 0.0)) * cap
            rate = d_kv / dt
            floor = max(2000.0, 2.0 * dec_est)   # decode 的块级抖动最高约 1.5k，必须压掉
            if rate > floor:
                old = _vllm_ema.get(port, rate)
                _vllm_ema[port] = old * 0.65 + rate * 0.35
                pre = max(0.0, _vllm_ema.get(port, 0.0) - dec_est)
            else:
                _vllm_ema[port] = 0.0

    # ---- 对外 decode：空闲或正在 prefill 都没有输出 token，必须归零
    if (_running == 0 and not _fresh) or pre > 0:
        dec = 0.0
    else:
        dec = dec_est

'''


def main():
    src = io.open(P, encoding="utf-8").read()
    i = src.find(START)
    j = src.find(END)
    if i < 0 or j < 0 or j < i:
        print("MARKER_NOT_FOUND", i, j)
        return 2
    shutil.copyfile(P, P + ".bak-live8-" + time.strftime("%Y%m%d-%H%M%S"))
    out = src[:i] + NEW + src[j:]
    io.open(P, "w", encoding="utf-8", newline="").write(out)
    print("patched: %d -> %d bytes" % (len(src), len(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
