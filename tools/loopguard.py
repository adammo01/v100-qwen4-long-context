#!/usr/bin/env python3
"""
loopguard - 重复 tool_call 检测与纠正代理（零依赖，仅标准库）

背景：arxiv 2611.11581 证明"失败后重试/纠正/停止"取决于错误信息的投递方式，
      在推理边界加恢复层，7-8B 模型成功率 +14.2 分。本代理实现该层。

机制：
  1. 观察每个会话最后一条 assistant 的 tool_calls 签名 (name + arguments)
  2. 连续 REPEAT_LIMIT 次完全相同 -> 判定卡住
  3. 在转发前向 messages 追加一条 user 消息，明确告知"已重复 N 次、必须换策略或报告卡住"
  4. 全程记录到日志，便于复盘

用法：
  python3 loopguard.py --port 8081 --upstream http://127.0.0.1:8080 --limit 3
  然后把客户端的 base_url 指向 http://127.0.0.1:8081
"""
import argparse
import hashlib
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ARGS = None
LOCK = threading.Lock()
STATE = {}
LOG_PATH = os.path.expanduser("~/logs/loopguard.jsonl")


def log(rec):
    try:
        d = os.path.dirname(LOG_PATH)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def session_key(body):
    msgs = body.get("messages") or body.get("input") or []
    parts = []
    for m in msgs[:2]:
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, (list, dict)):
            c = json.dumps(c, ensure_ascii=False, sort_keys=True)
        parts.append("%s:%s" % (m.get("role"), c))
    if not parts:
        return "empty"
    return hashlib.sha256("|".join(parts).encode("utf-8", "replace")).hexdigest()[:16]


# ── 思考档位 ────────────────────────────────────────────────────────────────
# 实测（tools/measure_effort*.py，同机同模型）：
#   off    思考 0            KeyError 题两次里错一次（正确性有方差）
#   micro  思考约 120 tok     2-4s，两次都判对
#   low    reasoning_effort   思考 200-3000 tok 波动，7-22s
#   high   xhigh             思考 3000+ tok，常把输出预算烧光、答案为空
# 模板只认 none/low/medium/xhigh；minimal/high/max 会返回 400。
MICRO_BUDGET = 120          # 两段式第一段只买这么多 token 的思考
# 曾设 4096：两段式在长 prompt 上要重新 prefill（实测 +8.66s），当时为了省时间禁掉了。
# 但对照实测后改观：同一道 30K 上下文的工程判断题，off 命中 0/4、low 命中 4/4 但花 87s，
# micro 两段式约 25s —— 仍是 low 的 1/3 价格。既然要「聪明」，这 8 秒不该省。
# 上限取 32768：再长（2×prefill > 38s）就不如直接 low 了，因为 low 的思考质量更高。
MICRO_MAX_PROMPT_TOK = 32768
THINK_MIN_OUTPUT = 2500     # low 档给答案留的最低预算，否则思考会吃光 max_tokens
THINK_MIN_OUTPUT_HIGH = 4000  # xhigh 实测吃 3400 token 思考，2500 不够
MAX_HIGH_STREAK = 2         # 同一会话连续 high 上限：一直报错时不至于每步 90s

# 档位强弱，用于「取较强者」合并（客户端指定为特殊值，不参与比较）
LEVEL_RANK = {"off": 0, "micro": 1, "low": 2, "high": 3}


def est_prompt_tokens(body):
    """粗估 prompt token（字符/3）。只用于选档，不要求精确。"""
    n = 0
    for m in (body.get("messages") or []):
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, str):
            n += len(c)
        elif isinstance(c, list):
            for part in c:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    n += len(part["text"])
    n += len(json.dumps(body.get("tools") or [], ensure_ascii=False))
    return int(n / 3)


def guard_output_budget(body, level="low"):
    """开思考前把 max_tokens 抬到最低线，避免思考吃光预算后答案为空。

    分级：xhigh 实测吃 3400 token 思考，2500 的预算会让它交出空答案（踩过）。
    """
    floor = THINK_MIN_OUTPUT_HIGH if level == "high" else THINK_MIN_OUTPUT
    mt = body.get("max_tokens")
    if isinstance(mt, int) and mt < floor:
        body["max_tokens"] = floor
        return mt
    return None


def micro_think(body):
    """两段式微思考：先花 MICRO_BUDGET token 买一段短思考，返回其正文。

    fail-open：任何异常都返回空串，调用方按「不思考」继续。
    """
    try:
        b1 = {k: v for k, v in body.items()
              if k not in ("stream", "stream_options", "reasoning_effort")}
        b1["max_tokens"] = MICRO_BUDGET
        b1["enable_thinking"] = True
        b1["stream"] = False
        # 第一段的 120 token 是用来「想」的。留着 tools 会让模型把预算花在产出
        # tool_calls 上（实测思考里出现「必须先调用工具」），想的部分就被挤掉了。
        # tool_choice=none 只禁调用权，工具清单仍在上下文里供它参考。
        if b1.get("tools"):
            b1["tool_choice"] = "none"
        payload = json.dumps(b1, ensure_ascii=False).encode("utf-8")
        req = Request(ARGS.upstream.rstrip("/") + "/v1/chat/completions",
                      data=payload,
                      headers={"Content-Type": "application/json"},
                      method="POST")
        with urlopen(req, timeout=90) as r:
            obj = json.loads(r.read())
        msg = ((obj.get("choices") or [{}])[0].get("message") or {})
        thought = msg.get("reasoning_content") or msg.get("reasoning") or ""
        return thought[:3000]
    except Exception as e:
        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "event": "micro_error", "err": "%s: %s" % (type(e).__name__, str(e)[:160])})
        return ""


def normalize_tool_content(body):
    """把 role=tool 的 content 强制降维成字符串。

    ⚠️ 为什么必须在这里做（2026-11-28 对照实验 tools/probe_toolcontent.py）：
      tool 消息 content 传数组或 null 时，ninfer 直接返回
        400 {"message":"tool messages must contain string content",
             "type":"invalid_request_error","param":"messages"}
      而且这条校验发生在打 `[req N]` 日志**之前** —— 引擎日志里一条痕迹都没有，
      二进制里也搜不到该字符串（只有 "function tool_calls must contain string
      arguments" 这类同族文案），所以极易误判成客户端问题或"网络故障"。

    多种客户端（含本机 Agent）会把工具结果序列化成
    [{"type":"text","text":...}]，多模态时还会塞图片块。本引擎只收字符串，
    这里做等价降维，让请求能过：
      数组 → 拼接其中文本，图片/其他块换成可读占位
      None → ""
      其他 → JSON 字符串
    返回被修正的条目（空表示无需改动），供上层留痕。
    """
    msgs = body.get("messages")
    if not isinstance(msgs, list):
        return []
    # tool_call_id → 工具名，留痕时能直接看出是哪个工具产出的
    names = {}
    for m in msgs:
        if not isinstance(m, dict):
            continue
        for tc in (m.get("tool_calls") or []):
            if isinstance(tc, dict) and tc.get("id"):
                names[tc["id"]] = (tc.get("function") or {}).get("name")

    fixed = []
    for idx, m in enumerate(msgs):
        if not isinstance(m, dict) or m.get("role") != "tool":
            continue
        c = m.get("content")
        if isinstance(c, str):
            continue
        if c is None:
            m["content"] = ""
            kind = "null"
        elif isinstance(c, list):
            parts = []
            for p in c:
                if isinstance(p, str):
                    parts.append(p)
                elif isinstance(p, dict):
                    if isinstance(p.get("text"), str):
                        parts.append(p["text"])
                    elif p.get("type") in ("image_url", "image", "input_image"):
                        parts.append("[图片已省略：本引擎不接受 tool 消息里的图片]")
                    else:
                        parts.append("[%s 已省略]" % (p.get("type") or "非文本块"))
                else:
                    parts.append(str(p))
            m["content"] = "\n".join(parts)
            kind = "list(%d)" % len(c)
        else:
            m["content"] = json.dumps(c, ensure_ascii=False)
            kind = type(c).__name__
        fixed.append({"idx": idx, "tool": names.get(m.get("tool_call_id")),
                      "from": kind, "len": len(m["content"])})
    return fixed


def normalize_message_shapes(body):
    """把客户端常见的非标准消息结构，降维成 ninfer 唯一接受的形式。

    四种都在 tools/probe_struct.py 里直连 8082 实测过，全部返回 400，
    而且校验发生在打 `[req N]` 日志**之前** —— 引擎日志零痕迹，只能从错误文案反推：
      1. tool.content 非字符串            → tool messages must contain string content
      2. tool_calls[].arguments 非字符串  → function tool_calls must contain string arguments
      3. assistant.reasoning_content 非字符串 → ... must be a string
      4. tool 缺 tool_call_id             → tool messages must contain a string tool_call_id

    顺序有依赖：先补 tool_call_id（否则第 1 步的名字映射查不到工具名），
    再降 content，最后修 arguments / reasoning_content。
    """
    msgs = body.get("messages")
    if not isinstance(msgs, list):
        return []

    fixed = []

    # ── ① 补缺失的 tool_call_id：按出现顺序对齐前面 assistant 的未消费 id ──
    pending = []
    for idx, m in enumerate(msgs):
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role == "assistant":
            for tc in (m.get("tool_calls") or []):
                if isinstance(tc, dict) and tc.get("id"):
                    pending.append(tc["id"])
        elif role == "tool":
            tid = m.get("tool_call_id")
            if isinstance(tid, str) and tid:
                if tid in pending:
                    pending.remove(tid)
            elif pending:
                m["tool_call_id"] = pending.pop(0)
                fixed.append({"kind": "tool_call_id", "idx": idx,
                              "assigned": m["tool_call_id"]})
            else:
                # 无法回溯：留痕但不动，让上层决定（硬补一个假 id 会污染会话）
                fixed.append({"kind": "tool_call_id_unrecoverable", "idx": idx})

    # ── ② tool.content 降成字符串 ──
    fixed.extend([dict(x, kind="content") for x in normalize_tool_content(body)])

    # ── ③ arguments / reasoning_content 必须是字符串 ──
    for idx, m in enumerate(msgs):
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        for tc in (m.get("tool_calls") or []):
            fn = (tc or {}).get("function") if isinstance(tc, dict) else None
            if not isinstance(fn, dict):
                continue
            a = fn.get("arguments")
            if a is not None and not isinstance(a, str):
                fn["arguments"] = json.dumps(a, ensure_ascii=False)
                fixed.append({"kind": "arguments", "idx": idx,
                              "tool": fn.get("name"),
                              "from": type(a).__name__,
                              "len": len(fn["arguments"])})
        rc = m.get("reasoning_content")
        if rc is not None and not isinstance(rc, str):
            if isinstance(rc, list):
                parts = []
                for p in rc:
                    if isinstance(p, dict) and isinstance(p.get("text"), str):
                        parts.append(p["text"])
                    elif isinstance(p, str):
                        parts.append(p)
                    else:
                        parts.append("[非文本块已省略]")
                m["reasoning_content"] = "\n".join(parts)
            else:
                m["reasoning_content"] = json.dumps(rc, ensure_ascii=False)
            fixed.append({"kind": "reasoning_content", "idx": idx,
                          "from": type(rc).__name__})
    return fixed


