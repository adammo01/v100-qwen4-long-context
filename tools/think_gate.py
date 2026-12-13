#!/usr/bin/env python3
"""
think_gate — 用 JevStyle 0.8B 判断「这个请求该不该开思考」，暴露成极简 HTTP

设计原因：
  loopguard 是零依赖纯标准库脚本，不该背 jev_style/torch 依赖；
  所以把语义判断单独做成一个 venv 里跑的小服务，loopguard 用 urllib 调它。

启动（必须用 jev venv）：
    CUDA_VISIBLE_DEVICES="" ~/jev/.venv/bin/python ~/bin/think_gate.py --port 8766
    # 依赖 8765 上的 jev-style serve

接口：
    POST /judge
    body: {"text": "摘要文本"}  或  {"request": {...OpenAI 请求体...}}
    返回: {"deep": 0.62, "need_thinking": true, "threshold": 0.3, "ms": 940}

阈值默认 0.30：实测代价不对称（漏判=任务失败，误判=只是慢），
在 16 条困难样本上 0.30/0.35/0.40 同为 15/16，0.45 起掉到 12/16。
"""
import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ARGS = None
MODEL = None

OPTIONS = {
    "deep": ("需要深度推理：任务涉及架构设计、根因排查、机制解释、多步规划，"
             "或者工具操作已连续失败、被频率限制、控件状态不配合，"
             "需要改变策略层（例如改用接口而不是继续点页面）才能推进"),
    "fast": ("可以直接作答：寒暄、事实查询、简单算术、小改动、写一小段代码，"
             "或按明确指令输出格式固定的内容，不需要多步推理"),
}


def summarize_request(body):
    """把 OpenAI 请求压成一段给分类模型看的自然语言描述"""
    msgs = body.get("messages") or []
    lines = []
    for m in reversed(msgs):
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(seg.get("text", "") for seg in c if isinstance(seg, dict))
            lines.append("用户最新要求：%s" % str(c)[:280])
            break
    tools = [((t or {}).get("function") or {}).get("name")
             for t in (body.get("tools") or [])]
    tools = [t for t in tools if t]
    lines.append("可用工具 %d 个：%s" % (len(tools), ", ".join(tools[:12])) if tools
                 else "没有可用工具（纯对话）")
    tool_msgs = [m for m in msgs if isinstance(m, dict) and m.get("role") == "tool"]
    if tool_msgs:
        recent = [str(m.get("content"))[:90] for m in tool_msgs[-2:]]
        lines.append("最近 %d 步工具返回：%s" % (len(recent), " ｜ ".join(recent)))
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


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        if self.path.rstrip("/") not in ("/judge", "/v1/judge"):
            self.send_error(404)
            return
        try:
            payload = json.loads(raw)
            text = payload.get("text")
            if not text and payload.get("request"):
                text = summarize_request(payload["request"])
            if not text:
                raise ValueError("需要 text 或 request")
            t = time.time()
            from jev_style import choice
            res = MODEL.decide(text, {"route": choice(
                "这个请求需要开启深度推理（多花时间思考）吗？", OPTIONS)})
            p = float(res["answers"]["route"]["probabilities"].get("deep", 0.0))
            ms = int((time.time() - t) * 1000)
            out = {"deep": round(p, 4),
                   "need_thinking": p >= ARGS.threshold,
                   "threshold": ARGS.threshold, "ms": ms}
            body = json.dumps(out, ensure_ascii=False).encode()
            self.send_response(200)
        except Exception as e:
            body = json.dumps({"error": str(e)[:200]}).encode()
            self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") == "/health":
            body = json.dumps({"status": "ok", "threshold": ARGS.threshold,
                               "upstream": ARGS.jev}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)


def main():
    global ARGS, MODEL
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--jev", default="http://127.0.0.1:8765")
    ap.add_argument("--threshold", type=float, default=0.30)
    ARGS = ap.parse_args()

    from jev_style import JevStyle
    MODEL = JevStyle(base_url=ARGS.jev, timeout=60.0)
    print("think_gate on :%d -> jev %s (threshold=%.2f)"
          % (ARGS.port, ARGS.jev, ARGS.threshold), flush=True)
    srv = ThreadingHTTPServer(("127.0.0.1", ARGS.port), Handler)
    srv.daemon_threads = True
    srv.serve_forever()


if __name__ == "__main__":
    main()
