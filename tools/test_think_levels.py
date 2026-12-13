#!/usr/bin/env python3
"""思考档位的单元测试：注入结果是否符合设计，且不破坏客户端已有表态。"""
import json
import sys

sys.path.insert(0, "/home/ubuntu/bin")
import loopguard as lg


class Args:
    upstream = "http://127.0.0.1:8082"
    think_level = "off"


lg.ARGS = Args()


def mk(chars=400, mt=1000, **extra):
    b = {"model": "qwen3.8-27b",
         "messages": [{"role": "user", "content": "x" * chars}],
         "max_tokens": mt}
    b.update(extra)
    return b


def show(tag, b):
    return "%s | enable_thinking=%r effort=%r max_tokens=%r" % (
        tag, b.get("enable_thinking"), b.get("reasoning_effort"), b.get("max_tokens"))


fails = []


def check(name, cond, detail=""):
    print(("  PASS " if cond else "  FAIL ") + name + ("  " + detail if detail else ""))
    if not cond:
        fails.append(name)


print("=== 1. off 档：显式关思考 ===")
b = mk()
lv, why = lg.apply_think_level(b, "off")
print("  " + show(lv, b), "|", why)
check("启用 false", b.get("enable_thinking") is False)
check("无 effort", "reasoning_effort" not in b)

print("=== 2. low 档：注入 effort 且抬预算 ===")
b = mk(mt=800)
lv, why = lg.apply_think_level(b, "low")
print("  " + show(lv, b), "|", why)
check("档位=low", lv == "low")
check("effort=low", b.get("reasoning_effort") == "low")
check("预算抬到 2500", b.get("max_tokens") == 2500)

print("=== 3. low 档不压低已有预算 ===")
b = mk(mt=16384)
lg.apply_think_level(b, "low")
print("  " + show("low", b))
check("16384 不变", b.get("max_tokens") == 16384)

print("=== 4. high 档 ===")
b = mk()
lv, why = lg.apply_think_level(b, "high")
print("  " + show(lv, b), "|", why)
check("effort=xhigh", b.get("reasoning_effort") == "xhigh")

print("=== 5. 客户端已表态 -> 尊重 ===")
b = mk(enable_thinking=True)
lv, why = lg.apply_think_level(b, "low")
print("  " + show(lv, b), "|", why)
check("档位=client", lv == "client")
check("不改 effort", "reasoning_effort" not in b)

print("=== 6. auto 非受阻 -> off ===")
b = mk()
lv, why = lg.apply_think_level(b, "auto", forced=False)
print("  " + show(lv, b), "|", why)
check("档位=off", lv == "off")

print("=== 7. auto 受阻 -> low ===")
b = mk()
lv, why = lg.apply_think_level(b, "auto", forced=True)
print("  " + show(lv, b), "|", why)
check("档位=low", lv == "low")

print("=== 8. micro 长 prompt -> 降级 ===")
b = mk(chars=40000)   # ≈13300 tok
lv, why = lg.apply_think_level(b, "micro", fallback="low")
print("  " + show(lv, b), "|", why)
check("降级 low", lv == "low")
check("无注入消息", len(b["messages"]) == 1)

print("=== 9. prompt 估算 ===")
check("400 字符 ≈ 133 tok", 120 <= lg.est_prompt_tokens(mk(400)) <= 145,
      "得到 %d" % lg.est_prompt_tokens(mk(400)))

print("=== 10. micro 短 prompt -> 真请求 ===")
b = mk(chars=200, mt=800)
lv, why = lg.apply_think_level(b, "micro")
print("  " + show(lv, b), "|", why)
check("档位=micro 或降级", lv in ("micro", "off"))
if lv == "micro":
    check("注入了一条消息", len(b["messages"]) == 2)
    check("关掉后续思考", b.get("enable_thinking") is False)
    tail = b["messages"][-1]["content"]
    check("带思考原文", "你刚才的思考" in tail)
    print("  注入内容尾部:", tail[-120:].replace("\n", " "))

print()
if fails:
    print("失败 %d 项: %s" % (len(fails), fails))
    sys.exit(1)
print("全部通过")
