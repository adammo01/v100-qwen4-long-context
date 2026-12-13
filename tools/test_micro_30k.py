#!/usr/bin/env python3
"""30K 长上下文 + 执行步：micro 档（两段式）能否真的判对，代价多少。

对照基线（tools/verify_think_longctx.py 同题实测）：
  off  = 0/4 命中，6.4s（直接去调工具，不给判断）
  low  = 4/4 命中，87.1s
本次要回答：micro（Agent 执行步的实际档位）落在哪。
"""
import json
import sys
import time
import urllib.request

URL = "http://127.0.0.1:8080/v1/chat/completions"   # 经 loopguard，走真实分档

NOISE = """
### 模块 %02d：%s
文件路径：internal/%s/handler.go
职责：处理 %s 相关请求，调用 store 层。
已知问题：部分错误路径没有回滚事务；日志里用 log.Printf 而非结构化日志。
依赖：internal/store、internal/mq、internal/cache
最近改动：2026-11-%02d 由 %s 修改了重试逻辑，把 3 次改为 5 次。
"""
MODS = [("order", "订单"), ("payment", "支付"), ("refund", "退款"), ("inventory", "库存"),
        ("coupon", "优惠券"), ("user", "用户"), ("auth", "鉴权"), ("notify", "通知"),
        ("report", "报表"), ("export", "导出"), ("upload", "上传"), ("search", "搜索"),
        ("cart", "购物车"), ("address", "地址"), ("invoice", "发票"), ("settle", "结算"),
        ("risk", "风控"), ("audit", "审计"), ("config", "配置"), ("gateway", "网关")]
parts = []
for i, (en, cn) in enumerate(MODS):
    for j in range(3):
        parts.append(NOISE % (i * 3 + j, cn, en, cn, (i % 28) + 1, "dev%d" % (i % 7)))
CTX = "".join(parts) + """
### 关键实现细节（internal/payment/store.go）
func (s *Store) WithTx(fn func(tx *sql.Tx) error) error {
    tx, err := s.db.Begin()
    if err != nil { return err }
    if err := fn(tx); err != nil { tx.Rollback(); return err }
    return tx.Commit()
}
注意：只有 payment 和 refund 两个模块使用了 WithTx，order 模块直接调 s.db.Exec，没有事务。
"""

TASK = """基于上面的模块清单和已读到的代码，回答：如果我要给 order 模块的"扣减库存 + 创建订单"加上事务保护，
最小改动是什么？需要动哪些文件？有哪些模块会因为这次改动受影响？请给出具体判断，不要泛泛而谈。"""

TOOLS = [{"type": "function", "function": {
    "name": "read_file", "description": "读取文件",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                   "required": ["path"]}}}]

# 构造"执行步"结构：已经有 tool_calls 历史、信息已给全，最后是短指令
# —— 这样才能命中 micro，且模型没有理由再调工具（该给结论了）
MSGS = [
    {"role": "system", "content": "你是资深 Go 后端工程师。" + CTX},
    {"role": "user", "content": TASK},
    {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function",
         "function": {"name": "read_file", "arguments": '{"path":"internal/order/handler.go"}'}}]},
    {"role": "tool", "tool_call_id": "c1",
     "content": "package order\n\n"
                "// Create 下单：先扣库存再写订单，两步都是独立 Exec，没有事务\n"
                "func (h *Handler) Create(w http.ResponseWriter, r *http.Request) {\n"
                "    h.store.Db.Exec(\"UPDATE inventory SET qty=qty-1 WHERE sku=?\", sku)\n"
                "    h.store.Db.Exec(\"INSERT INTO orders(sku,uid) VALUES(?,?)\", sku, uid)\n"
                "}\n"
                "// 同目录另有 cancel.go / query.go，均调用 h.store.Db 或 h.store.WithTx"},
    {"role": "user", "content": "继续"},
]

CHECKS = [
    ("认出 order 无事务", ["没有事务", "直接调", "未使用", "s.db.Exec", "Db.Exec"]),
    ("给出最小改动", ["WithTx", "事务", "Begin", "封装"]),
    ("点名具体文件", ["order", ".go", "store"]),
    ("列出受影响模块", ["inventory", "库存", "payment", "refund"]),
]

body = {"model": "qwen3.8-27b", "messages": MSGS, "tools": TOOLS, "max_tokens": 2500}
req = urllib.request.Request(URL, data=json.dumps(body, ensure_ascii=False).encode(),
                             headers={"Content-Type": "application/json"}, method="POST")
t0 = time.time()
with urllib.request.urlopen(req, timeout=600) as r:
    obj = json.loads(r.read())
wall = time.time() - t0
ch = (obj.get("choices") or [{}])[0]
msg = ch.get("message") or {}
content = msg.get("content") or ""
rc = msg.get("reasoning_content") or ""
hit = [n for n, keys in CHECKS if any(k in content for k in keys)]

print("prompt≈%d tok 墙钟=%.1fs 思考字=%d 答案字=%d finish=%s"
      % (len(json.dumps(MSGS, ensure_ascii=False)) // 3, wall, len(rc), len(content),
         ch.get("finish_reason")))
print("命中 %d/%d：%s" % (len(hit), len(CHECKS), ", ".join(hit)))
print("\n[答案前 350 字]")
print(content[:350].replace("\n", " "))
