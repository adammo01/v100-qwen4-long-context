#!/usr/bin/env python3
# 1M 上下文实测：分段递增填坑，测 prefill 衰减与检索准确率
import json, time, urllib.request, subprocess

BASE = "http://127.0.0.1:8083"

def post(payload, timeout=10800):
    body = json.dumps(payload).encode()
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    return d, time.time() - t0

def gpu():
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,power.draw",
                          "--format=csv,noheader,nounits"], capture_output=True, text=True).stdout
    return " / ".join(l.replace(",", "W 显存").strip() for l in out.strip().split("\n"))

def build_doc(n):
    seg = []
    for i in range(n):
        seg.append(f"第{i+1}条：编号{i+1:05d}，负责人 员{i+1}，入库{1000+i*3}件，"
                   f"合格率{95+i%5}%，存{i%12+1}号仓。")
    return "\n".join(seg)

print("=" * 68)
for n_seg in [3400, 8500]:
    doc = build_doc(n_seg)
    target = n_seg * 3 // 4
    probe = f"\n\n共{n_seg}条。只回答：第{target:05d}条的「入库」是多少件？只给数字。"
    payload = {"messages": [{"role": "user", "content": doc + probe}],
               "max_tokens": 32, "temperature": 0.2,
               "chat_template_kwargs": {"enable_thinking": False}}
    print(f"文档 {len(doc):,} 字符，约 {n_seg} 段，提交中...")
    try:
        d, dt = post(payload)
    except Exception as e:
        print(f"  失败: {type(e).__name__} {str(e)[:200]}")
        print(f"  显存/功耗: {gpu()}")
        continue
    u = d["usage"]
    pt = u["prompt_tokens"]
    ans = (d["choices"][0]["message"].get("content") or "").strip()
    expect = 1000 + (target - 1) * 3
    print(f"  prompt {pt:,} tok | {dt:.1f}s | prefill {pt/dt:,.0f} t/s | 显存 {gpu()}")
    print(f"  期望 {expect} / 回答「{ans[:40]}」→ {'✅' if str(expect) in ans else '❌'}")
    print()