def inject_thought(body, thought):
    """把第一段的思考塞回上下文，并关掉后续思考。

    ⚠️ 收尾话术必须按场景分。实测（tools/test_micro_30k.py，30K 上下文 + 有 tools）：
    有工具时若硬写「直接给出最终答案」，会和模型「还要读文件」的意图打架 ——
    它虽然照旧调工具，但方案本身被那句话带偏。Agent 场景要给的是
    「按你刚想的去做」，不是「别再动手了」。
    """
    if body.get("tools"):
        tail = ("基于以上判断决定下一步：需要工具就按计划调用，信息已足够就直接给结论。"
                "不要重复刚才的思考过程。")
    else:
        tail = "不要展开思考，直接给出最终答案。"
    body.setdefault("messages", []).append({
        "role": "user",
        "content": "你刚才的思考（可能被截断）：\n\n%s\n\n---\n%s" % (thought, tail)})
    body["enable_thinking"] = False


# jev 深度分 → 档位。分数是连续值，之前只取了 need_thinking 布尔值，
# 等于把 0.05 和 0.92 当成同一件事。
# 实测锚点（think_gate /judge）：寒暄 0.02-0.05，架构设计 0.72，OOM 根因 0.92；
# 灰区（真正会走到 jev 的样本）集中在 0.44-0.77。
DEEP_OFF = 0.30      # 低于它：不值得思考
DEEP_LOW = 0.60      # 高于它：明确需要深度推理，直接上 low


def level_from_deep(deep, prompt_tok=None):
    """把 jev 的连续深度分映射成思考档位。

    成本账（实测）：短 prompt 上 micro 只要 2-4s，low 要 27s —— 同样一道 KeyError 题，
    micro 120 token 就判对了。所以**短 prompt 一律先买 micro**，不管分数多高；
    真不够再靠重复检测升到 low。只有长 prompt 才按分数取舍，因为长 prompt 上
    micro 不可用（两段式要重跑 prefill，+8.7s），只能 off 或 low 二选一。
    """
    if deep is None:
        deep = 0.5
    if deep < DEEP_OFF:
        return "off"
    short = prompt_tok is None or prompt_tok <= MICRO_MAX_PROMPT_TOK
    if short:
        return "micro"
    return "low" if deep >= DEEP_LOW else "off"


def plan_level(has_tools, first_step, new_fail, fam_stuck,
               deep, score, ptok, high_streak, user_len):
    """按「这一步值不值得想」分档，返回 (档位, 依据)。

    与旧版的根本区别：旧版把 need(布尔) 当总闸，长 prompt 的灰区一律 off。
    实测代价 —— Agent 会话 88% 的请求零思考；而同一道 30K 上下文的工程判断题，
    off 命中 0/4（它直接去调工具，不给判断），low 命中 4/4 但花 87s。

    新版按「这一步的性质」分配预算，而不是按一句话难度：
      1. 受阻（新增失败 / 同族卡死）→ high：唯一值得付 90s 的时刻。
         但连续 high 不超过 MAX_HIGH_STREAK，否则工具本身坏掉时会每步 90s。
      2. Agent 开局（有工具但还没调用过 / 用户给了长新需求）→ low：要选策略，错最贵。
      3. Agent 执行步 → micro：只需决定「下一步调什么」，120 token 够。
      4. 纯对话 → 看 jev 分数：答案在模型知识里，思考帮不上。

    user_len 是最后一条用户消息的长度：Agent 循环里的「继续」只有几字，
    而粘贴需求/日志通常是长文本 —— 这是个不靠猜的客观信号。
    """
    stuck = bool(new_fail or fam_stuck)
    if stuck:
        if high_streak < MAX_HIGH_STREAK:
            return "high", "受阻(%s,连续%d次)" % (
                "新失败" if new_fail else "同族卡死", high_streak)
        if has_tools:
            # 工具彻底坏掉时不能每步 90s；压制后仍保 micro，别退回零思考
            return "micro", "受阻已压制(%d次)->微思考" % high_streak
    if has_tools:
        if first_step:
            return "low", "开局规划"
        if user_len > 200:
            return "low", "新需求(%d字)" % user_len
        # 长 prompt 上必须走 low，不能 micro：micro 是两段式，第二段拿不到前缀缓存，
        # 等于把 prefill 重跑一遍。117K 会话下 micro ≈ 2×60s，low ≈ 60s+23s —— low 更便宜。
        if ptok <= MICRO_MAX_PROMPT_TOK:
            return "micro", "执行步保底"
        return "low", "执行步(≈%dtok，两段式不划算)" % ptok
    # 纯对话：答案在模型知识里，思考帮不上，按语义难度取舍
    if deep is not None:
        if deep >= DEEP_LOW:
            return "low", "deep=%.2f" % deep
        if deep >= DEEP_OFF:
            if ptok <= MICRO_MAX_PROMPT_TOK:
                return "micro", "deep=%.2f" % deep
            return "off", "deep=%.2f 且长prompt(≈%dtok)" % (deep, ptok)
        return "off", "deep=%.2f" % deep
    if score >= 2:
        return ("low" if ptok > MICRO_MAX_PROMPT_TOK else "micro"), "rule=%d" % score
    return "off", "rule=%d" % score


# ── 上下文压缩与目标常驻（2026-11-30 新增）──────────────────────────────────
#
# 为什么：线上 1620 条 pre_think 的 prompt 规模 p50=22K、p90=91K、max=124K token。
# 27B 模型在 90K prompt 上 prefill 就要几十秒，且一旦缓存失效要 full_reset 重算
# （实测一条 150K prompt 的 ttft 152 秒）。上下文里增长最快的从来不是对话，
# 而是**旧的工具输出**：一次 snapshot / evaluate 动辄几 KB，几十步后占掉大半窗口。
#
# 两条措施都只动"发给引擎的那份"，不改客户端历史：
#   1. 旧的 tool 输出按头尾截断，中间标注压缩了多少字（原始命令仍在 assistant 的
#      tool_calls 里，随时可重跑取回 —— 保留来源，不是丢信息）；
#   2. 长会话每轮把**最初那条 user 要求**贴到上下文末端，替换式，只留一份。
_TOOL_KEEP_LAST = 4        # 最近 4 条工具输出原样保留（当前推理要用）
_TOOL_SOFT_CAP = 800       # 超过这个字符数才值得压缩
_TOOL_HEAD, _TOOL_TAIL = 300, 200
_PIN_TAG = "【原始要求·常驻】"
_PIN_MIN_PROMPT = 20000    # 短会话不贴，避免制造噪声


def compress_tool_outputs(msgs, keep_last=_TOOL_KEEP_LAST):
    """截断**旧的**工具输出。返回 (压缩条数, 省下的字符数)。"""
    if not isinstance(msgs, list):
        return 0, 0
    idx = [i for i, m in enumerate(msgs)
           if isinstance(m, dict) and m.get("role") == "tool"]
    old = idx[:-keep_last] if (keep_last and len(idx) > keep_last) else []
    n = saved = 0
    for i in old:
        c = msgs[i].get("content")
        if not isinstance(c, str) or len(c) <= _TOOL_SOFT_CAP:
            continue
        cut = len(c) - _TOOL_HEAD - _TOOL_TAIL
        kept = (c[:_TOOL_HEAD]
                + "\n…[中间 %d 字已压缩；原始命令见上文 tool_calls，可重跑取回]…\n" % cut
                + c[-_TOOL_TAIL:])
        saved += len(c) - len(kept)
        n += 1
        msgs[i] = dict(msgs[i], content=kept)
    return n, saved


def build_goal_pin(msgs):
    """把最初那条 user 要求做成一条常驻消息（替换式，只留一份）。"""
    for m in (msgs or []):
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        c = m.get("content")
        if not isinstance(c, str):
            continue
        t = c.strip()
        if t.startswith(_PIN_TAG):
            continue
        if not t:
            continue
        if len(t) > 300:
            t = t[:300] + "…"
        return {"role": "user", "content": _PIN_TAG + "\n" + t}
    return None


def drop_goal_pin(msgs):
    return [m for m in (msgs or [])
            if not (isinstance(m, dict) and isinstance(m.get("content"), str)
                    and m["content"].startswith(_PIN_TAG))]


def apply_think_level(body, level, forced=False, fallback=None):
    """按档位给 body 注入思考控制。返回 (实际档位, 说明)。

    forced=True 表示「受阻升档」路径。
    fallback：micro 因 prompt 过长降级时改用的档位（None 表示退回不思考）。
    客户端已明确表态时不覆盖 —— 除非 --override-client on（那样本函数是第二道
    也要打开的关卡：主流程放行后这里若仍返回 client，分档等于白算）。

    ⚠️ 重要约束（2026-12-03 实测）：**开思考会砸掉前缀缓存**。
    引擎侧 enable_thinking=true 时，前缀复用被钉死在 2560 token：

        enable_thinking=false  cached=[64, 2727, 2888, 3022, 3156]   随历史增长
        enable_thinking=true   cached=[0,  2560, 2560, 2560, 2560]   卡死

    代价换算：90K prompt 上，开思考省的是「想清楚」，赔的是「每步重算 90K prefill」
    （实测 150K prompt 的 ttft=152s）。开思考只在**短 prompt**上划算
    （< ~8K，重算成本低于思考收益）；长 prompt 上必须关思考保缓存。
    """
    _ovr = (getattr(ARGS, "override_client", "off") == "on")
    if not forced and not _ovr and (
            "enable_thinking" in body or "reasoning_effort" in body):
        return "client", "客户端已指定，尊重"
    lv = level
    if lv == "auto":
        lv = "low" if forced else "off"
    if lv == "off":
        body.pop("reasoning_effort", None)
        body["enable_thinking"] = False
        return "off", "不思考"
    if lv == "low":
        guard_output_budget(body, "low")
        body["enable_thinking"] = True
        body["reasoning_effort"] = "low"
        return "low", "reasoning_effort=low"
    if lv == "high":
        guard_output_budget(body, "high")
        body["enable_thinking"] = True
        body["reasoning_effort"] = "xhigh"
        return "high", "reasoning_effort=xhigh"
    if lv == "micro":
        ptok = est_prompt_tokens(body)
        if ptok > MICRO_MAX_PROMPT_TOK:
            # 降级到 low，不是 off：超限就退回裸跑等于把思考整个丢掉，
            # 而长 prompt 上 low 反而比 micro 便宜（不用重跑 prefill）。
            _fb = fallback or "low"
            if _fb != "micro":
                return apply_think_level(body, _fb, forced=True)
            return "off", "prompt≈%dtok 超 micro 上限" % ptok
        thought = micro_think(body)
        if not thought:
            _fb = fallback or "low"
            if _fb != "micro":
                return apply_think_level(body, _fb, forced=True)
            return "off", "micro 第一段空思考"
        # 注意：这里**不能**调 guard_output_budget。
        # micro 的思考已在第一段独立花掉，第二段只剩答案；抬 max_tokens 只会让
        # 模型把答案写成 2500 token 的长文（实测 27.7s vs 应 4s）。
        inject_thought(body, thought)
        return "micro", "两段式思考 %d 字" % len(thought)
    return level, ""


def _sig_of_tool_calls(tcs):
    sigs = []
    for tc in tcs:
        fn = (tc or {}).get("function") or {}
        name = fn.get("name") or ""
        args = fn.get("arguments")
        if not isinstance(args, str):
            args = json.dumps(args, ensure_ascii=False, sort_keys=True)
        try:
            args = json.dumps(json.loads(args), ensure_ascii=False,
                              sort_keys=True, separators=(",", ":"))
        except Exception:
            args = args.strip()
        sigs.append("%s(%s)" % (name, args))
    raw = "&".join(sigs)
    return (hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:16],
            raw[:300])


