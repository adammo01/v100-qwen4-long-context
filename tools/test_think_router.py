#!/usr/bin/env python3
"""验证 think_router 规则层的判断准确率（人工标注样本）"""
import json
import sys

sys.path.insert(0, "/home/ubuntu/bin")
from think_router import decide


def mk_user(text):
    return {"model": "m", "messages": [{"role": "user", "content": text}]}


def mk_agent(task, tool_results, tools=None, steps=None):
    """构造 Agent 会话：task + 若干步工具调用与返回"""
    msgs = [
        {"role": "system", "content": "你是网页自动化助手。"},
        {"role": "user", "content": task},
    ]
    for i, (name, res) in enumerate(tool_results):
        cid = "c%d" % i
        msgs.append({"role": "assistant", "content": "",
                     "tool_calls": [{"id": cid, "type": "function",
                                     "function": {"name": name, "arguments": "{}"}}]})
        msgs.append({"role": "tool", "tool_call_id": cid, "content": res})
    body = {"model": "m", "messages": msgs}
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": n, "parameters": {}}}
                         for n in tools]
    return body


CASES = [
    # (名称, body, 期望 need_thinking)
    ("寒暄", mk_user("你好"), False),
    ("简单算术", mk_user("1+1=? 只给数字"), False),
    ("写函数-只给代码", mk_user("写一个 Python LRU 缓存类，只给代码，不要解释"), False),
    ("小改动", mk_user("把变量名 users 改一下，换成 user_list"), False),
    ("简单SQL", mk_user("表 orders(id,user_id,amount,created_at)，写 SQL 查每个用户最近一次订单金额，只给 SQL"), False),
    ("事实查询", mk_user("Python 的 GIL 是什么？"), False),

    ("问机制", mk_user("为什么 Python 的 GIL 会导致多线程无法并行执行 CPU 密集任务？从底层机制解释"), True),
    ("架构设计", mk_user("我要把单体服务拆成微服务，帮我设计架构并说清楚服务边界的取舍"), True),
    ("并发排障", mk_user("这段 Go 代码在并发下会死锁，帮我排查根因：var mu sync.Mutex  ..."), True),
    ("多步流程", mk_user("端到端流程：先从数据库导出数据，再清洗，最后生成报表并邮件发送"), True),

    # Agent 受阻（截图场景）
    ("UI受阻16步", mk_agent(
        "帮我注册账号，邀请码依次试三个",
        [("browser_fill", "已填入"), ("browser_fill", "已填入"),
         ("browser_click", "点击成功"),
         ("browser_get_state", "提示：邀请码无效或已使用。password 输入框 value 为空。"),
         ("browser_fill", "已填入"), ("browser_click", "点击成功"),
         ("browser_get_state", "提示：操作太频繁，请稍后再试。"),
         ("browser_click", "按钮被禁用（冷却中）"),
         ("browser_get_state", "弹窗已关闭，注册未成功。"),
         ("browser_open", "页面已加载"),
         ("browser_fill", "已填入"), ("browser_click", "点击成功"),
         ("browser_get_state", "提示：操作太频繁，请稍后再试。")],
        tools=["browser_fill", "browser_click", "browser_get_state",
               "browser_open", "http_post", "http_get", "finish_and_report"]), True),

    ("Agent顺利-单步", mk_agent(
        "帮我查一下这台机器的磁盘占用",
        [("shell_du", "45G / 232G")],
        tools=["shell_du", "shell_ls", "finish_and_report"]), False),
]


def main():
    ok = 0
    print("%-18s %-6s %-6s %-5s %s" % ("用例", "期望", "判定", "分数", "理由"))
    print("-" * 100)
    for name, body, want in CASES:
        need, reasons, score = decide(body)[:3]
        hit = (need == want)
        ok += hit
        print("%-18s %-6s %-6s %-5d %s" % (
            name,
            "思考" if want else "不思考",
            ("✓思考" if need else "✓不思考") if hit else ("✗思考" if need else "✗不思考"),
            score,
            "; ".join(reasons)[:60]))
    print("-" * 100)
    print("准确率 %d/%d = %.0f%%" % (ok, len(CASES), 100.0 * ok / len(CASES)))
    return 0 if ok == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(main())
