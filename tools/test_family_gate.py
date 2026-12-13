# -*- coding: utf-8 -*-
"""策略层（family）闸门回归：判据不再依赖 has_http_tool，文案按有无换层手段分叉。

背景：2026-11-29 税务会话连续 32 步 browser/Bash 追 ref、零注入，因为判据里带了
`and has_http_tool(body)`。本测试锁死修正后的行为。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loopguard as L  # noqa: E402


def make_args():
    return argparse.Namespace(
        limit=3, family_limit=6, think_level="auto",
        gate_url="", gate_mode="off", gate_timeout=3,
        override_client="on",
    )


def make_body(fam_steps, tool_names):
    """构造：user 提问 + N 轮 (assistant tool_call -> tool result)。"""
    msgs = [{"role": "user", "content": "去电子税务局查 10 月的发票"}]
    for i in range(fam_steps):
        name = "Bash"
        msgs.append({
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "id": "call_%d" % i,
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": '{"command":"node scripts/mcpcall.js browser_click \'{\\"ref\\":\\"e%d\\"}\'"}' % (10000 + i),
                },
            }],
        })
        msgs.append({"role": "tool", "tool_call_id": "call_%d" % i,
                     "content": "ok"})
    return {
        "model": "qwen3.8-27b",
        "messages": msgs,
        "tools": [{"type": "function", "function": {"name": n, "parameters": {}}}
                  for n in tool_names],
        "enable_thinking": True,
    }


def run():
    L.ARGS = make_args()
    ok = 0
    total = 0

    def chk(name, cond, detail=""):
        nonlocal ok, total
        total += 1
        if cond:
            ok += 1
            print("  OK   %s" % name)
        else:
            print("  FAIL %s   %s" % (name, detail))

    # 1) 无 http 类工具，连续 6 步同一族 -> 必须注入
    L.STATE.clear()
    b = make_body(6, ["Bash", "Read", "Write"])
    act, info = L.check(b)
    chk("6 步同族 + 无 http 工具 => inject_family", act == "inject_family", "act=%s" % act)
    chk("info.has_http 为 False", info and info.get("has_http") is False)
    if info:
        hint = L.build_family_hint(info)["content"]
        chk("降级文案不含 http_post", "http_post" not in hint)
        chk("降级文案含「先检索」", "先检索" in hint)
        chk("降级文案含「压成单次执行」", "压成单次执行" in hint)
        chk("降级文案含步数与族名", "%d 步" % info["family_streak"] in hint and "Bash" in hint)

    # 2) 有 WebFetch -> 走换层文案
    L.STATE.clear()
    b = make_body(6, ["Bash", "WebFetch"])
    act, info = L.check(b)
    chk("6 步同族 + 有 WebFetch => inject_family", act == "inject_family", "act=%s" % act)
    chk("WebFetch 被认成换层手段", info and info.get("has_http") is True)
    if info:
        hint = L.build_family_hint(info)["content"]
        chk("换层文案含 http_post", "http_post" in hint)

    # 3) 有 http_post -> 换层文案
    L.STATE.clear()
    b = make_body(6, ["Bash", "http_post"])
    act, info = L.check(b)
    chk("http_post 被认成换层手段", info and info.get("has_http") is True)

    # 4) 只 5 步 -> 不触发
    L.STATE.clear()
    b = make_body(5, ["Bash", "Read"])
    act, info = L.check(b)
    chk("5 步同族 => pass", act == "pass", "act=%s" % act)

    # 5) 族被打断（中间换成 Read）-> 不触发
    L.STATE.clear()
    msgs = make_body(3, ["Bash"])["messages"]
    # 追加一轮 Read，再追加 3 轮 Bash
    msgs.append({"role": "assistant", "content": "",
                 "tool_calls": [{"id": "r1", "type": "function",
                                 "function": {"name": "Read", "arguments": "{}"}}]})
    msgs.append({"role": "tool", "tool_call_id": "r1", "content": "f"})
    for i in range(3):
        msgs.append({"role": "assistant", "content": "",
                     "tool_calls": [{"id": "b%d" % i, "type": "function",
                                     "function": {"name": "Bash",
                                                  "arguments": '{"command":"node x.js click e%d"}' % (900 + i)}}]})
        msgs.append({"role": "tool", "tool_call_id": "b%d" % i, "content": "ok"})
    b = {"messages": msgs, "tools": [{"type": "function", "function": {"name": "Bash"}}]}
    act, info = L.check(b)
    chk("族被打断后只有 3 步 => pass", act == "pass", "act=%s streak=%s" % (act, info and info.get("family_streak")))

    # 6) 同一调用连续 3 次（完全相同参数）-> inject（判据 A 仍优先）
    L.STATE.clear()
    msgs = [{"role": "user", "content": "x"}]
    same = {"role": "assistant", "content": "",
            "tool_calls": [{"id": "s", "type": "function",
                            "function": {"name": "Bash", "arguments": '{"command":"ls"}'}}]}
    for i in range(3):
        msgs.append(dict(same, tool_calls=[{"id": "s%d" % i, "type": "function",
                                            "function": {"name": "Bash", "arguments": '{"command":"ls"}'}}]))
        msgs.append({"role": "tool", "tool_call_id": "s%d" % i, "content": "same"})
    b = {"messages": msgs, "tools": [{"type": "function", "function": {"name": "Bash"}}]}
    act, info = L.check(b)
    chk("同一调用 3 次 => inject", act == "inject", "act=%s" % act)

    print()
    print("=== micro 改写后的判定（2026-11-29 第二个缺陷）===")

    # 7) 模拟 inject_thought：往 messages 末尾追加 role=user
    L.STATE.clear()
    b = make_body(6, ["Bash", "Read"])
    snap = list(b["messages"])
    L.inject_thought(b, "我打算先取 ref 再点")
    chk("inject_thought 确实追加了 user", b["messages"][-1]["role"] == "user")

    # 8) 用改写后的 body 直接判 -> 计数归零（这是缺陷本身，锁住它别回来）
    act_bad, info_bad = L.check(b)
    chk("不带快照时 family 归零（缺陷复现）",
        info_bad and info_bad.get("family_streak") == 0,
        "fs=%s" % (info_bad and info_bad.get("family_streak")))
    chk("不带快照时不再触发（说明快照是必需的）",
        act_bad == "pass", "act=%s" % act_bad)

    # 9) 传改写前的快照 -> 必须恢复触发
    L.STATE.clear()
    act_ok, info_ok = L.check(b, msgs=snap)
    chk("带快照 => inject_family", act_ok == "inject_family", "act=%s" % act_ok)
    chk("带快照 family_streak=6", info_ok and info_ok.get("family_streak") == 6,
        "fs=%s" % (info_ok and info_ok.get("family_streak")))

    print()
    print("=== 分级文案（防止同样的话重复 27 次被当噪声）===")

    def hint_for(fs, has_http=False, fam="Bash"):
        return L.build_family_hint({
            "family_streak": fs, "family": fam, "has_http": has_http,
            "preview": "Bash({...})", "count": 1, "hist_streak": 1,
            "req_count": 1, "total": 1, "session": "s",
        })["content"]

    h6 = hint_for(6)
    chk("6 步 => 标准版（含「先检索」）", "先检索" in h6 and "提示过两次" not in h6)
    h12 = hint_for(12)
    chk("12 步 => 加强版（含「提示过两次」）", "提示过两次" in h12)
    chk("12 步版不再重复罗列四条", "换一个工具" not in h12)
    h20 = hint_for(20)
    chk("20 步 => 强制版（要求卡点报告）",
        "卡点报告" in h20 and "停止当前方法" in h20)
    chk("20 步版写明提示轮数", "15 轮" in h20, h20[:120])
    chk("三档文案互不相同", len({h6, h12, h20}) == 3)
    chk("有 http 工具时 6 步走换层版", "http_post" in hint_for(6, has_http=True))
    chk("12 步不再区分 http（先检索优先）", "先在本地检索" in hint_for(12, has_http=True))

    print()
    print("%d/%d 通过" % (ok, total))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(run())