def history_streak(body):
    """扫描历史里**末尾连续相同**的 assistant tool_call 次数。

    这是主判据：真实场景常常是单次请求的历史里已经堆了 N 次重复
    （例如 30 次「检查启动按钮状态」），不需要等多次请求才判定。
    """
    msgs = body.get("messages") or []
    last_sig = None
    streak = 0
    for m in reversed(msgs):
        if not isinstance(m, dict):
            continue
        if m.get("role") == "tool":
            continue                      # 工具返回不打断连续性
        if m.get("role") != "assistant":
            break                         # 遇到 user/system 说明是上一轮，停止
        tcs = m.get("tool_calls") or []
        if not tcs:
            break
        sig, preview = _sig_of_tool_calls(tcs)
        if last_sig is None:
            last_sig, streak = sig, 1
        elif sig == last_sig:
            streak += 1
        else:
            break
    if last_sig is None:
        return None
    return {"streak": streak, "sig": last_sig, "preview": preview}


def last_tool_sig(body):
    """取最后一条 assistant 的 tool_calls 签名；没有则 None"""
    msgs = body.get("messages") or []
    for m in reversed(msgs):
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        tcs = m.get("tool_calls") or []
        if not tcs:
            return None
        return _sig_of_tool_calls(tcs)
    return None


def family_of(name):
    """工具的"策略层"：browser_* 属 UI 层，http_* 属 API 层，其余按名字首段。"""
    if not name:
        return "?"
    for sep in ("_", "-", "."):
        if sep in name:
            return name.split(sep)[0]
    return name


def family_streak(body):
    """最近连续多少次 tool_call 都落在**同一个策略层**（同一工具族）。

    为"换着工具在同一层反复挣扎"设计 —— 例如
    fill -> click -> get_state -> fill -> click 全是 browser_*，
    末尾连续相同签名抓不到，但"连续 N 步都在 UI 层"能抓到。
    """
    msgs = body.get("messages") or []
    fam = None
    streak = 0
    for m in reversed(msgs):
        if not isinstance(m, dict):
            continue
        if m.get("role") == "tool":
            continue
        if m.get("role") != "assistant":
            break
        tcs = m.get("tool_calls") or []
        if not tcs:
            break
        fams = {family_of(((tc or {}).get("function") or {}).get("name"))
                for tc in tcs}
        if len(fams) != 1:
            break
        f = fams.pop()
        if fam is None:
            fam, streak = f, 1
        elif f == fam:
            streak += 1
        else:
            break
    return fam, streak


_ERR_PAT = re.compile(
    r"(?i)\b(?:error|failed|failure|exception|traceback|timeout|timed out|refused)\b|"
    r"\bnot found\b|\bno such\b|permission denied|\binvalid\b|\bcannot\b|\bunable\b|"
    r"\[stderr\]|bad-json|is not a function|not defined|undefined is not")


def _steps(msgs):
    """把消息序列还原成「一次助手动作 + 它的工具结果」。"""
    steps, cur = [], None
    for m in (msgs or []):
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role == "assistant":
            if cur:
                steps.append(cur)
                cur = None
            tcs = m.get("tool_calls") or []
            if not tcs:
                continue
            cmds = []
            for tc in tcs:
                fn = (tc or {}).get("function") or {}
                cmds.append([fn.get("name") or "", fn.get("arguments") or ""])
            cur = {"cmds": cmds, "out": []}
        elif role == "tool" and cur is not None:
            c = m.get("content")
            cur["out"].append(c if isinstance(c, str)
                              else json.dumps(c, ensure_ascii=False))
    if cur:
        steps.append(cur)
    return steps


_SIG_MIN_CHARS = 200   # 短于此的"输出相同"不算无进展（纯确认回执）
_VOLATILE = re.compile(r"\be\d{3,}\b|\b[0-9a-f]{8,}\b|"
                       r"\b\d{4}-\d{2}-\d{2}T[\d:.]+Z?\b|\b\d{10,13}\b")


def _out_sig(text):
    """输出的"语义指纹"：先抹掉易变串（元素 ref、hash id、ISO 时间戳、长数字）再哈希。

    为什么不能直接哈希原文：靶场实测（ts03 run1，24 步）模型每步都点一个新 ref，
    snapshot 原文每步都不同 —— 但**页面语义没变**，于是 progress_streak 判成"有进展"，
    闸门全程沉默，它就在 click→snapshot→click 里烧完 24 步。
    抹掉 ref/id 之后，"只换了编号的快照"才会被认成同一个观测。
    """
    t = _VOLATILE.sub("#", text or "")
    t = re.sub(r"\s+", " ", t).strip()
    return hashlib.sha1(t.encode("utf-8", "replace")).hexdigest()[:10]


def _step_failed(st):
    txt = "\n".join(st.get("out") or [])
    if not txt.strip():
        return True                      # 没有任何返回，不算进展
    return bool(_ERR_PAT.search(txt))


def window_stats(body, w=6):
    """最近 w 步里有几种**不同的语义输出**。

    逐对比指纹抓不到"两态振荡"：靶场实测（ts03 复测，24 步）模型在
    "面板打开 / 面板关闭" 两个状态之间来回，相邻两步永远不同，于是 p_n 一直是 0–1，
    闸门全程沉默，24 步烧完仍然 `commit=None`。判据必须看**窗口内的多样性**：
    连续 6 步只产出 ≤2 种输出，就是在原地打转，不管相邻两步像不像。
    """
    steps = _steps(body.get("messages") or [])
    tail = steps[-w:]
    sigs = {_out_sig("\n".join(s.get("out") or [])) for s in tail}
    return len(tail), len(sigs)


def oscillating(body, w=6, min_steps=4, max_distinct=2):
    n, d = window_stats(body, w)
    return (n >= min_steps and d <= max_distinct), n, d


def progress_streak(body):
    """连续多少步**没有产生新信息**：报错 / 无返回 / 输出与上一步完全相同 / 原样重发同一命令。

    2026-11-30 用户真机反馈：两条**不同且都成功**的 Bash 命令，代理仍要求写账本。
    根因是原判据只看"连续几次同类工具"，与成败无关 —— 列目录 → 读文件 → 跑测试
    这种正常工作流必然连续同族，于是被误判成卡住。判据必须落在**结果**上，
    而不是工具名上。同族信息只用来选文案（该换什么层），不再用来触发。
    """
    steps = _steps(body.get("messages") or [])
    if not steps:
        return 0, None
    sigs, cmds, flags = [], [], []
    for i, st in enumerate(steps):
        out = "\n".join(st.get("out") or [])
        sigs.append(_out_sig(out))
        cmds.append(json.dumps(st.get("cmds"), ensure_ascii=False))
        flags.append(_step_failed(st))
    # 第 i 步「没产生新信息」= 报错 / 与上一步输出相同 / 与上一步命令相同。
    # 第 0 步没有上一步，只能按失败判。
    #
    # 「输出相同」只对**有内容的输出**成立。靶场实测（ts02 run2，8 步通过）：
    # 两次点不同日期格，工具都只回一句 `clicked` —— 输出逐字相同，但页面状态变了。
    # 把这类"纯确认回执"当成无进展会误判正常操作，所以短回执（<200 字）不参与该判据；
    # 大输出（snapshot / evaluate / 日志）相同才是真的没变化。
    def _substantial(i):
        return len("\n".join(steps[i].get("out") or [])) >= _SIG_MIN_CHARS

    dead = [flags[0]]
    for i in range(1, len(steps)):
        same_out = (sigs[i] == sigs[i - 1] and _substantial(i) and _substantial(i - 1))
        dead.append(flags[i] or same_out or cmds[i] == cmds[i - 1])
    n = 0
    for d in reversed(dead):
        if not d:
            break
        n += 1
    last = steps[-1]["cmds"][0][0] if steps[-1].get("cmds") else ""
    return n, family_of(last)


def http_tool_names(body):
    """客户端提供的不走页面 UI 的手段（HTTP / 接口 / 直取网页），返回**真实工具名**。

    2026-11-29 补：原实现只返回 bool，文案里却写死了 `http_post` / `http_get`。
    实测客户端只有 `WebFetch` / `WebSearch`，模型看到两个不存在的工具名，无法照做，
    只能继续用 Bash 包 MCP —— 提示形同空转（23:31–23:33 连续三次）。
    提示必须点名客户端**真实拥有**的工具，否则宁可不提。
    """
    out = []
    for t in (body.get("tools") or []):
        fn = (t or {}).get("function") or {}
        raw = fn.get("name") or ""
        n = raw.lower()
        if n.startswith(("http", "fetch", "request", "curl", "api")):
            out.append(raw)
        elif any(k in n for k in ("webfetch", "web_fetch", "websearch", "web_search",
                                  "read_url", "fetch_url")):
            out.append(raw)
    return out


def has_http_tool(body):
    """客户端是否提供了「不走页面 UI」的另一层手段（HTTP / 接口 / 直取网页）。"""
    return bool(http_tool_names(body))


def _state(key):
    """取会话状态，**保证结构完整**。

    历史 bug：pre_think 用 STATE.setdefault(_sk, {}) 只写 gate/router，
    随后 check() 读到同一 key 却没有 "sig" -> KeyError -> 连接被掐断，
    客户端表现为"网络故障"。所有写入/读取必须走这里。
    """
    st = STATE.get(key)
    if not isinstance(st, dict):
        st = {}
        STATE[key] = st
    st.setdefault("sig", None)
    st.setdefault("count", 0)
    st.setdefault("injected", 0)
    st.setdefault("started", time.time())
    return st


