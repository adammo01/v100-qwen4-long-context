#!/usr/bin/env python3
"""独立并发实测：把「总吞吐」和「单任务体验」分开量。

记录每路：TTFT、总墙钟、准确 completion_tokens、每路 tok/s
汇总：聚合吞吐、P50/P95 单路时长、加速比
"""
import argparse, json, threading, time, urllib.request, sys

PROMPT = (
    "用单个 HTML 文件写一个完整的「{theme}」小游戏，纯 JS + Canvas，"
    "必须包含：初始化、主循环、键盘控制、碰撞检测、计分、游戏结束与重开。"
    "要求代码完整可运行，不少于 500 行，不要省略任何函数体，不要写注释占位符。"
)


def one(url, idx, tokens, theme, results, timeout):
    rec = {"i": idx, "ttft": None, "wall": None, "ctok": 0, "deltas": 0,
           "chars": 0, "err": None, "finish": None}
    body = json.dumps({
        "model": "qwen3.8-27b",
        "messages": [{"role": "user", "content": PROMPT.format(theme=theme)}],
        "max_tokens": tokens,
        "temperature": 0.7,
        "stream": True,
        "stream_options": {"include_usage": True},
    }).encode()
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            buf = b""
            for raw in r:
                if not raw.startswith(b"data:"):
                    continue
                payload = raw[5:].strip()
                if payload == b"[DONE]":
                    break
                try:
                    obj = json.loads(payload)
                except Exception:
                    continue
                if obj.get("usage"):
                    rec["ctok"] = obj["usage"].get("completion_tokens") or rec["ctok"]
                for ch in obj.get("choices", []):
                    piece = (ch.get("delta") or {}).get("content") or ""
                    if piece:
                        if rec["ttft"] is None:
                            rec["ttft"] = time.time() - t0
                        rec["deltas"] += 1
                        rec["chars"] += len(piece)
                    if ch.get("finish_reason"):
                        rec["finish"] = ch["finish_reason"]
    except Exception as e:
        rec["err"] = "%s: %s" % (type(e).__name__, e)
    rec["wall"] = time.time() - t0
    if not rec["ctok"]:
        # spec decoding 下 delta 数严重少于真实 token，用字符估（中文/代码约 3.2 字符/token）
        rec["ctok_est"] = int(rec["chars"] / 3.2)
    results[idx] = rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8082/v1/chat/completions")
    ap.add_argument("--n", type=int, default=4)
    ap.add_argument("--tokens", type=int, default=800)
    ap.add_argument("--label", default="")
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args()

    themes = ["贪吃蛇", "打砖块", "俄罗斯方块", "飞机大战", "2048", "扫雷",
              "吃豆人", "五子棋", "弹球", "跳一跳", "推箱子", "连连看",
              "坦克大战", "躲避障碍", "跑酷", "消消乐", "乒乓球", "太空射击"]

    results = [None] * a.n
    ts = []
    t_start = time.time()
    for i in range(a.n):
        t = threading.Thread(target=one, args=(a.url, i, a.tokens,
                                              themes[i % len(themes)],
                                              results, a.timeout))
        t.start()
        ts.append(t)
    for t in ts:
        t.join()
    wall = time.time() - t_start

    ok = [r for r in results if r and not r["err"]]
    print("=" * 72)
    print("【%s】%s  n=%d  max_tokens=%d" % (a.label, a.url, a.n, a.tokens))
    print("=" * 72)
    for r in results:
        if not r:
            continue
        if r["err"]:
            print("  #%d  ERROR %s" % (r["i"], r["err"]))
            continue
        tok = r["ctok"] or r.get("ctok_est", 0)
        tps = tok / r["wall"] if r["wall"] else 0
        print("  #%d  TTFT=%6.2fs  墙钟=%6.2fs  tok=%5d  单路=%5.1f tok/s  "
              "finish=%s  deltas=%d chars=%d"
              % (r["i"], r["ttft"] or 0, r["wall"], tok, tps,
                 r["finish"], r["deltas"], r["chars"]))

    if ok:
        toks = [r["ctok"] or r.get("ctok_est", 0) for r in ok]
        ttfts = sorted(r["ttft"] or 0 for r in ok)
        walls = sorted(r["wall"] for r in ok)
        total = sum(toks)

        def pct(v, p):
            if not v:
                return 0
            k = max(0, min(len(v) - 1, int(round((len(v) - 1) * p))))
            return v[k]

        print("-" * 72)
        print("  成功 %d/%d   总 token=%d   总墙钟=%.2fs"
              % (len(ok), a.n, total, wall))
        print("  聚合吞吐 = %.1f tok/s   （总token ÷ 总墙钟，页面显示的就是这个）"
              % (total / wall if wall else 0))
        print("  单路速率 均值 = %.1f tok/s   加权 = %.1f tok/s"
              % (sum(r["ctok"] or r.get("ctok_est", 0) for r in ok) / len(ok)
                 / (sum(r["wall"] for r in ok) / len(ok)),
                 total / sum(r["wall"] for r in ok)))
        print("  TTFT      P50=%.2fs  max=%.2fs" % (pct(ttfts, .5), ttfts[-1]))
        print("  单路时长  P50=%.2fs  P95=%.2fs  max=%.2fs"
              % (pct(walls, .5), pct(walls, .95), walls[-1]))
        print("  ⚠ 用户主观感受 = 单路 P95 时长，不是聚合吞吐")
    print("=" * 72)


if __name__ == "__main__":
    main()
