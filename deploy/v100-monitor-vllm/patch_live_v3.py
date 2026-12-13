# -*- coding: utf-8 -*-
"""最近完成请求改为 60s 滚动窗口（TTFT 与完成数不同帧，按帧差会得 0）。"""
import io
import shutil
import sys
import time

P = "/home/ubuntu/v100-monitor/agent.py"

OLD_KEYS = '''    "vllm:time_to_first_token_seconds_sum",
    "vllm:request_prefill_time_seconds_sum",
    "vllm:request_decode_time_seconds_sum",'''
NEW_KEYS = '''    "vllm:time_to_first_token_seconds_sum",
    "vllm:time_to_first_token_seconds_count",
    "vllm:request_prefill_time_seconds_sum",
    "vllm:request_decode_time_seconds_sum",
    "vllm:request_prefill_time_seconds_count",
    "vllm:request_decode_time_seconds_count",'''

OLD_ACC_GLOBAL = '''_vllm_last = {}     # port -> (ts, dict)：最近完成请求，保持 60s 供页面读取'''
NEW_ACC_GLOBAL = '''_vllm_acc = {}      # port -> deque[(ts, {delta})]：60s 滚动窗口，算「最近完成请求」'''

OLD_BLOCK_START = '''    # ---- 最近完成请求（帧内完成数 >=1 才有意义）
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

    # 最近完成请求保持 60s：完成事件只在某一帧出现，否则页面一闪就没
    if recent is not None:
        _vllm_last[port] = (now, dict(recent))
        recent["age_s"] = 0.0
    else:
        _last = _vllm_last.get(port)
        if _last and now - _last[0] < 60.0:
            recent = dict(_last[1])
            recent["age_s"] = round(now - _last[0], 1)'''

NEW_BLOCK_START = '''    # ---- 最近完成请求：60s 滚动窗口
    # TTFT 在「首个 token」时计数、完成数在「请求结束」时计数，两者落在不同帧，
    # 按帧取差值会得到 ttft=0（实测踩过）。改用窗口累加，各自的 count 单独做分母。
    _AK = (
        "request_prompt_tokens_count",
        "request_prompt_tokens_sum",
        "time_to_first_token_seconds_sum",
        "time_to_first_token_seconds_count",
        "request_prefill_time_seconds_sum",
        "request_decode_time_seconds_sum",
        "request_generation_tokens_sum",
        "request_queue_time_seconds_sum",
    )
    acc = _vllm_acc.get(port)
    if acc is None:
        acc = _vllm_acc[port] = collections.deque(maxlen=180)
    _frame = {k: m.get("vllm:" + k, 0.0) - prevm.get("vllm:" + k, 0.0) for k in _AK}
    acc.append((now, _frame))
    while acc and now - acc[0][0] > 60.0:
        acc.popleft()
    _tot = {k: sum(x[1][k] for x in acc) for k in _AK}

    n_done = _tot["request_prompt_tokens_count"]
    recent = None
    if n_done >= 1:
        p_sum = _tot["request_prompt_tokens_sum"]
        pref_s = _tot["request_prefill_time_seconds_sum"]
        dec_s = _tot["request_decode_time_seconds_sum"]
        gen_sum = _tot["request_generation_tokens_sum"]
        ttft_s = _tot["time_to_first_token_seconds_sum"]
        ttft_c = _tot["time_to_first_token_seconds_count"]
        q_s = _tot["request_queue_time_seconds_sum"]
        last_done = 0.0
        for _ts, _fr in reversed(acc):
            if _fr["request_prompt_tokens_count"] > 0:
                last_done = _ts
                break
        recent = {
            "n": int(n_done),
            "ttft_ms": int(round(ttft_s / ttft_c * 1000.0)) if ttft_c > 0 else None,
            "queue_ms": int(round(q_s / n_done * 1000.0)),
            "prefill_tps": int(round(p_sum / pref_s)) if pref_s > 0 else None,
            "decode_tps": round(gen_sum / dec_s, 1) if dec_s > 0 else None,
            "prompt": int(p_sum / n_done),
            "gen": int(gen_sum / n_done),
            "age_s": round(now - last_done, 1) if last_done else None,
            "win_s": 60,
        }'''

OLD_EMA = "                _vllm_ema[port] = old * 0.55 + rate * 0.45"
NEW_EMA = "                _vllm_ema[port] = old * 0.65 + rate * 0.35"


def main():
    src = io.open(P, encoding="utf-8").read()
    bak = P + ".bak-live3-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copyfile(P, bak)
    miss = []
    for old, new in ((OLD_KEYS, NEW_KEYS), (OLD_ACC_GLOBAL, NEW_ACC_GLOBAL),
                     (OLD_BLOCK_START, NEW_BLOCK_START), (OLD_EMA, NEW_EMA)):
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
    for must in ("_vllm_acc", "ttft_c", "win_s", "0.65"):
        print("contains %-10s %s" % (must, must in src))
    return 0


if __name__ == "__main__":
    sys.exit(main())