def check(body, msgs=None):
    """判据。`msgs` 可传入"改写前的消息快照"。

    ⚠️ 为什么需要快照（2026-11-29 实测）：micro 两段式走 inject_thought 时，会往
    messages 末尾追加一条 `role=user`（把第一段思考塞回上下文）。而 history_streak 与
    family_streak 都是「从后往前扫，遇到非 assistant 就 break」，于是 micro 之后再算，
    两个计数**恒为 0** —— 短 prompt（<MICRO_MAX_PROMPT_TOK）的会话闸门永久失效。
    同日验证：同一个 6 步同族 body，直接调 check() 得 inject_family；走 HTTP 时因为
    先跑了 micro，日志里记的是 `family_streak: 0, family: null`。
    正确顺序：判据基于客户端提交的原始历史，注入/改写发生在判定之后。
    """
    src = msgs if msgs is not None else (body.get("messages") or [])
    # 主判据：历史内连续相同次数
    hist = history_streak({"messages": src})
    key = session_key(body)
    got = last_tool_sig({"messages": src})

    if got is None:
        # 只重置"连续相同"计数，**保留** gate/router 缓存
        # （整条 pop 会让 gate 缓存和 think_streak 反复归零，冷却形同失效）
        with LOCK:
            st = _state(key)
            st["sig"], st["count"] = None, 0
        return "pass", None

    sig, preview = got
    with LOCK:
        st = _state(key)
        if st["sig"] == sig:
            st["count"] += 1
        else:
            st["sig"], st["count"] = sig, 1
        cnt = st["count"]
        st["injected"] += 1

    streak = hist["streak"] if hist else 0
    eff = max(streak, cnt)
    fam, fam_n = family_streak({"messages": src})
    # 「卡住」的判据换成**结果层面**的连续无进展（p_n），同族次数(fam_n)只用于选文案。
    # 见 progress_streak 的注释：用户真机实测两条不同且成功的命令被误判成卡住。
    p_n, p_fam = progress_streak({"messages": src})
    _osc, _wn, _wd = oscillating({"messages": src})
    can_switch_layer = has_http_tool(body)
    info = {"count": eff, "hist_streak": streak, "req_count": cnt,
            "family": fam or p_fam, "family_streak": p_n, "family_raw": fam_n,
            "progress_streak": p_n, "oscillating": _osc, "win": [_wn, _wd],
            "has_http": can_switch_layer,
            "http_tools": http_tool_names(body),
            "total": st["injected"], "preview": preview, "session": key}
    # 振荡计数：连续几个请求都判成"窗口内没新输出"。一次振荡先要账本，
    # 连续两次才升级成"换层"——避免把它正在试的正常两态操作直接打断。
    with LOCK:
        _st = _state(key)
        _st["osc_streak"] = (int(_st.get("osc_streak") or 0) + 1) if _osc else 0
        _osc_n = _st["osc_streak"]
    info["osc_streak"] = _osc_n

    # 判据 A：同一调用重复 N 次
    if eff >= ARGS.limit:
        return "inject", info
    # 判据 B：同一策略层连续 N 步挣扎。
    #
    # 2026-11-29 修正：原条件额外要求 `and has_http_tool(body)`，理由是"文案只让换层到
    # http_*，没有 http 工具时提示没落点"。实测代价极大：客户端工具表里没有 http/fetch/
    # request/curl/api 字样的工具时，闸门**全程沉默**。当天 19:22 的税务会话连续 32 步
    # browser_* 追 ref、零注入，白烧 70 分钟；而 11-28 01:29 同族检测注入后 12 秒内模型
    # 就从 pwsh 换到了 grep。
    # 正确做法：判据只看"是否在同一层重复挣扎"，文案按有无换层手段分叉（见 build_family_hint）。
    #
    # 2026-11-30：卡片支持 inject_at 提前注入。
    # 原来卡片必须等 family_limit(6) 步才给，等于"先让它烧 6 轮再告诉答案"。
    # 卡片的 run 是已验证过的可执行命令，越早给越省；每张卡自己声明最早注入步数
    # （date 卡 3 步），没有该字段就沿用 family_limit。
    # 判据 C：上一步是「赋值型 evaluate」——改 DOM 属性然后读回自证。
    # 优先级最高：它会在模型"以为成功"的下一步立刻纠正，避免假成功被当成完成。
    if fam == "Bash" and _FAKE_OK.search(preview or "") and _verify_quota(key):
        info["gate"] = "verify"
        return "inject_verify", info
    # 判据 D：思维账本缺失 / 未更新。
    # 放在卡片之前：先逼它说清"排除了什么"，再决定要不要给现成解法。
    # 实测依据：模型有能力归纳（剥工具+五段问 -> 0 调用且根因正确），
    # 但它不会自己发起 —— 因为没有持久的否定清单，"换方法"不是它可用的操作。
    _led = extract_ledger(src)
    # 判据 E：账本自相矛盾（预期 ≠ 实测 却判"一致"）。
    # 优先级最高、且不依赖同族计数 —— 它上一轮刚写下"已对照、一致"，
    # 这一轮就会带着错误结论继续往下走，等 family 计数到 6 已经晚了 6 步。
    if ARGS.contrast == "on" and _led:
        _kind, _det = check_contrast(parse_ledger_fields(_led))
        info["contrast_kind"] = _kind
        if _kind in ("contradict", "no_actual") and _contrast_quota(key, _led):
            info["gate"] = "contrast"
            info["contrast"] = _det
            info["expect"] = _det.get("expect")
            info["actual"] = _det.get("actual")
            return "inject_contrast", info
    info["ledger_rounds"] = _ledger_turns(key, _led) if _led else 0
    # 「正在学」判定：账本这一轮刚变过 ⇒ 它在吸收新证据，此时任何"换层/停下审计"的
    # 提示都是干扰。2026-11-30 靶场实测：STEP15 账本刚写下"面板已打开、网格是 2024年1月"，
    # STEP16 就被 family 提示打断，转去读源码 —— 从有进展变成绕路。
    info["ledger_fresh"] = bool(_led) and info["ledger_rounds"] == 1
    if (p_n >= ARGS.ledger_at or _osc_n >= 1) and not info["ledger_fresh"]:
        if ((_led is None) or (info["ledger_rounds"] >= 2)) and _ledger_quota(key):
            info["gate"] = "ledger"
            info["ledger_missing"] = _led is None
            # 误用识别：命令里出现 ledger 字样 ⇒ 它在把账本当 shell 跑（实测原地重复 8 次）
            info["ledger_in_shell"] = bool(re.search(r"ledger", preview or "", re.I))
            return "inject_ledger", info
    if p_n >= 2 or _osc_n >= 1:
        card = match_card(body, preview, fam)
        if card:
            try:
                need = max(2, int(card.get("inject_at") or ARGS.family_limit))
            except (TypeError, ValueError):
                need = ARGS.family_limit
            if p_n >= need and _card_quota(key, card.get("id")):
                info["_card"] = card
                info["card"] = card.get("id")
                info["card_at"] = need
                return "inject_card", info
    # 没有可执行卡时：到阈值先做一次假设审计（剥工具 + 五段问）。
    # 优先级在 family_hint 之前 —— 同一步里"换个层级"的建议仍是提示，
    # 而审计是唯一实测能让它零工具调用、自己写出根因的形态。
    if ((p_n >= ARGS.audit_at or _osc_n >= 3) and not info["ledger_fresh"]
            and _audit_quota(key, max(p_n, _osc_n))):
        info["gate"] = "audit"
        return "inject_audit", info
    if (p_n >= ARGS.family_limit or _osc_n >= 2) and not info["ledger_fresh"]:
        return "inject_family", info
    return "pass", info


_PROBE_TAB = re.compile(r'tabId[\\"]*\s*:\s*(\d+)')
_PROBE_EVAL = re.compile(r'browser_evaluate|querySelector|--args-file|\\"expression\\"|"expression"')


def build_probe_gate(info):
    """探针闸：卡死在「写脚本驱动页面」这一层时，强制先跑一条能分辨真假的单行探针。

    2026-11-29 实证（tab 2900 / 会话 e70bcd4c0a6ba1ba，37 步 26 分钟）：
      模型连续写 browser_evaluate 脚本去点日期，全部失败；
      真因是页面用 TDesign（`.t-date-picker__cell` 42 个），它一直查
      `.rc-calendar`（0 个匹配）。一条 class 清单 1 秒就能揭穿，
      但它 37 步里一次都没跑 —— 每轮都写 30 行脚本，失败原因不可归因，
      再加上 bash 引号炸裂（脚本根本没进浏览器），错误信号全被污染。

    所以这里不给"换层"这种建议，直接给一条**复制即用**的命令（G1 可执行替代）。
    """
    if (info.get("family") or "") != "Bash":
        return ""
    preview = info.get("preview") or ""
    if not _PROBE_EVAL.search(preview):
        return ""
    m = _PROBE_TAB.search(preview)
    if not m:
        return ""
    tab = m.group(1)
    return (
        "\n【探针闸·只做判别，不写方案】\n"
        "你已经在这个页面上写了多段脚本，但没有一次先确认页面结构。\n"
        "在写下一段脚本之前，**只准执行下面这一条**（复制即用，不要改写、不要加别的命令）：\n"
        "```bash\n"
        "cat > /tmp/probe.json << 'EOF'\n"
        '{"tabId": %s, "expression": "(()=>{const a=[...new Set([...document.querySelectorAll(\'[class]\')]'
        ".map(e=>String(e.className.baseVal!==undefined?e.className.baseVal:e.className).split(' ')[0]))];"
        "const k=a.filter(c=>/date|picker|calendar|input|select|form|table|button|btn|dialog|modal/.test(c));"
        'return{total:a.length,key:k.slice(0,25),other:a.filter(c=>k.indexOf(c)<0).slice(0,10)}})()"}\n'
        "EOF\n"
        "cd /d/28_DeepSeek_Harness/dev-browser && "
        "node scripts/mcpcall.js browser_evaluate --args-file /tmp/probe.json\n"
        "```\n"
        "它只输出页面上**真实存在**的 class 名前缀。拿到清单之前，不要再写第二段脚本。\n"
        "清单会直接告诉你组件库是 `t-`（TDesign）、`rc-`/`ant-`（antd）还是别的："
        "**选错库时，你写多少段脚本都是 0 个匹配**——这正是你现在卡住的原因。\n"
        % tab
    )


_CARDS = {"mtime": 0.0, "items": []}


def load_cards():
    """热加载经验库（JSONL，一行一张卡）。文件不在就返回空表，不影响主流程。"""
    path = os.path.expanduser(getattr(ARGS, "cards", "") or "~/exp/cards.jsonl")
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return []
    if mt == _CARDS["mtime"] and _CARDS["items"]:
        return _CARDS["items"]
    items = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict) and obj.get("id"):
                    items.append(obj)
    except Exception:
        return _CARDS["items"]
    _CARDS["mtime"], _CARDS["items"] = mt, items
    return items


def _msgs_text(body, limit=4):
    """取「首个 user 消息 + 最近 N 条」的文本：任务原话常在很前面，不能只看尾部。"""
    msgs = body.get("messages") or []
    picked = []
    first_user = next((m for m in msgs if (m or {}).get("role") == "user"), None)
    if first_user:
        picked.append(first_user)
    picked.extend(msgs[-limit:])
    out = []
    for m in picked:
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, str):
            out.append(c)
        elif isinstance(c, list):
            for p in c:
                if isinstance(p, dict) and isinstance(p.get("text"), str):
                    out.append(p["text"])
    return "\n".join(out)


def match_card(body, preview, family):
    """按关键词命中数选一张卡。

    2026-11-30 02:35 修正：原来只有 `min_hits`（默认 2）。实测失效场景——用户请求是
    「把开票日期起改成 2025-03-01」，只命中 1 个关键词（开票日期），于是卡片不注入；
    而那轮模型 8 步全在 `tools | grep` 里枚举工具名，从没碰页面，preview 也补不上第二个词。
    ⇒ 有解法却不给，等于把可用性赌在模型前几步的行为上。
    修法：每张卡可声明 `strong_keywords`——领域特征强到命中 1 个就够（如"开票日期""dppt"）。
    泛化词（querySelector / expression / heredoc）不得进 strong，否则会误命中。
    """
    items = load_cards()
    if not items:
        return None
    blob = (_msgs_text(body) + "\n" + (preview or "")).lower()
    best, best_score = None, 0
    for c in items:
        fams = c.get("tool_families") or []
        if fams and family and family not in fams:
            continue
        kws = [k for k in (c.get("keywords") or []) if isinstance(k, str) and k]
        strong = [k for k in (c.get("strong_keywords") or []) if isinstance(k, str) and k]
        if not kws and not strong:
            continue
        score = sum(1 for k in kws if k.lower() in blob)
        if any(k.lower() in blob for k in strong):
            score += 100                      # 强关键词命中 → 直接胜出
        need = int(c.get("min_hits") or 2)
        if score >= need and score > best_score:
            best, best_score = c, score
    return best


def _card_quota(key, cid, limit=2):
    """同一会话同一张卡最多注入 2 次，避免退化成噪声。"""
    with LOCK:
        st = _state(key)
        d = st.setdefault("cards", {})
        n = d.get(cid, 0) + 1
        d[cid] = n
        return n <= limit


def build_card_hint(card):
    note = (card.get("note") or "").strip()
    return {"role": "user", "content": (
        "【经验库命中·%s】%s\n"
        "症状：%s\n"
        "根因：%s\n\n"
        "直接执行（复制即用，不要改写、不要先自己摸索）：\n"
        "```bash\n%s\n```\n"
        "%s\n"
        "校验：%s\n"
        "如果执行结果与预期不符，再按校验项排查；不要跳过这一步换一种写法重来。\n"
    ) % (card.get("confidence") or "medium", card.get("id") or "",
         card.get("symptom") or "", card.get("root_cause") or "",
         card.get("run") or "",
         ("注意：" + note + "\n") if note else "",
         card.get("verify") or "")}


