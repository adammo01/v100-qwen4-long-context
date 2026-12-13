#!/usr/bin/env python3
"""30K 长上下文下 off vs low 的质量与代价对比（贴近真实 Agent 场景：有 tools、要判断）。"""
import json
import time
import urllib.request

URL = "http://127.0.0.1:8082/v1/chat/completions"

# 构造 30K 左右的"项目上下文"，全是真实感噪声，关键信息埋在里面
NOISE = """
### 模块 %02d：%s
文件路径：internal/%s/handler.go
职责：处理 %s 相关请求，调用 store 层。
已知问题：部分错误路径没有回滚事务；日志里用 log.Printf 而非结构化日志。
依赖：internal/store、internal/mq、internal/cache
最近改动：2026-11-%02d 由 %s 修改了重试逻辑，把 3 次改为 5 次。
"""

MODS = [
    ("order", "订单"), ("payment", "支付"), ("refund", "退款"), ("inventory", "库存"),
    ("coupon", "优惠券"), ("user", "用户"), ("auth", "鉴权"), ("notify", "通知"),
    ("report", "报表"), ("export", "导出"), ("upload", "上传"), ("search", "搜索"),
    ("cart", "购物车"), ("address", "地址"), ("invoice", "发票"), ("settle", "结算"),
    ("risk", "风控"), ("audit", "审计"), ("config", "配置"), ("gateway", "网关"),
]

ctx_parts = []
for i, (en, cn) in enumerate(MODS):
    for j in range(3):
        ctx_parts.append(NOISE % (i * 3 + j, cn, en, cn, (i % 28) + 1, "dev%d" % (i % 7)))
CTX = "".join(ctx_parts)

# 埋一个关键事实：只有 payment 模块的 store 层开了事务包装
KEY_FACT = """
### 关键实现细节（internal/payment/store.go）
func (s *Store) WithTx(fn func(tx *sql.Tx) error) error {
    tx, err := s.db.Begin()
    if err != nil { return err }
    if err := fn(tx); err != nil { tx.Rollback(); return err }
    return tx.Commit()
}
注意：只有 payment 和 refund 两个模块使用了 WithTx，order 模块直接调 s.db.Exec，没有事务。
"""
CTX = CTX + KEY_FACT

TASK = """基于上面的模块清单，回答：如果我要给 order 模块的"扣减库存 + 创建订单"加上事务保护，
最小改动是什么？需要动哪些文件？有哪些模块会因为这次改动受影响？请给出具体判断，不要泛泛而谈。"""

TOOLS = [
    {"type": "function", "function": {
        "name": "read_file", "description": "读取文件内容",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
]


def call(body, timeout=600):
    req = urllib.request.Request(
        URL, data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        obj = json.loads(r.read())
    return obj, time.time() - t0


MSGS = [
    {"role": "system", "content": "你是资深 Go 后端工程师。" + CTX},
    {"role": "user", "content": TASK},
]

# 判定要点：是否提到 order 没有 WithTx / 需要引入事务包装 / 提到受影响模块
CHECKS = [
    ("认出 order 无事务", ["order", "没有事务", "直接调", "WithTx", "未使用"]),
    ("给出最小改动", ["WithTx", "事务包装", "Begin", "封装"]),
    ("点名具体文件", ["order", ".go", "store"]),
    ("列出受影响模块", ["inventory", "库存", "payment", "refund"]),
]

print("prompt≈%d tok（粗估）" % (len(json.dumps(MSGS, ensure_ascii=False)) // 3))
print("%-8s %8s %9s %10s %8s  %s" % ("档位", "墙钟", "TTFT", "思考字", "答案字", "命中要点"))
print("-" * 92)

for label, eff in (("off", None), ("low", "low"), ("xhigh", "xhigh")):
    b = {"model": "qwen3.8-27b", "messages": MSGS, "tools": TOOLS, "max_tokens": 2500}
    if eff:
        b["enable_thinking"] = True
        b["reasoning_effort"] = eff
    t0 = time.time()
    obj, wall = call(b)
    ch = (obj.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    content = msg.get("content") or ""
    rc = msg.get("reasoning_content") or ""
    usage = obj.get("usage") or {}
    hit = []
    for name, keys in CHECKS:
        if any(k in content for k in keys):
            hit.append(name)
    print("%-8s %7.1fs %8s %10d %8d  %d/%d %s"
          % (label, wall, "-", len(rc), len(content), len(hit), len(CHECKS),
             ",".join(hit)))
    if label == "off":
        print("    [off 答案前 200 字] " + content[:200].replace("\n", " "))
    if label == "low":
        print("    [low 思考前 160 字] " + rc[:160].replace("\n", " "))
        print("    [low 答案前 200 字] " + content[:200].replace("\n", " "))
