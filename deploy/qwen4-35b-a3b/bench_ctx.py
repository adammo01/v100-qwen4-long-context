#!/usr/bin/env python3
# Qwen4 长上下文压测：prefill 速度、KV 显存增长、跨段落检索准确性
import json, time, urllib.request, subprocess, sys

BASE = "http://127.0.0.1:8083"

def post(payload, timeout=7200):
    body = json.dumps(payload).encode()
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    return d, time.time() - t0

def gpu():
    out = subprocess.run(["nvidia-smi", "--query-gpu=index,memory.used,power.draw",
                          "--format=csv,noheader,nounits"], capture_output=True, text=True).stdout
    return out.strip().replace("\n", " | ")

# 构造带唯一标记的长文档：每段一个编号 + 一个虚构人名/数值，末尾问其中一段
def build_doc(n_seg):
    parts = []
    for i in range(n_seg):
        parts.append(
            f"第{i+1}条记录：编号 {i+1:04d}，负责人 员{i+1}（虚构名），"
            f"该批次入库 {1000 + i*7} 件，质检合格率 {95 + (i % 5)}%，"
            f"备注：这批货在{i%12 + 1}号仓，与上一批隔了两个货架。"
        )
    return "\n".join(parts)

print("=" * 62)
for n_seg, label in [(200, "约 12k 字符"), (600, "约 36k 字符"), (1400, "约 84k 字符")]:
    doc = build_doc(n_seg)
    # 埋一个只有中段才有的数字，测检索
    target = n_seg * 3 // 4
    probe = (f"\n\n上面共 {n_seg} 条记录。请只回答：第 {target:04d} 条记录的"
             f"「该批次入库」是多少件？只给数字。")
    payload = {"messages": [{"role": "user", "content": doc + probe}],
               "max_tokens": 64, "temperature": 0.2,
               "chat_template_kwargs": {"enable_thinking": False}}
    before = gpu()
    try:
        d, dt = post(payload)
    except Exception as e:
        print(f"{label}: 失败 {e}")
        print(f"   显存: {gpu()}")
        continue
    u = d["usage"]
    pt, ct = u["prompt_tokens"], u["completion_tokens"]
    ans = (d["choices"][0]["message"].get("content") or "").strip()
    expect = 1000 + (target - 1) * 7
    ok = str(expect) in ans
    print(f"{label}  prompt {pt:>6} tok | prefill {dt:>7.2f}s = {pt/dt:>7.2f} t/s | 显存 {gpu()}")
    print(f"   期望 {expect}，回答「{ans[:40]}」→ {'✅' if ok else '❌'}")
    print()

print("=" * 62)
print("当前服务最大上下文（启动参数 -c 16384，故超长会报错，仅记录实际能力）")