def build_audit_hint(info):
    """假设审计：剥掉工具，只让它回答五问。

    2026-11-30 三组对照（同一段 6 步失败历史，日期框场景）：
      A 原样带工具            -> tool_calls=1（继续换 rc-calendar-6）
      B 剥工具 + 一句"换个方法" -> tool_calls=1（**剥工具也不够**，它自己伪造 tool_call）
      C 剥工具 + 五段问        -> tool_calls=0，一次写出正确根因：
                                「这些选择器在该页面均不存在」
                                「还没试过读取 HTML 确认类名」
                                「下一步：读所有 input 的 class」
    C 给出的下一步正是它 37 步里从未做过的那条探针。所以闸门的强制力来自
    「结构化问题 + 无工具」，不是来自"禁止"。光禁不掉，光问也不深。
    """
    n = int(info.get("family_streak") or 0)
    return {"role": "user", "content": (
        "【假设审计·强制】\n"
        "你已经在同一类操作上连续失败 %d 次。这一轮不允许调用任何工具，"
        "也不要输出任何工具调用、XML 标签或代码块。\n"
        "只回答下面五问，每问一行，不许多写：\n"
        "1) 目标：用户最终要什么（一句话）\n"
        "2) 已试：你做过哪几类尝试（按类别归纳，不要逐条抄命令）\n"
        "3) 证伪：哪一类已经被明确排除？依据是哪一行具体输出？\n"
        "4) 未验证：还有哪一类可能你一次都没试过？\n"
        "5) 下一步：一个能分辨真假的最小动作（一句话，不是完整脚本）\n"
    ) % n}


def _audit_quota(key, fam_n, limit=4, min_gap=3):
    """审计配额：最多 limit 次，且两次之间至少隔 min_gap 步。

    2026-11-30 实测教训：原来 limit=2 且按 session 计数，一个长会话审计两次
    没解决就永久退化成 inject_family（纯提示），模型继续原地打转。
    审计是唯一实测能让它零工具调用的形态，不该这么早放弃；
    但也不能连续每步都剥工具（客户端会连不上工具面），所以加最小间隔。
    """
    with LOCK:
        st = _state(key)
        n = st.get("audits", 0)
        if n >= limit:
            return False
        last = st.get("last_audit_fs")
        if last is not None and (fam_n - last) < min_gap:
            return False
        st["audits"] = n + 1
        st["last_audit_fs"] = fam_n
        return True


_FAKE_OK = re.compile(
    r"getOwnPropertyDescriptor|\.value\s*=|\.set\(|dispatchEvent|innerHTML\s*=|"
    r"execCommand|HTMLInputElement\.prototype")


def build_verify_hint(info):
    """假成功闸门：改完 DOM 属性不等于改完组件状态。

    2026-11-30 实测（无卡 20 步那轮，STEP 14-16）：
      模型用 Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set(...)
      改完立刻读回，得到 {"start":"2023-03-01","end":"2023-05-31"}，于是宣布完成。
      但真实页面值仍是 {"start":"2024-06-01","end":"2024-08-31"} —— 它读的是自己刚写的属性。

    🔴 2026-11-30 02:00 二次修正（这一版才是对的）：
      上一版给的验收命令是 `browser_snapshot` 里找 `value=` —— **那还是同一个属性**。
      实测反例：模型 `el.value='2025-03-01'` 之后，snapshot 的 value= 确实是新值，
      点真实「查询」却只出现 2024年6/7/8月 —— 组件模型没变，页面显示是假的。
      ⇒ 读你写过的那个字段 = 自证。验收必须读**由该值驱动的下游产物**：
        查询结果的月份标签、结果条数、汇总金额、成功横幅。
    """
    m = _PROBE_TAB.search(info.get("preview") or "")
    tab = m.group(1) if m else "0"
    return {"role": "user", "content": (
        "【真实验收·强制】\n"
        "你刚改的是 DOM 属性，不是组件状态。**读你写过的那个字段 = 自证**：实测属性读回是新值，"
        "点真实「查询」后结果仍是旧月份。验收只认**由这个值驱动的下游产物**。\n\n"
        "第 1 步，真实点一次「查询」：\n"
        "```bash\n"
        'node scripts/mcpcall.js browser_snapshot \'{"tabId":%s,"detail":"brief"}\'\n'
        "```\n"
        "在返回里找 button \"查询\"，用它的 ref 真实点击：\n"
        "```bash\n"
        'node scripts/mcpcall.js browser_click \'{"tabId":%s,"ref":"<上面那个ref>"}\'\n'
        "```\n\n"
        "第 2 步，读下游产物（两条，都短，照抄，别改写）：\n"
        "```bash\n"
        "node scripts/mcpcall.js browser_evaluate --stdin <<'JSON'\n"
        '{"tabId":%s,"expression":"[...document.querySelectorAll(\'.t-tabs__nav-item\')]'
        ".map(e=>e.textContent.trim()).filter(Boolean).join('|')}\"\n"
        "JSON\n"
        "node scripts/mcpcall.js browser_evaluate --stdin <<'JSON'\n"
        '{"tabId":%s,"expression":"document.querySelector(\'.statistics-info\')?.textContent.trim()"}\n'
        "JSON\n"
        "```\n"
        "判定：产物里的月份 = 目标区间，才算完成。若仍是旧月份 —— 停手，别再写属性、也别再读属性，"
        "改成真实交互（真实点开控件 → 真实点选项 → 确认）。\n"
    ) % (tab, tab, tab, tab)}



def _verify_quota(key, limit=3):
    with LOCK:
        st = _state(key)
        n = st.get("verifies", 0) + 1
        st["verifies"] = n
        return n <= limit


# ── 思维账本（2026-11-30 新增）───────────────────────────────────────────────
#
# 为什么要有它：实测（靶场 16 步、税务页 37 步）模型的核心缺陷不是"想不出来"，
# 而是**从不维护否定清单**：它每一步都在重新发现同一个事实，于是"换方法"这个操作
# 对它不可用 —— 它只会换参数。三轮强制审计证明它有能力归纳（剥工具+五段问 ->
# 零工具调用且根因正确），所以缺的不是能力，是一个**持久的、它自己写的**状态。
#
# 形态：要求它在回复里写 ```ledger 围栏块（目标/已排除/未验证/下一步）。
# 中间件只做两件事：提取最近一块，和每轮回放（替换而不是追加，避免无限膨胀）。
# 不剥工具 —— 剥工具会让它写完报告就收工（实测 STEP7 直接 no tool_calls）。
_LEDGER_FENCE = re.compile(r"```ledger[ \t]*\r?\n?(.*?)```", re.S | re.I)
_REPLAY_TAG = "【账本·自动回放】"
_LEDGER_MAX = 420


def extract_ledger(src):
    """从历史里取最近一个 ```ledger 块（助手自己写的）。返回去空白后的文本或 None。"""
    best = None
    for m in (src or []):
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        c = m.get("content")
        if not isinstance(c, str) or "```ledger" not in c.lower():
            continue
        for hit in _LEDGER_FENCE.findall(c):
            t = hit.strip()
            if t:
                best = t
    return best


def _ledger_turns(key, text):
    """这块账本连续多少轮没变（用于判断"在复读"）。"""
    with LOCK:
        st = _state(key)
        h = hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:12]
        if st.get("ledger_h") == h:
            st["ledger_same"] = int(st.get("ledger_same") or 0) + 1
        else:
            st["ledger_h"], st["ledger_same"] = h, 1
        return st["ledger_same"]


def _ledger_quota(key, limit=6):
    with LOCK:
        st = _state(key)
        n = st.get("ledger_demands", 0) + 1
        st["ledger_demands"] = n
        return n <= limit


# ── 预期对照闸（2026-11-30 新增）────────────────────────────────────────────
#
# 为什么还要它：账本加了 `预期` 行之后，"翻月过头"从必现降到一次通过，但那条约束仍是
# **口头级** —— 提示说"动作回来后先对照预期"，模型可以嘴上说"已对照"而实际没对。
# 实测 confirm2：预期写 2026-02-01，实际翻到 2026-03-16，它的结论仍是"已到目标月"。
#
# 所以把对照做成**可机械核对的一行**：`对照: 实测=<值> → 一致|不一致`。
# 中间件不判断业务对错（那需要领域知识），只判断**它自己写的两个值自不自相矛盾**：
#   说"一致"但两个值不同 → 直接引用它的原文打回；
#   判了结论却没有实测值 → 同上（"一致"没有观测量支撑）。
# 这不是脚本、不给解法：只要求它把「我以为的」和「我看到的」摆在同一行上。
_CONTRAST_NEG = re.compile(r"不一致|不符|未达|不匹配|不等于|≠|没到|不是预期|差(?:了|距)")
_CONTRAST_POS = re.compile(r"一致|符合|相符|匹配|等于|达成|对上了")
_CT_SPLIT = re.compile(r"(实测|实际看到|实际值|实际|观察到|读到|得到)\s*[:：=＝]?", re.I)
_VAL_YMD = re.compile(r"\d{4}\s*[-/年.]\s*\d{1,2}\s*[-/月.]\s*\d{1,2}\s*日?")
_VAL_YM = re.compile(r"\d{4}\s*[-/年.]\s*\d{1,2}\s*月?")
_VAL_QUOTED = re.compile(r"[`'\"「『]([^`'\"」』]{2,40})[`'\"」』]")
_VAL_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w.])")


def _norm_date(v):
    m = re.match(r"(\d{4})\D+(\d{1,2})(?:\D+(\d{1,2}))?", v)
    if not m:
        return v
    if m.group(3):
        return "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3)))
    return "%s-%02d" % (m.group(1), int(m.group(2)))


