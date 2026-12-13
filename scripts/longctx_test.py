"""长上下文检索测试：构造约 N tokens 的 prompt，插 needle，测 prefill 速度与检索正确性

用服务端返回的 prompt_tokens 反推真实 token 密度，不靠猜。
"""
import json, re, sys, time, urllib.request

API = "http://192.168.1.53:8080/v1/chat/completions"
MODEL = "qwen3.8-27b"
TARGET = int(sys.argv[1]) if len(sys.argv) > 1 else 85000

LINE = "the memory bandwidth of the device is measured in gigabytes per second and it varies between cards. "
NEEDLE = "\nThe secret access code for the vault is exactly SEVEN-THREE-NINE-ONE-FOUR.\n"

# 先测密度：发一小段，看服务端报告的 prompt_tokens
probe = LINE * 50
req = urllib.request.Request(API, data=json.dumps({
    "model": MODEL, "messages": [{"role": "user", "content": probe + "\nSay hi"}], "max_tokens": 8
}).encode(), headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=300) as r:
    d = json.loads(r.read().decode())
base = d["usage"]["prompt_tokens"]
per_line = base / 50
print(f"密度标定: {base} tokens / 50 行 = {per_line:.1f} tokens/行")

lines = max(1, int(TARGET / per_line))
half = lines // 2
prompt = (LINE * half) + NEEDLE + (LINE * (lines - half)) + "\n\nWhat is the secret access code for the vault? Answer with only the code."

payload = {"model": MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 48}
req = urllib.request.Request(API, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
t0 = time.time()
with urllib.request.urlopen(req, timeout=1800) as r:
    d = json.loads(r.read().decode())
wall = time.time() - t0
u = d.get("usage", {})
content = d["choices"][0]["message"].get("content", "")
norm = content.replace("-", "").replace(" ", "").upper()
WORDS = {"SEVEN":"7","THREE":"3","NINE":"9","ONE":"1","FOUR":"4"}
digits = "".join(WORDS.get(w, w) for w in re.findall(r"[A-Z]+", norm))
hit = "73914" in digits or "73914" in norm or "SEVEN" in norm
print(f"prompt_tokens={u.get('prompt_tokens')} gen={u.get('completion_tokens')} wall={wall:.2f}s "
      f"→ prefill≈{u.get('prompt_tokens',0)/wall:.0f} tok/s")
print(f"答案: {content[:100]!r}")
print(f"needle 检索: {'HIT' if hit else 'MISS'}")
