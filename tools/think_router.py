#!/usr/bin/env python3
"""
think_router - 判断一个请求是否值得开思考（零依赖规则版）

依据：
  - 实测（tools/test_strategy_switch.py，3/3 稳定）：简单编码/算术题开思考只变慢，
    答案还更短；但 Agent 受阻需要换策略时，开思考才能跳出局部最优。
  - 论文 arxiv 2611.11581：恢复能力取决于"错误信息的投递方式"，可在推理边界工程化。

用法：
    from think_router import decide
    need, reason, score = decide(body)

返回 (need_thinking: bool, reasons: list[str], score: int)
"""
import hashlib
import re

# 越难越高
HARD_PATTERNS = [
    (r"为什么|原理|本质|机制|底层|深层|论证|证明|推导|推理过程|说明过程|给出推导", 3, "问机制/原理"),
    (r"架构|设计|重构|迁移|优化|调优|方案|对比|取舍|选型", 3, "架构/方案类"),
    (r"并发|分布式|一致性|事务|死锁|竞态|内存泄漏|性能|瓶颈", 2, "系统性问题"),
    (r"多步|分步|步骤|流程|全流程|端到端|先.{0,6}再.{0,6}最后", 2, "多步任务"),
    (r"定位|根因|排查|复现|诊断|调试|追溯|为什么会|怎么导致", 2, "排障/定位"),
    (r"报错|异常|错误|失败|崩了|挂掉", 1, "弱报错"),
]

# 越像小事越低
EASY_PATTERNS = [
    (r"^(你好|hi|hello|在吗|谢谢|好的|ok)[\s!！。.]*$", -3, "寒暄"),
    (r"(是什么|多少|几个|谁|哪里|哪年|什么时候)[？?]?\s*$", -1, "事实查询"),
    (r"改一下|换成|删掉|加上|重命名|格式化", -1, "小改动"),
    (r"一句话|简短|随便说|简要|只回答|只给数字", -1, "要求极简回答"),
]

# 失败/受阻信号：出现即强烈提示需要思考
# 冷却上限：同一会话连续思考这么多次且无新增失败，就强制停
MAX_THINK_STREAK = 2

STUCK_PATTERNS = [
    r"太频繁|频率限制|限流|429|rate.?limit",
    r"无效|已使用|过期|不匹配|校验失败",
    r"禁用|冷却|不可用|无法点击|被拦截",
    r"未启动|未就绪|还在加载|超时|timeout",
    r"错误|失败|error|exception|traceback",
    r"没填|为空|empty",
]


def _text_of(body):
    """把 messages 里最近几轮的可读文本拼起来（工具返回也算，失败信号在里面）"""
    msgs = body.get("messages") or []
    parts = []
    # 用户最新意图
    for m in reversed(msgs):
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, str):
                parts.append(c)
            elif isinstance(c, list):
                for seg in c:
                    if isinstance(seg, dict) and seg.get("type") == "text":
                        parts.append(seg.get("text") or "")
            break
    # 最近 8 条工具返回（找失败信号）
    tool_msgs = [m for m in msgs if isinstance(m, dict) and m.get("role") == "tool"]
    for m in tool_msgs[-8:]:
        c = m.get("content")
        if isinstance(c, str):
            parts.append(c[:500])
    # 系统提示（有的会写明可用的替代手段）
    for m in msgs[:1]:
        if isinstance(m, dict) and m.get("role") == "system":
            c = m.get("content")
            if isinstance(c, str):
                parts.append(c[:500])
    return "\n".join(parts)


def _tool_names(body):
    out = []
    for t in (body.get("tools") or []):
        fn = (t or {}).get("function") or {}
        n = fn.get("name")
        if n:
            out.append(n.lower())
    return out


def _has_http_tool(body):
    for n in _tool_names(body):
        if n.startswith(("http", "fetch", "request", "curl", "api")) or "http" in n:
            return True
    return False


def fail_signature(body):
    """最近 3 条工具返回里命中的失败类别 + 内容指纹。

    用途：区分「**新出现的**失败」和「一直存在的旧失败」。
    实测教训：按"最近 5 步有无失败"判，Agent 会话一旦出过错，
    后面每一步都会被判受阻 → 全程开思考 → 每步 8.2s 变 21.0s（2.6 倍）。
    改成比较签名，只有**新增失败**才算强信号。
    """
    msgs = body.get("messages") or []
    tool_msgs = [m for m in msgs if isinstance(m, dict) and m.get("role") == "tool"]
    recent = tool_msgs[-3:]
    hits = set()
    for m in recent:
        c = str(m.get("content") or "")[:400]
        for i, p in enumerate(STUCK_PATTERNS):
            if re.search(p, c, re.I):
                hits.add(i)
    # ⚠️ 只用"失败类别集合"，**不要**混入内容 hash。
    # 混入 hash 会导致每步消息都不同 → 永远判"新增" → 冷却永不生效（实测踩过）。
    return ",".join(str(i) for i in sorted(hits))