def _values(s):
    """抽出一段文字里的"可比对的值"：日期 / 年月 / 引号串 / 数字。

    先按 span 取日期（长粒度优先），已取走的位置填空白再抽别的 —— 否则
    `2026-02-01` 会被年月正则再抓一次 `2026-02`，把它拆成两个"值"。
    """
    s = s or ""
    out, taken = [], []

    def collect(rx):
        for m in rx.finditer(s):
            if any(a <= m.start() < b for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            out.append(_norm_date(m.group(0)))

    collect(_VAL_YMD)
    collect(_VAL_YM)
    mask = list(s)
    for a, b in taken:
        for i in range(a, b):
            mask[i] = " "
    rest = "".join(mask)
    for m in _VAL_QUOTED.finditer(rest):
        out.append(m.group(1).strip())
    rest = _VAL_QUOTED.sub(" ", rest)
    for m in _VAL_NUM.finditer(rest):
        v = m.group(0).replace(",", "")
        if len(v) >= 2 or "." in v:
            out.append(v)
    seen, res = set(), []
    for v in out:
        k = v.strip().lower()
        if k and k not in seen:
            seen.add(k)
            res.append(v.strip())
    return res


_FIELD_RE = re.compile(
    r"^[ \t>*\-•]*(目标|已排除|未验证|下一步|预期|对照)\s*[:：]\s*", re.M)


def parse_ledger_fields(text):
    """把账本拆成 {目标/已排除/未验证/下一步/预期/对照}。按行首字段名切，避免正文里的
    “预期=…” 被当成新字段。"""
    if not text:
        return {}
    marks = [(m.start(), m.end(), m.group(1)) for m in _FIELD_RE.finditer(text)]
    out = {}
    for i, (s, e, k) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        out[k] = text[e:end].strip()
    return out


def check_contrast(fields):
    """只判"自相矛盾"，不判业务对错。

    返回 (kind, detail)，kind ∈ none / ok / missing / no_actual / contradict
    """
    if not isinstance(fields, dict) or not fields:
        return "none", {}
    exp_field = fields.get("预期") or ""
    c = fields.get("对照") or ""
    if not c:
        return ("missing", {"expect": _values(exp_field)[:3]}) if exp_field else ("none", {})
    parts = _CT_SPLIT.split(c, maxsplit=1)
    exp_part = parts[0]
    act_part = parts[2] if len(parts) > 2 else ""
    # 结论词在整行里找：判据是"它自己下了什么结论"，不是某个片段里出现什么词
    verdict = "neg" if _CONTRAST_NEG.search(c) else ("pos" if _CONTRAST_POS.search(c) else "none")
    E = _values(exp_part) or _values(exp_field)
    A = _values(act_part)
    if verdict != "pos":
        # 承认不一致、或压根没下结论：不构成"假成功"，交给账本本身去要求更新
        return "ok", {"verdict": verdict}
    if not A:
        return "no_actual", {"expect": E[:3], "why": "你写了「一致」，但这一行里没有任何实测值。"}
    if E and not (set(x.lower() for x in A) & set(x.lower() for x in E)):
        return "contradict", {"expect": E[:3], "actual": A[:3],
                             "why": "这两个值不是同一个值，也不是同一个区间的两端。"}
    return "ok", {"verdict": "pos", "expect": E[:3], "actual": A[:3]}


def _contrast_quota(key, text, limit=4):
    """同一段对照只追一次；不同对照各自计一次（上限 limit）。"""
    h = hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:12]
    with LOCK:
        st = _state(key)
        if st.get("contrast_h") == h:
            return False
        n = int(st.get("contrast_demands") or 0) + 1
        if n > limit:
            return False
        st["contrast_h"], st["contrast_demands"] = h, n
        return True


def build_ledger_demand(info):
    """账本闸：不是给答案，是逼它把"已排除什么"写下来，然后在同一轮继续动手。"""
    stale = info.get("ledger_rounds") or 0
    if info.get("ledger_missing"):
        head = (
            "【账本·强制】你已经连续 %s 步在同一个层面打转，但**没有写下来过**你排除了什么。\n"
            "没有否定清单时，你不会「换方法」，只会换参数——实测就是这样重复到第 30 步。\n\n"
            % (info.get("family_streak") or "几")
        )
    else:
        head = (
            "【账本·未更新】你这块账本已经连续 %s 轮一字未改，说明它没吸收新结果，"
            "等于没有账本。\n\n" % stale
        )
    if info.get("ledger_in_shell"):
        # 实测失败模式（2026-11-30 确认运行）：模型把账本当 shell 命令跑 ——
        # `cat <<'EOF' ... ledger ... EOF` 打印出来，然后同一条命令原地重复 8 次。
        # 它以为"写出来"就算写了，而中间件只从回复正文里读。
        return {"role": "user", "content": (
            "【账本·纠正】你把账本当成 shell 命令在跑了（`cat <<'EOF'` 那类）。\n"
            "账本**不是命令、不是文件**：它要写在你这条回复的**正文**里，用 ```ledger 围栏。\n"
            "写成命令等于没写 —— 中间件只读回复正文。\n\n"
            "现在：在回复正文里写一次账本（只写一次，别重复），然后**立刻用工具推进**下一步。\n")}
    # 对照行不再写进必填骨架，只在开启闸门时作为**可选**一条提示（1c）。
    # 依据（2026-11-30 短程靶场实测，目标是 2026-02-01~2026-03-31）：
    #   必填对照 → 17 步（关闸）/ 20 步（开闸），两次都卡在"设完开始日期就设不动结束日期"；
    #   只写预期 → 同靶场此前 8 步 / 15 步通过。
    # 差异不足以断言因果（场景不同），但足以说明"必填对照"没有换来通过率，却实打实
    # 拉长了每一步的输出、挤掉了动作。所以改成：不强制记，但**记了就必须是真值** ——
    # 闸门只在它自己写下的两个值互相矛盾时介入（check_contrast）。
    _ct = ARGS.contrast == "on"
    return {"role": "user", "content": head + (
        "在你这条回复的**正文**里写下面这块（markdown 围栏，填成你自己的内容）。"
        "**不要把它当 shell 命令执行、不要写进文件** —— 写成命令等于没写。\n"
        "写完**立刻继续执行下一步动作**，不要只写账本、不要收工：\n"
        "```ledger\n"
        "目标: <一句话，可验收的样子>\n"
        "已排除: <哪条假设、被什么证据排除的>\n"
        "未验证: <还剩哪条假设没测过>\n"
        "下一步: <能直接分辨「未验证」里那条假设的最小动作>\n"
        "预期: <这个动作做完，我应该看到什么具体值/状态>\n"
        "```\n"
        "规则：\n"
        "1. `下一步` 必须验证 `未验证` 里的某一条；不验证任何假设的动作不要发。\n"
        "1b. `预期` 必须是一个**具体可比对的值**（如 开始日期应等于 2026-02-01）。\n"
        "    动作回来后拿真实返回对照它：**不要因为「值变了」就当成「对了」**"
        "（实测：翻月翻过头到 2026-03 后点了 15 号，值变了但不是目标值，它当成了进展）。\n"
        + ("1c. 若写 `对照: 实测=<真实返回值> → 一致|不一致`，`实测` 必须是真的返回值；"
           "中间件会把它和你写的 `预期` 核一遍。\n" if _ct else "")
        + "2. 新结果出来后更新这块，不要原样复制上一轮。\n"
        "3. 如果 `未验证` 已经空了，说明该换目标层（换手段/换入口），不是换参数。\n"
    )}


def build_contrast_hint(info):
    """对照闸：引用它自己写的两行，指出矛盾。不给解法、不剥工具。"""
    d = info.get("contrast") or {}
    e = "、".join("`%s`" % x for x in (d.get("expect") or [])) or "（没写具体值）"
    a = "、".join("`%s`" % x for x in (d.get("actual") or [])) or "（没有任何实测值）"
    why = d.get("why") or ""
    return {"role": "user", "content": (
        "【对照闸·你自己写的两行对不上】\n"
        "你的账本 `预期` 是 %s，`对照` 却写成 %s，结论是「一致」。\n"
        "%s\n"
        "这不是判断分歧，是**你自己的两句话互相矛盾**。矛盾没消除之前，"
        "基于它的「有进展」「已完成」都不算数 —— 这正是过去翻月翻过头还继续往下点的原因。\n\n"
        "现在只做一件事：用一条能分辨二者的动作**取回真实值**（读下游产物，不要读你刚写过的字段），"
        "然后把 `对照` 行改成 `实测=<真实值> → 一致|不一致`。\n"
        "如果真实值不等于预期，就照实写「不一致」，把它记进 `已排除`，再决定下一步。\n"
    ) % (e, a, why)}


def build_ledger_replay(text):
    """每轮回放：让账本活在上下文最末端，而不是埋在几十条消息之前。"""
    t = re.sub(r"\n{2,}", "\n", (text or "").strip())
    if len(t) > _LEDGER_MAX:
        t = t[:_LEDGER_MAX] + " …"
    return {"role": "user", "content": _REPLAY_TAG + "\n" + t}


def drop_ledger_replay(msgs):
    """移除上一轮回放的账本（替换式，避免每轮追加导致上下文膨胀）。"""
    return [m for m in (msgs or [])
            if not (isinstance(m, dict) and isinstance(m.get("content"), str)
                    and m["content"].startswith(_REPLAY_TAG))]


def build_family_hint(info):
    """换层提示：不是"你重复了"，而是"你在这条路上耗了太多步"。

    两套文案：客户端有 http/接口类工具时，直接建议换层；没有时改建议"先检索 / 压成
    单次执行 / 换工具"。后者是 2026-11-29 补的 —— 当时因为只写了前者，代码里就用
    `has_http_tool` 把整条判据一起挡掉了，结果对没有 http 工具的客户端完全不生效。
    """
    head = (
        "【系统介入·策略层检测】\n"
        "你已经连续 %d 步都在用 `%s_*` 这一类操作（%s），目标至今没有达成。\n"
    ) % (info["family_streak"], info["family"], info["preview"])

    # 分级：同样的提示重复 20 多次会被当成背景噪声（实测税务会话从第 9 步一路走到 32 步），
    # 所以按"已经提示过多少轮"升级措辞。family_streak 本身就是"方法没变"的度量：
    # 一旦换了层，计数会归零。
    fs = int(info["family_streak"] or 0)
    # 探针闸只在第 6/7 步与 12 步以上出现：同一段话每步重复会退化成背景噪声（已有实证）
    probe = ""
    if fs in (ARGS.family_limit, ARGS.family_limit + 1) or fs >= 12:
        probe = build_probe_gate(info)
    if probe:
        info["gate"] = "probe"
    if fs >= 20:
        return {"role": "user", "content": head + probe + (
            "这一步之前，本系统已经连续 %d 轮给出过同类提示，方法始终没变。\n"
            "继续试下去只是在消耗时间，而且每一轮都在重算前缀。\n\n"
            "**现在停止当前方法**，不要再发起同类工具调用，直接给出一份卡点报告：\n"
            "1. 目标是什么（一句话）；\n"
            "2. 已经试过哪几种方法，各自失败在哪一步（不要只写“失败”）；\n"
            "3. 你判断的根因是什么；\n"
            "4. 需要用户提供什么才能继续（若不需要，写明你要换的那一条新路径）。\n\n"
            "报告之后如需继续，只能走一条与本族完全不同层级的路径。"
        ) % (fs - 5)}

    if fs >= 12:
        return {"role": "user", "content": head + probe + (
            "本系统已经在第 6 步、第 12 步提示过两次，你仍然在同一层继续，方法没有变化。\n"
            "这说明**换参数解决不了问题**——问题不在参数，在这个方法本身。\n\n"
            "现在必须做两件事，按顺序：\n"
            "1. **停止本族调用**，先在本地检索：技能目录里有没有处理同类任务的技能？"
            "项目 memory / 之前写过的脚本里有没有已经跑通的写法？有就直接照它做；\n"
            "2. 若检索不到，把操作压成**一次**执行并在同一次调用内完成校验"
            "（取句柄 → 操作 → 读回值，全在一次里），不要跨调用持有句柄。\n\n"
            "不要再用同类操作重试。下一轮若仍是本族，本系统将要求你直接终止并报告。"
        )}

    if probe:
        return {"role": "user", "content": head + probe}

    if info.get("has_http"):
        _ht = info.get("http_tools") or []
        _name = _ht[0] if _ht else "取数工具"
        body = (
            "在这个层级上继续尝试，通常只会遇到同样的阻碍（频率限制、控件状态不配合、"
            "弹窗拦截、前端校验与后端校验不一致等）。\n\n"
            "请立刻评估是否应该**换一个层级**来达成同一个目标，例如：\n"
            "1. 用 `%s` 这类工具**直接调用后端接口**，绕过页面 UI；\n"
            "2. 先用 `%s` 拉取页面或接口，确认真实的请求格式与所需参数（如表单 token、CSRF、字段名）；\n"
            "3. 如果确实无法推进，调用报告工具明确告诉用户：卡在哪一步、试过什么、还需要什么。\n\n"
            "不要再用同类操作重试。请直接给出下一步的**不同层级**的动作。"
        ) % (_name, _name)
    else:
        body = (
            "在同一层里换参数、换引用编号、换选择器，通常只是在原地打转：\n"
            "控件和页面不会因为重试而改变行为，而每次重新读取页面都会让上一轮拿到的\n"
            "句柄/引用失效，于是永远在追新的句柄。\n\n"
            "请立刻停下来，从下面四条里选一条并执行：\n"
            "1. **先检索再动手**：本机是否已有处理同类任务的技能、脚本、记忆或文档"
            "（技能目录、项目的 memory、之前写过的脚本）？有就复用，不要从零摸索；\n"
            "2. **压成单次执行**：把「取句柄 → 操作 → 校验」合并成一次调用，"
            "在页面内一次性设值并派发事件，然后**立刻读回校验**，不要跨多次调用持有句柄；\n"
            "3. **换一个工具**：同一目标换另一类工具达成（脚本、接口、读文件、别的 MCP）；\n"
            "4. 如果确实无法推进，停止并明确报告：卡在哪一步、试过哪些方法、需要用户提供什么。\n\n"
            "不要再用同类操作重试。"
        )
    return {"role": "user", "content": head + body}



