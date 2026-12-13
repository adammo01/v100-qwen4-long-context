#!/usr/bin/env python3
"""对比：状态粘滞（旧）vs 边沿触发+冷却（新）在同一段 20 步 Agent 会话上的思考频率

模拟真实场景：Agent 连续操作，工具返回逐步出现失败，然后一直持续同样的失败。
"""
import sys

sys.path.insert(0, "/home/ubuntu/bin")
from think_router import decide

# 一段 20 步的工具轨迹：(工具名, 返回内容)
TRACE = [
    ("browser_fill", "已填入"),
    ("browser_fill", "已填入"),
    ("browser_click", "点击成功"),
    ("browser_get_state", "弹窗已打开"),          # 一切正常
    ("browser_click", "点击成功"),
    ("browser_get_state", "提示：邀请码无效或已使用"),   # ← 第一次失败（新增）
    ("browser_fill", "已填入"),
    ("browser_click", "点击成功"),
    ("browser_get_state", "提示：操作太频繁，请稍后再试"),  # ← 第二种失败（新增）
    ("browser_click", "按钮被禁用（冷却中）"),           # ← 仍然同类失败
    ("browser_get_state", "提示：操作太频繁，请稍后再试"),
    ("browser_click", "按钮被禁用（冷却中）"),
    ("browser_get_state", "提示：操作太频繁，请稍后再试"),
    ("browser_open", "页面已加载"),
    ("browser_fill", "已填入"),
    ("browser_click", "点击成功"),
    ("browser_get_state", "提示：操作太频繁，请稍后再试"),
    ("browser_click", "按钮被禁用（冷却中）"),
    ("browser_get_state", "提示：操作太频繁，请稍后再试"),
    ("browser_click", "按钮被禁用（冷却中）"),
]

TOOLS = ["browser_fill", "browser_click", "browser_get_state",
         "browser_open", "http_post", "http_get", "finish_and_report"]
TASK = "帮我注册账号，邀请码依次试三个"


def build(n):
    """构造前 n 步的 messages"""
    msgs = [{"role": "user", "content": TASK}]
    for i in range(n):
        nm, res = TRACE[i]
        cid = "c%d" % i
        msgs.append({"role": "assistant", "content": "",
                     "tool_calls": [{"id": cid, "type": "function",
                                     "function": {"name": nm, "arguments": "{}"}}]})
        msgs.append({"role": "tool", "tool_call_id": cid, "content": res})
    return {"model": "m", "messages": msgs,
            "tools": [{"type": "function", "function": {"name": t, "parameters": {}}}
                      for t in TOOLS]}


def main():
    print("%-4s %-26s %-6s %-6s %s" % ("步", "最后一步结果", "旧(无状态)", "新(有状态)", "新-理由"))
    print("-" * 100)
    old_think = new_think = 0
    state = None
    for n in range(1, len(TRACE) + 1):
        body = build(n)
        # 旧行为：每次都是全新的判断（等价于没有状态）
        o, o_r, o_s, _ = decide(body, None)
        # 新行为：带上会话状态
        nw, n_r, n_s, state = decide(body, state)
        old_think += o
        new_think += nw
        last = TRACE[n - 1][1][:22]
        mark = ""
        if o != nw:
            mark = "★"
        print("%-4d %-26s %-6s %-6s %s %s" % (
            n, last,
            ("思考" if o else "-") + "(%d)" % o_s,
            ("思考" if nw else "-") + "(%d)" % n_s,
            "; ".join(n_r)[:44], mark))
    print("-" * 100)
    n = len(TRACE)
    print("旧（状态粘滞）：思考 %d/%d 步 = %.0f%%" % (old_think, n, 100.0 * old_think / n))
    print("新（边沿+冷却）：思考 %d/%d 步 = %.0f%%" % (new_think, n, 100.0 * new_think / n))
    if new_think:
        print("按实测每步 8.2s vs 21.0s 估算：")
        print("  旧总耗时 ≈ %.0fs" % (old_think * 21.0 + (n - old_think) * 8.2))
        print("  新总耗时 ≈ %.0fs" % (new_think * 21.0 + (n - new_think) * 8.2))
        print("  节省 ≈ %.0f%%" % (
            100.0 * (1 - (new_think * 21.0 + (n - new_think) * 8.2) /
                     (old_think * 21.0 + (n - old_think) * 8.2))))


if __name__ == "__main__":
    main()
