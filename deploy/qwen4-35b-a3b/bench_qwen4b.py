#!/usr/bin/env python3
# Qwen4 补充测试：reasoning_effort 对比、长上下文 prefill、显存/功耗峰值
import json, time, urllib.request, subprocess

BASE = "http://127.0.0.1:8083"

def post(payload, path="/v1/chat/completions", timeout=3600):
    body = json.dumps(payload).encode()
    req = urllib.request.Request(BASE + path, data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    return d, time.time() - t0

def gpu():
    out = subprocess.run(["nvidia-smi", "--query-gpu=index,memory.used,power.draw,utilization.gpu",
                          "--format=csv,noheader,nounits"], capture_output=True, text=True).stdout
    return [l.split(", ") for l in out.strip().split("\n")]

print("=" * 60)
print("① reasoning_effort 三档对比（同一问题，看 tg 速度差）")
q = "用两句话说明为什么天空是蓝色的。"
TEMPLATE_KW = {
    "off":  {"enable_thinking": False},
    "low":  {"reasoning_effort": "low"},
    "high": {"reasoning_effort": "high"},
}
for eff in ["off", "low", "high"]:
    payload = {"messages": [{"role": "user", "content": q}], "max_tokens": 600,
               "temperature": 1.0, "top_p": 0.95, "top_k": 20,
               "chat_template_kwargs": TEMPLATE_KW[eff]}
    d, dt = post(payload)
    u = d["usage"]; ct = u["completion_tokens"]
    msg = d["choices"][0]["message"]
    think = len(msg.get("reasoning_content") or "")
    ans = len(msg.get("content") or "")
    print(f"  effort={eff:<5} 输出 {ct:>4} tok / {dt:>6.2f}s = {ct/dt:>6.2f} t/s | thinking {think}字 / answer {ans}字")
    print(f"    answer: {(msg.get('content') or '')[:150].strip()}")

print()
print("=" * 60)
print("② 长上下文 prefill 速度（把中文长文喂进去，测 pp t/s）")
# 用一段真实风格的长文，重复拼接到约 16k 字符
seed = (
    "村口的老槐树有三百岁了。树下有块青石，被几代人的屁股磨得发亮。"
    "夏天晌午，蝉声能把人吵得睡不着，就有老人搬个小马扎坐在石头上，"
    "摇着蒲扇说旧事。说的多是五十年前那场大水，水漫过了祠堂的门槛，"
    "祖宗牌位漂出来，被下游的渔户捞起，用红布裹着送了回来。"
)
long_text = seed * 22   # 约 1.6 万字
print(f"  输入长度：{len(long_text)} 字符")
payload = {"messages": [{"role": "user",
                         "content": long_text + "\n\n上面这段文字反复出现，请回答：文中反复提到的树有几岁？只回答数字和单位。"}],
           "max_tokens": 64, "temperature": 0.3, "chat_template_kwargs": {"enable_thinking": False}}
d, dt = post(payload)
u = d["usage"]
pt, ct = u["prompt_tokens"], u["completion_tokens"]
print(f"  prompt {pt} tok / 总耗时 {dt:.2f}s → pp {pt/dt:.2f} t/s")
print(f"  回答：{(d['choices'][0]['message'].get('content') or '').strip()[:80]}")

print()
print("=" * 60)
print("③ 补测之前被截断的两个质量用例（max_tokens 1500）")
for name, qq in [
    ("七月流火", "解释「七月流火」的真实含义，并指出它常被误用成什么。要求200字以内。"),
    ("线性注意力", "Explain in 3 sentences why linear attention reduces KV cache size compared to full attention."),
]:
    payload = {"messages": [{"role": "user", "content": qq}], "max_tokens": 1500,
               "temperature": 1.0, "top_p": 0.95, "top_k": 20}
    d, dt = post(payload)
    u = d["usage"]
    msg = d["choices"][0]["message"]
    print(f"  【{name}】{u['completion_tokens']} tok / {dt:.2f}s = {u['completion_tokens']/dt:.2f} t/s")
    print(f"    {(msg.get('content') or '').strip()[:400]}")
    print()

print("=" * 60)
print("④ 显存 / 功耗峰值")
for row in gpu():
    print(f"  GPU{row[0]}: 显存 {int(row[1])/1024:.1f} GB / 32 GB, 功耗 {row[2]} W, 利用率 {row[3]}%")