def build_injection(info):
    return {
        "role": "user",
        "content": (
            "【系统介入·循环检测】\n"
            "你已经连续 %d 次用完全相同的参数调用同一个工具，环境状态没有任何变化。\n"
            "上次调用的参数是：%s\n\n"
            "继续这样调用不会产生新结果。你必须立即从下面三条路里选一条并执行：\n"
            "1. 换一个参数不同的调用（例如换选择器、换等待条件、改成读取实际状态而不是再查一次）；\n"
            "2. 换用另一个工具来达成目标；\n"
            "3. 如果确实无法推进，停止并明确告诉用户：卡在哪一步、你试过什么、需要用户提供什么。\n\n"
            "不要再重复上一次的调用。"
        ) % (info["count"], info["preview"]),
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "loopguard/1.0"

    def log_message(self, fmt, *a):
        pass

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _forward(self, method, raw, path):
        url = ARGS.upstream.rstrip("/") + path
        hdrs = {}
        for k, v in self.headers.items():
            if k.lower() in ("host", "content-length", "connection",
                             "accept-encoding", "transfer-encoding"):
                continue
            hdrs[k] = v
        req = Request(url, data=raw if raw else None, headers=hdrs, method=method)
        try:
            return urlopen(req, timeout=ARGS.timeout)
        except HTTPError as e:
            return e
        except URLError as e:
            self.send_error(502, "upstream unreachable: %s" % e)
            return None

    def _relay(self, resp):
        status = getattr(resp, "status", None) or getattr(resp, "code", 502)
        self.send_response(status)
        self.send_header("Content-Type",
                         resp.headers.get("Content-Type", "application/json"))
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        # 用 read1：拿到多少发多少。用 read(n) 会阻塞到凑满 n 字节，
        # 流式响应的首 token 会被扣住（TTFT 从毫秒级变成数秒）。
        reader = getattr(resp, "read1", None) or resp.read
        while True:
            chunk = reader(4096)
            if not chunk:
                break
            self.wfile.write(b"%X\r\n" % len(chunk) + chunk + b"\r\n")
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def _handle(self, method):
        raw = self._body()
        path = self.path
        body = None
        if raw and path.rstrip("/").endswith(("/chat/completions", "/messages")):
            try:
                body = json.loads(raw)
            except Exception:
                body = None
            if isinstance(body, dict):
                # ── 前置归一化：tool 消息的 content 必须是字符串 ──
                # 放在所有判断之前，因为 ninfer 的这条校验比日志更早触发 ——
                # 一旦被拒，引擎侧完全不留记录，只能看到客户端那句 400。
                try:
                    _tf = normalize_message_shapes(body)
                    if _tf:
                        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                        _kinds = {}
                        for _x in _tf:
                            _k = _x.get("kind")
                            if _k:
                                _kinds[_k] = _kinds.get(_k, 0) + 1
                        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                             "event": "msg_shape_coerced",
                             "count": len(_tf), "kinds": _kinds,
                             "items": _tf[:6],
                             "session": session_key(body)})
                except Exception as e:
                    # fail-open：归一化自身出错时不要连累请求
                    log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                         "event": "tool_content_error", "err": str(e)[:200]})
                # ── 事前判断：规则层决定是否值得开思考 ──
                # 默认只在客户端**没有明确表态**时才介入。但这条"尊重客户端"的规则有
                # 一种极难发现的失效：客户端只要传了 enable_thinking（哪怕值是 false），
                # 整个分档就被跳过 —— 服务一切正常、只是悄悄不思考了。
                # 实测（2026-11-28）：同一个问题不传参 5.9s 走了 micro，传
                # enable_thinking:false 只花 3.4s 且日志里连一条 pre_think 都没有。
                # 处置：默认仍尊重（记 event=client_thinking 留痕），
                #       --override-client on 则无视客户端表态、强制接管。
                # ── 判据消息快照：必须在任何改写之前取 ──
                # micro 两段式（inject_thought）会往 messages 末尾追加一条 role=user
                # 把思考塞回上下文；history_streak / family_streak 遇到非 assistant 就停，
                # 之后再算就恒为 0。此处只复制列表（元素共享即可），不改 body。
                _judge_msgs = list(body.get("messages") or [])
                _OVR = (ARGS.override_client == "on")
                if (ARGS.think_level not in ("", "off")
                        and ("enable_thinking" not in body or _OVR)
                        and ("reasoning_effort" not in body or _OVR)):
                    try:
                        import think_router
                        _sk = session_key(body)
                        with LOCK:
                            _rs = (STATE.get(_sk) or {}).get("router") or {}
                        need, reasons, score, _new_rs = think_router.decide(body, _rs)
                        with LOCK:
                            _state(_sk)["router"] = _new_rs
                        decided = None            # None=未定，True/False=已定
                        g_deep = None             # jev 的连续深度分，决定用哪一档
                        # ── 这一步的性质（客观信号，不靠猜）──
                        #   has_tools  : 有工具 ⇒ Agent 执行，不是闲聊
                        #   first_step : 还没产生过 tool_calls ⇒ 开局规划
                        #   user_len   : Agent 循环里的「继续」只有几字，长文本才是新需求
                        _msgs_all = body.get("messages") or []
                        _has_tools = bool(body.get("tools"))
                        _first_step = not any(
                            (m.get("tool_calls") or [])
                            for m in _msgs_all if isinstance(m, dict))
                        _user_len = 0
                        for _m in reversed(_msgs_all):
                            if isinstance(_m, dict) and _m.get("role") == "user":
                                _uc = _m.get("content")
                                _user_len = len(_uc) if isinstance(_uc, str) else 0
                                break
                        # ── 可选：语义判断（JevStyle 0.8B，约 0.6-1.0s）──
                        # gray  : 规则层信号弱(|score|<2)时才问语义模型（推荐，省延迟）
                        # always: 每请求都问（最准，代价 +0.7s）
                        # off   : 不问
                        if ARGS.gate_mode != "off" and ARGS.gate_url:
                            # gray 档只问"真正的灰区"：score 0..1
                            # 且**失败签名没变就复用上次语义结论** —— 否则同一会话每步都问，
                            # 摘要越来越长，实测延迟从 0.6s 涨到 2.3s，且结果恒为"要思考"。
                            _sig_now = (_new_rs or {}).get("fail_sig")
                            _cache = (STATE.get(_sk) or {}).get("gate") or {}
                            _reuse = (_cache.get("sig") == _sig_now
                                      and _cache.get("mode") == ARGS.gate_mode)
                            # Agent 场景（有工具）不问 jev：档位由 plan_level 按步骤性质定，
                            # 语义分数不参与决策，问了纯属白花 0.6-2.3s。
                            ask = (ARGS.gate_mode == "always") or (
                                (0 <= score < 2) and not _reuse and not _has_tools)
                            if ask:
                                try:
                                    payload = json.dumps({"request": body},
                                                         ensure_ascii=False).encode()
                                    req = Request(ARGS.gate_url.rstrip("/") + "/judge",
                                                  data=payload,
                                                  headers={"Content-Type": "application/json"},
                                                  method="POST")
                                    g = json.loads(urlopen(req, timeout=ARGS.gate_timeout).read())
                                    g_deep = float(g.get("deep") or 0.0)
                                    g_need = bool(g.get("need_thinking"))
                                    decided = g_need
                                    # 融合 OR：任一判"要思考"就开（漏判代价更高）
                                    need = need or g_need
                                    reasons = list(reasons) + [
                                        "deep=%.2f(%sms)" % (g_deep, g.get("ms", "?"))]
                                    # 写缓存：同签名下不再重复问（省 0.6-2.3s）。
                                    # 必须连 deep 一起存，否则复用路径拿不到分数、只能退回布尔。
                                    with LOCK:
                                        _state(_sk)["gate"] = {
                                            "sig": _sig_now, "need": g_need,
                                            "deep": g_deep, "mode": ARGS.gate_mode}
                                    # 恒记一条：need=False 时也要能看见 jev 给了多少分，
                                    # 否则「判 fast」的请求在日志里完全消失，无法调阈值。
                                    log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                         "event": "gate", "deep": g_deep,
                                         "need": g_need, "score": score,
                                         "ms": g.get("ms"),
                                         "prompt_tok": est_prompt_tokens(body),
                                         "session": _sk})
                                except Exception as e:
                                    reasons = list(reasons) + ["gate_err:%s" % str(e)[:60]]
                            elif (0 <= score < 2) and _reuse:
                                # 复用上次语义结论；但复用的「要思考」不能无限延续，否则又是粘滞
                                # （实测连续 8 步 gate_reuse=True → 全程思考）
                                _streak = (_new_rs or {}).get("think_streak", 0)
                                _cap = getattr(think_router, "MAX_THINK_STREAK", 2)
                                if _cache.get("need") and _streak <= _cap:
                                    need = True
                                    g_deep = _cache.get("deep")   # 复用分数，才能复用档位
                                    reasons = list(reasons) + [
                                        "gate_reuse=True(streak=%d,deep=%s)"
                                        % (_streak, g_deep)]
                                else:
                                    need = False
                                    reasons = list(reasons) + [
                                        "gate_reuse 停(已连续思考 %d 次)" % _streak]
                        _lv = ARGS.think_level
                        if _lv == "auto":
                            # 分档决策：不再以 need(布尔) 为总闸。
                            # 旧版 need=False 时彻底不干预，长 prompt 灰区一律 off，
                            # 实测让 Agent 会话 88% 的请求零思考。
                            _hs = int((STATE.get(_sk) or {}).get("high_streak") or 0)
                            _target, why_src = plan_level(
                                has_tools=_has_tools, first_step=_first_step,
                                new_fail=bool((_new_rs or {}).get("new_fail")),
                                fam_stuck=bool((_new_rs or {}).get("fam_stuck")),
                                deep=g_deep, score=score,
                                ptok=est_prompt_tokens(body),
                                high_streak=_hs, user_len=_user_len)
                            if _target == "off":
                                real, why = "off", why_src
                            else:
                                real, why = apply_think_level(body, _target)
                                why = "%s -> %s" % (why_src, why)
                            _stuck_now = (bool((_new_rs or {}).get("new_fail"))
                                          or bool((_new_rs or {}).get("fam_stuck")))
                            with LOCK:
                                # 受阻期间 streak 单调累积，恢复正常才归零。
                                # 否则「high,high,micro」反复震荡 —— 工具彻底坏掉时
                                # 仍有 2/3 的步骤在付 90s。
                                if real == "high":
                                    _state(_sk)["high_streak"] = _hs + 1
                                elif not _stuck_now:
                                    _state(_sk)["high_streak"] = 0
                            if real != "off":
                                # 必须立刻写回 raw，否则只改内存对象、上游收不到
                                raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                            log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                 "event": "pre_think", "path": path,
                                 "score": score, "reasons": reasons[:6],
                                 "gate": decided, "deep": g_deep,
                                 "think_level": real, "think_why": why,
                                 "has_tools": _has_tools, "first": _first_step,
                                 "user_len": _user_len, "high_streak": _hs,
                                 "prompt_tok": est_prompt_tokens(body),
                                 "session": _sk})
                        elif need:
                            # 手动档位（--think-level low/high/micro）：仍只在 need 时生效
                            real, why = apply_think_level(body, _lv)
                            # 必须立刻写回 raw，否则只改内存对象、上游收不到
                            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                            rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   "event": "pre_think", "path": path,
                                   "score": score, "reasons": reasons[:6],
                                   "gate": decided, "deep": g_deep,
                                   "think_level": real, "think_why": why,
                                   "prompt_tok": est_prompt_tokens(body),
                                   "session": session_key(body)}
                            log(rec)
                    except Exception as e:
                        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                             "event": "router_error", "err": str(e)[:200]})
                elif (ARGS.think_level not in ("", "off") and not _OVR
                        and ("enable_thinking" in body or "reasoning_effort" in body)):
                    # 客户端自带 thinking 参数 ⇒ 分档整体被跳过。这种失效没有报错、
                    # 速度反而更快，只能靠留痕发现；每会话只记一次，避免刷屏。
                    _skc = session_key(body)
                    with LOCK:
                        _logged = _state(_skc).get("client_said_logged")
                        _state(_skc)["client_said_logged"] = True
                    if not _logged:
                        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                             "event": "client_thinking",
                             "enable_thinking": body.get("enable_thinking"),
                             "reasoning_effort": body.get("reasoning_effort"),
                             "note": "客户端自带 thinking 参数，loopguard 分档未生效；"
                                     "要强接管用 --override-client on",
                             "session": _skc})

                # fail-open：判断层自身出错必须放行，代理的 bug 不该断用户的请求
                try:
                    act, info = check(body, msgs=_judge_msgs)
                except Exception as _e:
                    act, info = "pass", None
                    log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                         "event": "check_error", "err": "%s: %s" % (type(_e).__name__, _e)})
                if act in ("inject", "inject_family", "inject_card", "inject_audit",
                           "inject_verify", "inject_ledger", "inject_contrast"):
                    if act == "inject":
                        body.setdefault("messages", []).append(build_injection(info))
                    elif act == "inject_contrast":
                        # 对照闸：也不剥工具 —— 它要用工具重新取真实值
                        body.setdefault("messages", []).append(build_contrast_hint(info))
                    elif act == "inject_ledger":
                        # 关键：**不剥工具**。剥工具会让它写完报告就收工
                        # （2026-11-30 靶场 STEP7 实测：no tool_calls 直接结束）。
                        # 这里要的是"先说清假设，再在同一轮继续动手"。
                        body.setdefault("messages", []).append(build_ledger_demand(info))
                    elif act == "inject_card":
                        body.setdefault("messages", []).append(build_card_hint(info.get("_card") or {}))
                    elif act == "inject_verify":
                        # 假成功纠正：不剥工具（它需要用 snapshot 验证）
                        body.setdefault("messages", []).append(build_verify_hint(info))
                    elif act == "inject_audit":
                        body.setdefault("messages", []).append(build_audit_hint(info))
                        # 剥工具是审计的一部分：实测只剥工具它会伪造 tool_call，
                        # 只给问题它会继续调工具；两者同时才有 0 次调用。
                        body.pop("tools", None)
                        body.pop("tool_choice", None)
                        body.pop("parallel_tool_calls", None)
                    else:
                        body.setdefault("messages", []).append(build_family_hint(info))
                    # 关键：卡住时**升级思考**。
                    # 实测（tools/test_strategy_switch.py，3/3 稳定）：
                    #   不思考 -> 继续点同一个按钮（第 17 次）
                    #   开思考 -> 改走 http_post 直接发接口
                    # 思考让模型跳出"跟 UI 搏斗"的局部最优；平时不思考保速度。
                    # 受阻是 forced 路径：即使客户端没表态也要升。
                    # auto 档在重复检测这里直接给 high（不是 low）：能重复到第 3 次，
                    # 说明 micro/low 都救不回来，此时唯一有意义的是最深那一档。
                    _up = "high" if ARGS.think_level == "auto" else (ARGS.think_level or "off")
                    _tlv, _why = apply_think_level(body, _up, forced=True)
                    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                           "event": act, "path": path,
                           "thinking_upgraded": _tlv not in ("off", "client"),
                           "think_level": _tlv, "think_why": _why}
                    rec.update({k: v for k, v in info.items() if not k.startswith("_")})
                    log(rec)
                elif info:
                    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                           "event": "pass", "path": path}
                    rec.update({k: v for k, v in info.items() if not k.startswith("_")})
                    log(rec)
        # 账本回放（每轮一次，替换旧的那条）：把模型自己写的否定清单搬到上下文最末端。
        # 为什么必须回放：账本写在几十条消息之前时，模型的注意力已经不在那儿了 ——
        # 实测它会把"已排除"的假设重新捡起来再试一遍。回放是"工作记忆"，不是提示。
        # 只在确有账本时做；没有账本就交给 inject_ledger 去要。
        if isinstance(body, dict):
            try:
                _msgs_now = body.get("messages") or []
                _led = extract_ledger(_msgs_now)
                if _led:
                    _trimmed = drop_ledger_replay(_msgs_now)
                    _trimmed.append(build_ledger_replay(_led))
                    body["messages"] = _trimmed
                    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                         "event": "ledger_replay", "path": path,
                         "chars": len(_led), "session": session_key(body)})
            except Exception as _e:
                log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": "ledger_replay_error",
                     "err": "%s: %s" % (type(_e).__name__, _e)})
        # 上下文压缩 + 目标常驻：只改发给引擎的这份，客户端历史不动。
        # 顺序必须在 check() 与账本回放之后 —— 判据要看原文，压缩后的内容不该参与判定。
        if isinstance(body, dict):
            try:
                _msgs_c = body.get("messages") or []
                _pb = est_prompt_tokens(body)
                if ARGS.ctx_compress == "off":
                    # 关掉压缩 = 保住前缀缓存。
                    # 实测（2026-12-03）：经代理的 4 步 agent 循环 cached_tokens
                    # [0,0,0,10240]，直连引擎 [64,4313,8356,12366] —— 压缩把
                    # 每步的前缀都改了，块对不上，缓存全废。
                    _cn, _csaved = 0, 0
                else:
                    _cn, _csaved = compress_tool_outputs(_msgs_c)
                if _pb >= _PIN_MIN_PROMPT and ARGS.ctx_compress != "off":
                    _pin = build_goal_pin(_msgs_c)
                    if _pin:
                        body["messages"] = drop_goal_pin(_msgs_c) + [_pin]
                        _msgs_c = body["messages"]
                if _cn or (_pb >= _PIN_MIN_PROMPT):
                    _pa = est_prompt_tokens(body)
                    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    # 按角色统计字符数：用来回答"这 90K prompt 到底是谁占的"。
                    # 没有这个分解，就分不清该压旧工具输出还是该收对话本身。
                    _rc = {}
                    for _m in (_msgs_c or []):
                        if not isinstance(_m, dict):
                            continue
                        _c = _m.get("content")
                        _n = len(_c) if isinstance(_c, str) else len(
                            json.dumps(_c, ensure_ascii=False)) if _c is not None else 0
                        _rc[_m.get("role") or "?"] = _rc.get(_m.get("role") or "?", 0) + _n
                    log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": "ctx_compress",
                         "path": path, "tool_msgs": _cn, "chars_saved": _csaved,
                         "prompt_before": _pb, "prompt_after": _pa,
                         "role_chars": _rc, "n_msgs": len(_msgs_c or []),
                         "pinned": _pb >= _PIN_MIN_PROMPT,
                         "session": session_key(body)})
            except Exception as _e:
                log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": "ctx_compress_error",
                     "err": "%s: %s" % (type(_e).__name__, _e)})
        resp = self._forward(method, raw, path)
        if resp is None:
            return
        try:
            self._relay(resp)
        finally:
            try:
                resp.close()
            except Exception:
                pass

    def do_POST(self):
        self._handle("POST")

    def do_GET(self):
        self._handle("GET")


