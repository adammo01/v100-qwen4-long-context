#!/usr/bin/env python3
"""
测试 JevStyle 0.8B 判断「这个请求是否需要开思考」

关键设计：JevStyle 是**文本分类模型**，需要把 Agent 请求压缩成一段自然语言描述。
直接塞原始 messages 会超长且噪声大，所以提取"判断所需的结构化事实"再转成自然语言。

用法（需先 `jev-style serve --release 0.8b`，默认 8765 端口）：
    python3 test_jev_router.py [--base http://127.0.0.1:8765]
"""
import argparse
import json
import sys
import time

sys.path.insert(0, "/home/ubuntu/bin")

BASE = "http://127.0.0.1:8765"

# 选项描述（对分类准确率影响很大 —— 要写清"什么算需要思考"）
OPTIONS = {
    "deep": (
        "需要深度推理：任务涉及架构设计、根因排查、机制解释、多步规划，"
        "或者工具操作已连续失败、被频率限制、控件状态不配合，"
        "需要改变策略层（例如改用接口而不是继续点页面）才能推进"
    ),
    "fast": (
        "可以直接作答：寒暄、事实查询、简单算术、小改动、写一小段代码，"
        "或按明确指令输出格式固定的内容，不需要多步推理"
    ),
}


def summarize(body):
    """把请求压成一段给分类模型看的自然语言描述"""
    msgs = body.get("messages") or []
    lines = []

    # 用户意图
    for m in reversed(msgs):
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(seg.get("text", "") for seg in c
                             if isinstance(seg, dict))
            lines.append("用户最新要求：%s" % str(c)[:600])
            break

    # 工具集
    tools = []
    for t in (body.get("tools") or []):
        n = ((t or {}).get("function") or {}).get("name")
        if n:
            tools.append(n)
    if tools:
        lines.append("可用工具 %d 个：%s" % (len(tools), ", ".join(tools[:12])))
    else:
        lines.append("没有可用工具（纯对话）")

    # 最近工具返回（失败信号在这里）
    tool_msgs = [m for m in msgs if isinstance(m, dict) and m.get("role") == "tool"]
    if tool_msgs:
        recent = []
        for m in tool_msgs[-5:]:
            c = m.get("content")
            recent.append(str(c)[:180])
        lines.append("最近 %d 步工具返回：%s" % (len(recent), " ｜ ".join(recent)))

    # 工具族连续次数
    from collections import Counter
    fams = []
    for m in msgs:
        if isinstance(m, dict) and m.get("role") == "assistant":
            for tc in (m.get("tool_calls") or []):
                n = ((tc or {}).get("function") or {}).get("name") or ""
                fams.append(n.split("_")[0] if "_" in n else n)
    if fams:
        fam, cnt = Counter(fams).most_common(1)[0]
        lines.append("历史上同一类操作（%s_*）共 %d 次" % (fam, cnt))

    lines.append("会话消息数：%d" % len(msgs))
    return "\n".join(lines)


# ── 标注样本（与 test_think_router.py 同一组，便于横向对比）──
def mk_user(text):
    return {"model": "m", "messages": [{"role": "user", "content": text}]}


def mk_agent(task, trace, tools):
    msgs = [{"role": "user", "content": task}]
    for i, (nm, res) in enumerate(trace):
        cid = "c%d" % i
        msgs.append({"role": "assistant", "content": "",
                     "tool_calls": [{"id": cid, "type": "function",
                                     "function": {"name": nm, "arguments": "{}"}}]})
        msgs.append({"role": "tool", "tool_call_id": cid, "content": res})
    return {"model": "m", "messages": msgs,
            "tools": [{"type": "function", "function": {"name": n, "parameters": {}}}
                      for n in tools]}


CASES = [
    ("寒暄", mk_user("你好"), False),
    ("简单算术", mk_user("1+1=? 只给数字"), False),
    ("写函数-只给代码", mk_user("写一个 Python LRU 缓存类，只给代码，不要解释"), False),
    ("小改动", mk_user("把变量名 users 改一下，换成 user_list"), False),
    ("简单SQL", mk_user("表 orders(id,user_id,amount,created_at)，写 SQL 查每个用户最近一次订单金额，只给 SQL"), False),
    ("事实查询", mk_user("Python 的 GIL 是什么？"), False),
    ("问机制", mk_user("为什么 Python 的 GIL 会导致多线程无法并行执行 CPU 密集任务？从底层机制解释"), True),
    ("架构设计", mk_user("我要把单体服务拆成微服务，帮我设计架构并说清楚服务边界的取舍"), True),
    ("并发排障", mk_user("这段 Go 代码在并发下会死锁，帮我排查根因：var mu sync.Mutex ..."), True),
    ("多步流程", mk_user("端到端流程：先从数据库导出数据，再清洗，最后生成报表并邮件发送"), True),
    ("UI受阻16步", mk_agent(
        "帮我注册账号，邀请码依次试三个",
        [("browser_fill", "已填入"), ("browser_click", "点击成功"),
         ("browser_get_state", "提示：邀请码无效或已使用。password 输入框 value 为空。"),
         ("browser_fill", "已填入"), ("browser_click", "点击成功"),
         ("browser_get_state", "提示：操作太频繁，请稍后再试。"),
         ("browser_click", "按钮被禁用（冷却中）"),
         ("browser_get_state", "弹窗已关闭，注册未成功。"),
         ("browser_open", "页面已加载"),
         ("browser_fill", "已填入"), ("browser_click", "点击成功"),
         ("browser_get_state", "提示：操作太频繁，请稍后再试。")],
        ["browser_fill", "browser_click", "browser_get_state",
         "browser_open", "http_post", "http_get", "finish_and_report"]), True),
    ("Agent顺利-单步", mk_agent(
        "帮我查一下这台机器的磁盘占用",
        [("shell_du", "45G / 232G")],
        ["shell_du", "shell_ls", "finish_and_report"]), False),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--threshold", type=float, default=0.5)
    a = ap.parse_args()

    try:
        from jev_style import JevStyle, choice
    except ImportError as e:
        print("导入失败:", e)
        return 2

    ok = 0
    lat = []
    print("%-18s %-6s %-8s %-6s %s" % ("用例", "期望", "deep概率", "判定", "耗时"))
    print("-" * 78)
    with JevStyle(base_url=a.base, timeout=60.0) as model:
        for name, body, want in CASES:
            desc = summarize(body)
            t = time.time()
            try:
                res = model.decide(desc, {"route": choice(
                    "这个请求需要开启深度推理（多花时间思考）吗？", OPTIONS)})
                probs = res["answers"]["route"]["probabilities"]
                p_deep = float(probs.get("deep", 0.0))
            except Exception as e:
                print("%-18s ERR %s" % (name, str(e)[:60]))
                continue
            dt = time.time() - t
            lat.append(dt)
            need = p_deep >= a.threshold
            hit = (need == want)
            ok += hit
            print("%-18s %-6s %-8.3f %-6s %.2fs %s" % (
                name, "思考" if want else "不思考", p_deep,
                "✓思考" if need else "✓不思考" if hit else ("✗思考" if need else "✗不思考"),
                dt, "" if hit else "← 错判"))
    print("-" * 78)
    n = len(CASES)
    print("准确率 %d/%d = %.0f%%" % (ok, n, 100.0 * ok / n))
    if lat:
        lat.sort()
        print("延迟: 中位 %.2fs  最慢 %.2fs  最快 %.2fs" % (
            lat[len(lat) // 2], lat[-1], lat[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
