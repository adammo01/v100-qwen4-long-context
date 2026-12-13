#!/usr/bin/env python3
"""隔离测 micro 两段式：直接调 loopguard 的 micro_think + inject_thought。

不受 Agent 循环干扰（不带 tools），只回答一个问题：
30K 长上下文下，120 token 的思考够不够把判断题从"答错"救到"答对"，
以及它比 low（87s）便宜多少。

基线（同题，tools/verify_think_longctx.py 实测）：
  off  6.4s   0/4（直接去调工具，不给判断）
  low  87.1s  4/4
"""
import json
import sys
import time
import urllib.request

sys.path.insert(0, "/tmp/lgtest")
import loopguard as lg  # noqa: E402


class A:
    upstream = "http://127.0.0.1:8082"
    think_level = "micro"
    gate_url = ""
    gate_mode = "off"
    gate_timeout = 3


lg.ARGS = A()

NOISE = """
### 模块 %02d：%s
文件路径：internal/%s/handler.go
职责：处理 %s 相关请求，调用 store 层。
已知问题：部分错误路径没有回滚事务。
依赖：internal/store、internal/mq、internal/cache
"""
MODS = [("order", "订单"), ("payment", "支付"), ("refund", "退款"), ("inventory", "库存"),
        ("coupon", "优惠券"), ("user", "用户"), ("auth", "鉴权"), ("notify", "通知"),
        ("report", "报表"), ("export", "导出"), ("upload", "上传"), ("search", "搜索"),
        ("cart", "购物车"), ("address", "地址"), ("invoice", "发票"), ("settle", "结算"),
        ("risk", "风控"), ("audit", "审计"), ("config", "配置"), ("gateway", "网关")]
parts = []
for i, (en, cn) in enumerate(MODS):
    for j in range(3):
        parts.append(NOISE % (i * 3 + j, cn, en, cn))
CTX = "".join(parts) + """
### 关键实现细节（internal/payment/store.go）
func (s *Store) WithTx(fn func(tx *sql.Tx) error) error { ... }
注意：只有 payment 和 refund 两个模块使用了 WithTx，order 模块直接调 s.db.Exec，没有事务。
"""

TASK = """基于上面的模块清单，回答：如果我要给 order 模块的"扣减库存 + 创建订单"加上事务保护，
最小改动是什么？需要动哪些文件？有哪些模块会因此受影响？给出具体判断。"""

CHECKS = [
    ("认出 order 无事务", ["没有事务", "直接调", "未使用", "s.db.Exec", "Db.Exec", "无事务"]),
    ("给出最小改动", ["WithTx", "事务", "Begin"]),
    ("点名具体文件", ["order", ".go", "store"]),
    ("列出受影响模块", ["inventory", "库存", "payment", "refund"]),
]


def post(body, timeout=600):
    req = urllib.request.Request(
        lg.ARGS.upstream + "/v1/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        obj = json.loads(r.read())
    return obj, time.time() - t0


base = {"model": "qwen3.8-27b",
        "messages": [{"role": "system", "content": "你是资深 Go 后端工程师。" + CTX},
                     {"role": "user", "content": TASK}],
        "max_tokens": 2500}

print("prompt≈%d tok（粗估）" % (len(json.dumps(base, ensure_ascii=False)) // 3))
print("-" * 78)

# 第一段：只买思考
t0 = time.time()
thought = lg.micro_think(base)
t1 = time.time()
print("第一段（买思考）: %.1fs  思考 %d 字" % (t1 - t0, len(thought)))

if not thought:
    print("!! 第一段空思考，micro 不成立")
    sys.exit(1)
print("  [思考前 200 字] " + thought[:200].replace("\n", " "))

# 第二段：塞回思考，要答案
body2 = json.loads(json.dumps(base))
lg.inject_thought(body2, thought)
obj, wall = post(body2)
print("\n第二段（要答案）: %.1fs" % wall)
ch = (obj.get("choices") or [{}])[0]
msg = ch.get("message") or {}
content = msg.get("content") or ""
rc2 = msg.get("reasoning_content") or ""
hit = [n for n, keys in CHECKS if any(k in content for k in keys)]

print("finish=%s 思考字=%d 答案字=%d" % (ch.get("finish_reason"), len(rc2), len(content)))
print("命中 %d/%d：%s" % (len(hit), len(CHECKS), ", ".join(hit)))
print("合计墙钟 %.1fs（对照：off 6.4s / low 87.1s）" % (t1 - t0 + wall))
print("\n[答案前 400 字]")
print(content[:400].replace("\n", " "))