def main():
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--upstream", default="http://127.0.0.1:8080")
    ap.add_argument("--limit", type=int, default=3,
                    help="同一 tool_call 连续相同 N 次即注入纠正")
    ap.add_argument("--family-limit", type=int, default=6,
                    help="同一策略层（同一工具族）连续 N 步无进展即提示换层")
    ap.add_argument("--ledger-at", type=int, default=2,
                    help="同族连续 N 步且没有账本/账本未更新时，要求它写否定清单（默认 2）")
    ap.add_argument("--ctx-compress", default="on", choices=["on", "off"],
                    help="off = 不压缩旧工具输出、不贴目标常驻（保住前缀缓存，代价是长上下文变慢）")
    ap.add_argument("--contrast", default="on", choices=["on", "off"],
                    help="账本自相矛盾闸：预期≠实测却判一致时打回（默认 on）")
    ap.add_argument("--audit-at", type=int, default=6,
                    help="同族连续 N 步且无经验卡时，剥工具做一次假设审计（五问）")
    ap.add_argument("--gate-url", default="",
                    help="语义判断网关地址，如 http://127.0.0.1:8766（留空则只用规则层）")
    ap.add_argument("--gate-mode", default="off", choices=["off", "gray", "always"],
                    help="off=只用规则；gray=规则信号弱时才问语义模型；always=每请求都问")
    ap.add_argument("--auto-think", default="off", choices=["on", "off"],
                    help="[兼容保留] on 等价于 --think-level auto")
    ap.add_argument("--think-level", default="", choices=["", "off", "micro", "low", "high", "auto"],
                    help="思考档位。off=不思考；micro=两段式短思考(约120tok)；"
                         "low=reasoning_effort=low；high=xhigh；"
                         "auto=按步骤性质分档：Agent开局low / 执行步micro / 受阻high / 纯对话看语义分。"
                         "留空则沿用 --auto-think 的旧语义")
    ap.add_argument("--override-client", default="off", choices=["on", "off"],
                    help="on=即使客户端自带 enable_thinking/reasoning_effort 也强制接管分档；"
                         "off=尊重客户端（默认）。注意客户端传 false 同样会让分档整体失效，"
                         "日志里会记 event=client_thinking（每会话一次）")
    ap.add_argument("--gate-timeout", type=int, default=3)
    ap.add_argument("--cards", default="~/exp/cards.jsonl",
                    help="经验库卡片（JSONL）。空文件或不存在则禁用。")
    ap.add_argument("--timeout", type=int, default=1800)
    ARGS = ap.parse_args()
    if not ARGS.think_level:
        # 向后兼容：老的 --auto-think on 等价于 --think-level auto
        ARGS.think_level = "auto" if ARGS.auto_think == "on" else "off"
    srv = ThreadingHTTPServer(("0.0.0.0", ARGS.port), Handler)
    srv.daemon_threads = True
    print("loopguard on :%d -> %s (limit=%d family=%d think_level=%s gate=%s) log=%s"
          % (ARGS.port, ARGS.upstream, ARGS.limit, ARGS.family_limit,
             ARGS.think_level, ARGS.gate_mode, LOG_PATH), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
