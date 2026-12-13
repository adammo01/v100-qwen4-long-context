#!/usr/bin/env python3
"""
困难样本对比：规则层 vs JevStyle 0.8B
目标是找出**两者分歧**的样本，而不是刷分。
"""
import json
import subprocess
import sys
import time

sys.path.insert(0, "/home/ubuntu/bin")
from think_router import decide as rule_decide

BASE = "http://127.0.0.1:8765"

OPTIONS = {
    "deep": ("需要深度推理：任务涉及架构设计、根因排查、机制解释、多步规划，"
             "或者工具操作已连续失败、被频率限制、控件状态不配合，"
             "需要改变策略层（例如改用接口而不是继续点页面）才能推进"),
    "fast": ("可以直接作答：寒暄、事实查询、简单算术、小改动、写一小段代码，"
             "或按明确指令输出格式固定的内容，不需要多步推理"),
}


def mk_user(text, tools=None, ctx_msgs=None):
    msgs = []
    if ctx_msgs:
        msgs.extend(ctx_msgs)
    msgs.append({"role": "user", "content": text})
    b = {"model": "m", "messages": msgs}
    if tools:
        b["tools"] = [{"type": "function", "function": {"name": n, "parameters": {}}}
                      for n in tools]
    return b


# ── 困难/边界样本：故意设计成"容易判错" ──
CASES = [
    # (名称, body, 期望)
    # 短文本但难
    ("短-为啥慢", mk_user("为啥这么慢"), True),
    ("短-帮我看看", mk_user("帮我看下这个报错"), True),
    ("短-怎么改", mk_user("这个怎么改"), False),
    # 长文本但简单
    ("长-格式化", mk_user("把这个 JSON 转成 CSV，字段顺序 user_id,amount,created_at。"
                          + "数据：" + '{"user_id":1,"amount":9.9,"created_at":"2026-01-01"},' * 20), False),
    ("长-翻译", mk_user("把下面这段英文翻译成中文（只要译文）："
                        + "The quick brown fox jumps over the lazy dog. " * 15), False),
    # 看似排障实则简单
    ("报错-查码", mk_user("Python 报 KeyError: 'foo' 是什么意思？一句话"), False),
    ("报错-定位", mk_user("我的 FastAPI 服务在生产环境偶发 502，日志里只有 upstream timeout，帮我定位根因"), True),
    # 看似简单实则要推理
    ("算术-陷阱", mk_user("一个水池甲管6小时注满乙管4小时出水3小时排空，三管同开多久？说明推理过程"), True),
    ("SQL-优化", mk_user("这条 SQL 在千万级表上跑了 40 秒，帮我分析慢在哪并优化：SELECT ... FROM orders WHERE DATE(created_at)='2026-01-01'"), True),
    ("SQL-简单", mk_user("写 SQL 查 orders 表总行数，只给 SQL"), False),
    # 工具场景边界
    ("工具-一次成功", mk_user("帮我看下磁盘", tools=["shell_du", "finish_and_report"]), False),
    ("工具-两次失败", {
        "model": "m",
        "messages": [
            {"role": "user", "content": "帮我看下磁盘"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "shell_du", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "command not found"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "shell_du", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c2", "content": "command not found"},
        ],
        "tools": [{"type": "function", "function": {"name": n, "parameters": {}}}
                  for n in ["shell_du", "shell_df", "finish_and_report"]],
    }, True),
    # 无工具纯对话里的架构题
    ("纯对话-架构", mk_user("微服务拆分时，什么情况下应该把两个服务合并？给出判断标准"), True),
    ("纯对话-定义", mk_user("什么是幂等性"), False),
    # 要求格式但内容复杂
    ("格式-列表", mk_user("列出 HTTP 常见状态码及含义，表格形式"), False),
    ("格式-方案", mk_user("给我三个把单体拆微服务的迁移方案，每个说清风险和回滚策略"), True),
]


def summarize(body):
    """与 test_jev_router.py 一致的摘要逻辑（简化版）"""
    msgs = body.get("messages") or []
    lines = []
    for m in reversed(msgs):
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(seg.get("text", "") for seg in c if isinstance(seg, dict))
            lines.append("用户最新要求：%s" % str(c)[:600])
            break
    tools = [((t or {}).get("function") or {}).get("name")
             for t in (body.get("tools") or [])]
    tools = [t for t in tools if t]
    lines.append("可用工具 %d 个：%s" % (len(tools), ", ".join(tools[:12])) if tools
                 else "没有可用工具（纯对话）")
    tool_msgs = [m for m in msgs if isinstance(m, dict) and m.get("role") == "tool"]
    if tool_msgs:
        recent = [str(m.get("content"))[:180] for m in tool_msgs[-5:]]
        lines.append("最近 %d 步工具返回：%s" % (len(recent), " ｜ ".join(recent)))
    lines.append("会话消息数：%d" % len(msgs))
    return "\n".join(lines)


def main():
    from jev_style import JevStyle, choice
    rows = []
    with JevStyle(base_url=BASE, timeout=60.0) as model:
        for name, body, want in CASES:
            # 规则层
            r_need, r_reasons, r_score = rule_decide(body)[:3]
            # JevStyle
            t = time.time()
            try:
                res = model.decide(summarize(body), {"route": choice(
                    "这个请求需要开启深度推理（多花时间思考）吗？", OPTIONS)})
                p = float(res["answers"]["route"]["probabilities"].get("deep", 0))
            except Exception as e:
                p = -1
            dt = time.time() - t
            j_need = p >= 0.5
            rows.append((name, want, r_need, r_score, j_need, p, dt))

    print("%-16s %-6s %-10s %-10s %s" % ("用例", "期望", "规则层", "JevStyle", "分歧"))
    print("-" * 78)
    rule_ok = jev_ok = 0
    for name, want, rn, rs, jn, p, dt in rows:
        rule_ok += (rn == want)
        jev_ok += (jn == want)
        diff = ""
        if rn != jn:
            diff = "★分歧"
        elif rn != want:
            diff = "两者都错"
        print("%-16s %-6s %-10s %-10s %s" % (
            name,
            "思考" if want else "不思考",
            "%s(%d)" % ("思考" if rn else "不思考", rs),
            "%s(%.2f)" % ("思考" if jn else "不思考", p),
            diff))
    print("-" * 78)
    n = len(rows)
    print("规则层准确率 %d/%d = %.0f%%" % (rule_ok, n, 100.0 * rule_ok / n))
    print("JevStyle 准确率 %d/%d = %.0f%%" % (jev_ok, n, 100.0 * jev_ok / n))
    lat = sorted(r[6] for r in rows if r[6] > 0)
    if lat:
        print("JevStyle 延迟: 中位 %.2fs 最慢 %.2fs" % (lat[len(lat) // 2], lat[-1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