def decide(body, prev=None):
    """返回 (need_thinking, reasons, score, new_state)

    prev: 上一次的 state（可 None）
          {"fail_sig": str, "think_streak": int}
    new_state: 供下次调用传回
    """
    score = 0
    reasons = []
    text = _text_of(body)
    msgs = body.get("messages") or []
    tools = _tool_names(body)
    prev = prev or {}
    prev_sig = prev.get("fail_sig")
    prev_streak = int(prev.get("think_streak") or 0)

    # 1) 语义难度 —— **只在会话初期判一次**
    #    用户最初那句需求里的"定位/架构/证明"是持久的；若每步都算，
    #    整个会话会恒定 score>=2 → 全程思考（实测踩过）。执行中只该看状态。
    early = len(msgs) <= 8
    for pat, w, why in HARD_PATTERNS:
        if re.search(pat, text, re.I):
            if early:
                score += w
                reasons.append("+%d %s" % (w, why))
            else:
                reasons.append("0 %s(执行中不重复计分)" % why)
    for pat, w, why in EASY_PATTERNS:
        if re.search(pat, text, re.I | re.M):
            score += w
            reasons.append("%d %s" % (w, why))

    # 2) 受阻信号：**边沿触发**，只有新增失败才算
    cur_sig = fail_signature(body)
    new_fail = False
    if cur_sig != prev_sig:
        hit_n = len([x for x in cur_sig.split(",") if x])
        if hit_n:
            new_fail = True
            w = 3 if hit_n >= 2 else 2
            score += w
            reasons.append("+%d 新增受阻信号(%d类)" % (w, hit_n))
        else:
            reasons.append("0 失败信号已消失" if prev_sig else "0 无失败信号")
    else:
        # 同样的失败还在，不再重复加分（这是修 2.6 倍延迟的关键）
        reasons.append("0 失败与上次相同(不重复计分)")

    # 3) 结构特征：**不再用「长会话」「工具数多」加分**
    #    实测这两个是 Agent 常态，越到后面越必然触发 → 全程思考。
    #    只在「工具多但消息很少」（刚开局就要选策略）时轻加。
    if len(tools) >= 6 and len(msgs) <= 6:
        score += 1
        reasons.append("+1 开局工具多(%d)，需选策略" % len(tools))

    # 4) 同一工具族连续（真正的卡死信号，保留）
    from collections import Counter
    assist = [m for m in msgs if isinstance(m, dict) and m.get("role") == "assistant"]
    fams = []
    for m in assist[-8:]:
        for tc in (m.get("tool_calls") or []):
            fn = (tc or {}).get("function") or {}
            n = (fn.get("name") or "")
            fams.append(n.split("_")[0] if "_" in n else n)
    fam_stuck = False
    if fams:
        top, cnt = Counter(fams).most_common(1)[0]
        # 连续用同一类工具本身不是问题（正常 Agent 也会），
        # **必须是"连续 + 有新增失败"才算卡死**，否则一旦触发就永久加分。
        if cnt >= 5 and new_fail:
            score += 2
            fam_stuck = True
            reasons.append("+2 同族连续 %d 次(%s)且新增失败" % (cnt, top))

    # 5) 纯代码片段且要求"只给代码"：不需要思考
    if re.search(r"只给(代码|SQL|数字)|不要解释", text):
        score -= 1
        reasons.append("-1 明确要求简短输出")

    need = score >= 2

    # 6) 冷却：连续思考过多且没有新证据 → 强制关
    #    防止"一个会话从头思考到尾"
    if need and prev_streak >= MAX_THINK_STREAK and cur_sig == prev_sig:
        need = False
        reasons.append("冷却：已连续思考 %d 次且无新增失败" % prev_streak)

    new_streak = (prev_streak + 1) if need else 0
    # new_fail / fam_stuck 必须**显式交出去**，不能只留在 reasons 字符串里：
    # 上层要靠它决定「升到哪个档」——受阻是唯一值得付 high 代价的时刻。
    return need, reasons, score, {"fail_sig": cur_sig, "think_streak": new_streak,
                                  "new_fail": new_fail, "fam_stuck": fam_stuck}


if __name__ == "__main__":
    import json
    import sys
    body = json.load(sys.stdin)
    need, reasons, score = decide(body)
    print(json.dumps({"need_thinking": need, "score": score, "reasons": reasons},
                     ensure_ascii=False, indent=1))
