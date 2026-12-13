#!/usr/bin/env python3
"""四臂对照：验证 loopguard 的上下文压缩是否破坏前缀缓存。

臂 A  直连 8082（无中间层），大工具输出 6KB
臂 B  走 8080（生产 loopguard，压缩 on），大工具输出 6KB
臂 C  走 8081（loopguard --ctx-compress off），大工具输出 6KB
臂 D  走 8080（压缩 on），小工具输出 300B（不触发压缩）

每臂用独立 system 前缀，避免互相污染缓存；各臂逐步交错发送以抵消引擎状态漂移。
判据：每一步 cached 应约等于上一步 prompt 长度，才算「纯追加」。
"""
import json
import time
import urllib.request

MODEL = "qwen3.8-27b"
STEPS = 7          # 至少 5 条工具消息才会触发 keep_last=4 的截断
BIG = 6000
SMALL = 300


def post(url, payload, timeout=600):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def filler(tag, n):
    unit = "%s 数据块；" % tag
    return (unit * (n // len(unit.encode()) + 1))[:n]


def system_msg(marker):
    return {"role": "system",
            "content": "[%s] 你是用于缓存测试的助手，只回复 ok。" % marker + "固定背景说明。" * 200}


def step_call(url, msgs):
    r = post(url, {"model": MODEL, "messages": msgs, "max_tokens": 8, "stream": False})
    u = r.get("usage") or {}
    pt = u.get("prompt_tokens") or 0
    ct = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return pt, ct


def append_turn(msgs, name, step, tool_chars):
    cid = "call_%s_%d" % (name, step)
    return msgs + [
        {"role": "assistant", "content": "",
         "tool_calls": [{"id": cid, "type": "function",
                         "function": {"name": "bash", "arguments": json.dumps({"cmd": "echo %d" % step})}}]},
        {"role": "tool", "tool_call_id": cid,
         "content": filler("S%d" % step, tool_chars) + "\n[step %d done]" % step},
    ]


ARMS = [
    ("A_direct_big", "http://127.0.0.1:8082/v1/chat/completions", BIG),
    ("B_proxy_big", "http://127.0.0.1:8080/v1/chat/completions", BIG),
    ("C_proxyoff_big", "http://127.0.0.1:8081/v1/chat/completions", BIG),
    ("D_proxy_small", "http://127.0.0.1:8080/v1/chat/completions", SMALL),
]


def main(only=None):
    arms = [a for a in ARMS if not only or a[0] in only]
    print("arms:", [a[0] for a in arms], flush=True)
    st = {}
    for name, url, n in arms:
        marker = "%s-%d" % (name, int(time.time() * 1000) % 1000000)
        st[name] = dict(msgs=[system_msg(marker), {"role": "user", "content": "开始，只回复 ok"}],
                        out=[], url=url, n=n)

    for step in range(STEPS):
        for name, url, n in arms:
            s = st[name]
            try:
                pt, ct = step_call(url, s["msgs"])
            except Exception as e:
                s["out"].append({"step": step, "err": "%s: %s" % (type(e).__name__, e)})
                continue
            s["out"].append({"step": step, "prompt": pt, "cached": ct})
            s["msgs"] = append_turn(s["msgs"], name, step, n)
            print("  %-16s step%d prompt=%-7d cached=%-7d fresh=%-7d %s"
                  % (name, step, pt, ct, pt - ct,
                     ("%.0f%%" % (100.0 * ct / pt)) if pt else "-"), flush=True)

    print("\n=== 汇总（cached 占比；越高说明前缀越完整） ===")
    print("  %-16s %6s %11s %11s %8s" % ("arm", "steps", "sum_prompt", "sum_cached", "hit%"))
    for name, url, n in arms:
        ok = [o for o in st[name]["out"] if "err" not in o]
        sp = sum(o["prompt"] for o in ok)
        sc = sum(o["cached"] for o in ok)
        print("  %-16s %6d %11d %11d %7.1f%%" % (name, len(ok), sp, sc, 100.0 * sc / max(sp, 1)))
        for o in st[name]["out"]:
            if "err" in o:
                print("       step%d ERR %s" % (o["step"], o["err"]))


if __name__ == "__main__":
    import sys
    main(sys.argv[1:] or None)
