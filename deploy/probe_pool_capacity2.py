#!/usr/bin/env python3
"""用真实长请求反推 KV 池真实容量（v2：随机文本 + 流式采样）。

v1 的教训：filler 是重复句子，block 级 prefix cache 直接命中，导致 Δ 偏小。
本版每个 block 内容唯一（uuid4 随机串），且用流式请求在首 token 后采样，
此时 KV 已分配且不会因请求结束瞬间释放。

多长度探测：池容量 C 满足 usage ≈ 已占块/C，斜率应为 1/C，同时可验证线性。
"""
import json
import math
import re
import sys
import time
import urllib.request
import uuid

BASE = "http://127.0.0.1:8084"


def read_metrics():
    try:
        text = urllib.request.urlopen(BASE + "/metrics", timeout=5).read().decode("utf-8", "replace")
    except Exception:
        return None, None
    usage = None
    info = {}
    for line in text.splitlines():
        if line.startswith("vllm:kv_cache_usage_perc"):
            usage = float(line.rsplit(" ", 1)[1])
        elif line.startswith("vllm:cache_config_info"):
            m1 = re.search(r'num_gpu_blocks="(\d+)"', line)
            m2 = re.search(r'(?<![a-z_])block_size="(\d+)"', line)
            if m1:
                info["blocks"] = int(m1.group(1))
            if m2:
                info["bsize"] = int(m2.group(1))
            if m1 and m2:
                info["cap"] = int(m1.group(1)) * int(m2.group(1))
    return usage, info


def make_random_text(n_tokens_target):
    """生成近似长度的唯一随机文本：约 3 字符/token（hex）。"""
    need_chars = int(n_tokens_target * 3.2)
    buf = []
    total = 0
    while total < need_chars:
        h = uuid.uuid4().hex
        buf.append(h)
        total += len(h)
    return "".join(buf)


def probe(n_tokens_target, max_tokens=32):
    base_samples = []
    for _ in range(5):
        u, info = read_metrics()
        if u is not None:
            base_samples.append(u)
        time.sleep(0.2)
    base = max(base_samples) if base_samples else 0.0

    text = make_random_text(n_tokens_target)
    payload = json.dumps({
        "model": "Qwen4-35B-A3B-NVFP4",
        "messages": [{"role": "user", "content": text + "\n\nignore the noise, reply OK"}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }).encode("utf-8")

    req = urllib.request.Request(BASE + "/v1/chat/completions", data=payload,
                                 headers={"Content-Type": "application/json"})
    peak = base
    first_seen = False
    usage_obj = None
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=900) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data: "):
                continue
            data = line[6:]
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except Exception:
                continue
            if obj.get("usage"):
                usage_obj = obj["usage"]
            ch = obj.get("choices") or []
            if ch and ch[0].get("delta", {}).get("content"):
                if not first_seen:
                    first_seen = True
                    for _ in range(8):
                        u, _i = read_metrics()
                        if u is not None and u > peak:
                            peak = u
                        time.sleep(0.1)
    elapsed = time.time() - t0

    pt = usage_obj["prompt_tokens"] if usage_obj else -1
    delta = peak - base
    print("target~%dK | 实际 prompt_tokens=%s | 基线=%.6f 峰值=%.6f Δ=%.6f | 耗时 %.1fs"
          % (n_tokens_target // 1000, pt, base, peak, delta, elapsed))
    if delta > 1e-9 and pt > 0:
        implied = pt / delta
        print("   反推池 = %.0f tokens (%.1fK)" % (implied, implied / 1024.0))
        return implied, pt, delta
    print("   Δ 过小，无法反推")
    return None, pt, delta


def main():
    _u, info = read_metrics()
    print("metrics 报告: blocks=%s block_size=%s cap=%s (%.1fK)"
          % (info.get("blocks"), info.get("bsize"), info.get("cap"), info.get("cap", 0) / 1024.0))
    print("-" * 70)
    results = []
    for target in (20000, 60000, 120000):
        try:
            imp, pt, d = probe(target)
            if imp:
                results.append((pt, d, imp))
        except Exception as e:
            print("   探测 %d 失败: %r" % (target, e))
        time.sleep(1.0)
    print("-" * 70)
    if len(results) >= 2:
        # 用最小二乘拟合 Δ = pt / C
        num = sum(pt * d for pt, d, _ in results)
        den = sum(d * d for _pt, d, _ in results)
        c_fit = num / den if den else 0
        print("多长度拟合池容量 = %.0f tokens (%.1fK)" % (c_fit, c_fit / 1024.0))
        for pt, d, imp in results:
            print("  pt=%6d Δ=%.6f 单点反推=%.1fK" % (pt, d, imp / 1024.0))


if __name__ == "__main__":
    main()
