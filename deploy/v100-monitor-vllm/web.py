#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V100-S23 实时监控 —— Web 服务。

部署形态（V100 本机）：
    agent.py 同机采集 → 本进程 → SSE → 浏览器
    监听 0.0.0.0:8770，内网任何机器可直接打开。

兼容形态（本地开发机，通过 SSH 采集）：
    若 agent.py 不存在，则退化为 `ssh host python3 - < remote_agent.py` 长连接采集。

只用 Python 标准库，无需 pip 安装。
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import power_control
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
INDEX_PATH = os.path.join(BASE, "index.html")
BENCH_HTML_PATH = os.path.join(BASE, "bench.html")
USAGE_HTML_PATH = os.path.join(BASE, "usage.html")
USAGE_DB = os.path.join(BASE, "usage.db")
NINFER_LOG = os.environ.get("NINFER_LOG", "/home/ubuntu/ninfer/logs/systemd-ninfer.log")
USAGE_SOURCE = os.environ.get("V100_USAGE_SOURCE", "vllm")

# 用量账本（SQLite）。import 失败不能让整个监控起不来。
try:
    import usage_db
    usage_db.init_db(USAGE_DB)
    USAGE_ERR = None
except Exception as _e:      # pragma: no cover
    usage_db = None
    USAGE_ERR = "%s: %s" % (type(_e).__name__, _e)

# 压测直连推理引擎（绕过 loopguard 的注入，测引擎本身）
LLM_UPSTREAM = os.environ.get("LLM_UPSTREAM", "http://127.0.0.1:8082")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3.8-27b")

# vLLM（当前主力）。压测优先探测它：上游地址/模型名不再写死成已停的 ninfer。
VLLM_PORT = int(os.environ.get("V100_VLLM_PORT", "8084"))
# vLLM 在 32K 上下文下 KV 容量约 23.7 路，但**真正生效的调度上限是 --max-num-seqs**。
# 2026-12-05 实测：--max-num-seqs=8 时 12 路并发 running 钉在 8、waiting 峰值 10。
# 所以这里不按 KV 容量算，改为运行时读进程参数（读不到才用这个回退值）。
VLLM_MAX_CONC = int(os.environ.get("VLLM_MAX_CONC", "8"))

CTX_PRESETS = {"short": 500, "mid": 8000, "long": 32000}
TOKENS_PER_WORD = 5.4          # 实测：w0 w1 ... 约 5.4 token/词

# 每路取不同主题，避免并发时产出雷同
GAME_THEMES = [
    "贪吃蛇", "打砖块 breakout", "俄罗斯方块", "2048", "扫雷",
    "五子棋", "飞机大战", "跳一跳", "连连看", "迷宫寻路",
    "乒乓球 pong", "Flappy Bird 像素鸟", "翻牌记忆配对", "接水果",
    "躲避障碍赛车", "太空射击", "推箱子", "弹球打靶",
]

TASK_PROMPTS = {
    "count": ("请从 1 开始依次输出整数，每个占一行，一直输出到 800 为止。"
              "必须完整输出 1 到 800 的全部数字，中途不得停止、不得省略、不得用说明代替。"),
    "game": ("用单个 HTML 文件写一个可玩的「{theme}」小游戏，内联 CSS 和 JS，"
             "不要任何外部依赖，打开就能玩，要有计分和重开按钮。"
             "代码尽量紧凑（总长控制在 300 行内），只输出完整 HTML，不要解释、不要 markdown 围栏。"),
}

BENCH_BASELINE = {"tok_s": None}   # 最近一次 C1 的聚合吞吐，用于算加速比
# 取消信号：gen 变化或 stop=True 时 worker 主动退出。
# 之前只关前端 EventSource，后端线程仍会把 4096×8 跑完，白烧 100 秒算力。
BENCH_CTX = {"stop": False, "gen": 0}
# 引擎的 --max-concurrency，超过这个数的路数只会排队（不乱并行）
# 必须与引擎实际 --max-concurrency 一致，否则压测页的排队警告会误报或漏报。
# 2026-11-28: 引擎为 2 槽 × 262144（KV 池 524288）。
ENGINE_MAX_CONCURRENCY = int(os.environ.get("ENGINE_MAX_CONCURRENCY", "2"))


HOST = os.environ.get("MON_HOST", "0.0.0.0")
PORT = int(os.environ.get("MON_PORT", "8770"))

# SSH 模式参数（仅当 agent.py 不存在时启用）
SSH_HOST = os.environ.get("V100_HOST", "192.168.1.53")
SSH_USER = os.environ.get("V100_USER", "ubuntu")
SSH_KEY = os.path.expanduser(os.environ.get("V100_KEY", "~/.ssh/id_ed25519"))
REMOTE_AGENT_PATH = os.path.join(BASE, "remote_agent.py")

local_mode = os.path.exists(os.path.join(BASE, "agent.py"))

USAGE_COLLECTOR = None

latest = {}
conn = {"ok": False, "msg": "尚未连接", "at": 0}
subs = set()
slock = threading.Lock()


def log(msg):
    sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
    sys.stderr.flush()


def publish(obj):
    payload = "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"
    with slock:
        targets = list(subs)
    for q in targets:
        try:
            q.put_nowait(payload)
        except queue.Full:
            pass


def set_conn(ok, msg):
    conn["ok"] = ok
    conn["msg"] = msg
    conn["at"] = time.time()
    publish({"kind": "conn", "ok": ok, "msg": msg})


def collector_local():
    """同机采集：直接 import agent 模块。"""
    global latest
    try:
        import agent as agent_mod
    except Exception as e:
        set_conn(False, "agent 模块加载失败: %r" % (e,))
        return
    set_conn(True, "本机直采")
    c = agent_mod.Collector()
    while True:
        frame = c.once()
        frame["_recv"] = time.time()
        latest = frame
        frame["kind"] = "sample"
        publish(frame)
        time.sleep(1.0)


def collector_ssh():
    """SSH 模式：维持一条长连接，逐行读取 JSON 帧。"""
    global latest
    ssh_bin = "ssh"
    if not os.path.exists(REMOTE_AGENT_PATH):
        set_conn(False, "缺少 agent.py 与 remote_agent.py")
        return
    with open(REMOTE_AGENT_PATH, "r", encoding="utf-8") as f:
        remote_src = f.read()

    ssh_args = [
        ssh_bin,
        "-i", SSH_KEY,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=3",
        "-o", "ConnectTimeout=8",
        "-o", "LogLevel=ERROR",
        "%s@%s" % (SSH_USER, SSH_HOST),
        "python3", "-",
    ]
    while True:
        set_conn(False, "SSH 连接中…")
        proc = None
        try:
            proc = subprocess.Popen(
                ssh_args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            try:
                proc.stdin.write(remote_src)
                proc.stdin.close()
            except Exception as e:
                log("送入探针失败: %r" % (e,))

            def drain_err(p):
                try:
                    for line in p.stderr:
                        line = line.strip()
                        if line:
                            log("ssh: " + line)
                except Exception:
                    pass

            threading.Thread(target=drain_err, args=(proc,), daemon=True).start()

            got_first = False
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    frame = json.loads(line)
                except Exception:
                    log("跳过非 JSON 行: " + line[:120])
                    continue
                if not got_first:
                    got_first = True
                    set_conn(True, "已连接")
                frame["_recv"] = time.time()
                latest = frame
                frame["kind"] = "sample"
                publish(frame)
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
            set_conn(False, "SSH 连接结束 (code=%s)" % (proc.returncode,))
        except Exception as e:
            set_conn(False, "%s: %s" % (type(e).__name__, e))
            log("采集异常: %r" % (e,))
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
        time.sleep(3)


USAGE_UNITS = ("minute", "hour", "day", "week", "month")


def parse_ts(v):
    """时间参数：epoch 秒 / 'YYYY-MM-DDTHH:MM' / 'YYYY-MM-DD HH:MM:SS' / 'YYYY-MM-DD'。"""
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    try:
        return float(s)
    except Exception:
        pass
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return time.mktime(time.strptime(s, fmt))
        except Exception:
            continue
    return None


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        """浏览器关标签/刷新会主动断开，这类异常不该打成 traceback。"""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, OSError)):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype, extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        # 支持 gzip：跨境链路上传输量越小越不容易被截断
        gz = False
        if len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            import gzip as _gz
            body = _gz.compress(body, 6)
            gz = True
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if gz:
            self.send_header("Content-Encoding", "gzip")
        # 关掉 keep-alive：Cloudflare 隧道上复用连接会出现响应体被截断
        # （实测同一 URL 多次请求返回长度在 23875/13087/739/0 之间随机）。
        self.send_header("Connection", "close")
        self.close_connection = True
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def _handle_usage(self, path):
        from urllib.parse import urlparse, parse_qs

        if usage_db is None:
            self._json({"ok": False, "error": USAGE_ERR or "usage_db 未加载"}, 500)
            return

        sub = path[len("/api/usage/"):].strip("/")
        qs = parse_qs(urlparse(self.path).query)

        def arg(k, d=None):
            v = qs.get(k)
            return v[0] if v else d

        try:
            if sub == "snapshot":
                self._json({"ok": True, "data": usage_db.snapshot(USAGE_DB)})
                return
            if sub == "status":
                self._json({"ok": True, "data": {
                    "db": USAGE_DB,
                    "log": NINFER_LOG,
                    "source": USAGE_SOURCE,
                    "db_exists": os.path.exists(USAGE_DB),
                    "collector": (USAGE_COLLECTOR.stat if USAGE_COLLECTOR else None),
                    "err": USAGE_ERR,
                }})
                return
            if sub == "query":
                unit = arg("unit", "hour")
                if unit not in USAGE_UNITS:
                    unit = "hour"
                try:
                    limit = max(1, min(5000, int(arg("limit", "2000"))))
                except Exception:
                    limit = 2000
                data = usage_db.query(USAGE_DB, parse_ts(arg("from")), parse_ts(arg("to")),
                                      unit, limit)
                self._json({"ok": True, "data": data})
                return
            if sub == "events":
                try:
                    limit = max(1, min(2000, int(arg("limit", "120"))))
                except Exception:
                    limit = 120
                data = usage_db.query_events(USAGE_DB, parse_ts(arg("from")),
                                             parse_ts(arg("to")), limit)
                self._json({"ok": True, "data": data})
                return
            if sub == "pricing":
                self._json({"ok": True, "data": usage_db.get_pricing(USAGE_DB)})
                return
            self._json({"ok": False, "error": "未知接口: " + sub}, 404)
        except Exception as e:
            self._json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 500)

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/api/power":
            power_control.post(self)
            return
        if path == "/api/usage/pricing":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b"{}"
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "body 解析失败: %r" % (e,)}, 400)
                return
            if usage_db is None:
                self._json({"ok": False, "error": USAGE_ERR or "usage_db 未加载"}, 500)
                return
            try:
                newp = usage_db.set_pricing(USAGE_DB, payload or {})
                self._json({"ok": True, "data": newp})
            except Exception as e:
                self._json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 500)
            return
        self._json({"ok": False, "error": "not found"}, 404)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/power":
            power_control.get(self)
            return

        if path in ("/", "/index.html"):
            try:
                with open(INDEX_PATH, "rb") as f:
                    body = f.read()
            except Exception as e:
                self._send(500, "index.html 读取失败: %r" % (e,), "text/plain; charset=utf-8")
                return
            self._send(200, body, "text/html; charset=utf-8")
            return

        if path in ("/bench", "/bench.html"):
            try:
                with open(BENCH_HTML_PATH, "rb") as f:
                    body = f.read()
            except Exception as e:
                self._send(500, "bench.html 读取失败: %r" % (e,), "text/plain; charset=utf-8")
                return
            self._send(200, body, "text/html; charset=utf-8")
            return

        if path == "/api/bench/stop":
            BENCH_CTX["stop"] = True
            self._send(200, json.dumps({"ok": True, "msg": "已发送取消信号"},
                                       ensure_ascii=False),
                       "application/json; charset=utf-8")
            return

        if path == "/api/bench/stream":
            from urllib.parse import urlparse, parse_qs
            bench_run(self, parse_qs(urlparse(self.path).query))
            return

        if path == "/api/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            q = queue.Queue(maxsize=16)
            with slock:
                subs.add(q)
            try:
                head = {"kind": "conn", "ok": conn["ok"], "msg": conn["msg"]}
                self.wfile.write(("data: " + json.dumps(head, ensure_ascii=False) + "\n\n").encode("utf-8"))
                if latest:
                    snap = dict(latest)
                    snap["kind"] = "sample"
                    self.wfile.write(("data: " + json.dumps(snap, ensure_ascii=False) + "\n\n").encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=15)
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        continue
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
            except Exception:
                pass
            finally:
                with slock:
                    subs.discard(q)
            return

        if path in ("/usage", "/usage.html"):
            try:
                with open(USAGE_HTML_PATH, "rb") as f:
                    body = f.read()
            except Exception as e:
                self._send(500, "usage.html 读取失败: %r" % (e,), "text/plain; charset=utf-8")
                return
            self._send(200, body, "text/html; charset=utf-8")
            return

        if path.startswith("/api/usage/"):
            self._handle_usage(path)
            return

        if path == "/api/snapshot":
            self._send(200, json.dumps(latest, ensure_ascii=False), "application/json; charset=utf-8")
            return

        if path == "/api/health":
            self._send(
                200,
                json.dumps(
                    {
                        "mode": "local" if local_mode else "ssh",
                        "target": "%s@%s" % (SSH_USER, SSH_HOST),
                        "connected": conn["ok"],
                        "msg": conn["msg"],
                        "subscribers": len(subs),
                        "listen": "%s:%d" % (HOST, PORT),
                        "last_frame_ts": latest.get("ts"),
                        "age_s": round(time.time() - latest["_recv"], 1) if latest.get("_recv") else None,
                        "host": latest.get("host"),
                        "ip": latest.get("ip"),
                    },
                    ensure_ascii=False,
                ),
                "application/json; charset=utf-8",
            )
            return

        self._send(404, "not found", "text/plain; charset=utf-8")


def _fill_words(n_tokens):
    """生成约 n_tokens 个 token 的填充文本（英文编号词，token 比稳定）。"""
    n_words = max(1, int(n_tokens / TOKENS_PER_WORD))
    return " ".join("w%d" % i for i in range(n_words))


def _probe_health(port, timeout=0.6):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _probe_models(port, timeout=1.0):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/v1/models" % port, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        items = d.get("data") or []
        if items and isinstance(items[0], dict):
            return items[0].get("id"), items[0].get("max_model_len")
    except Exception:
        pass
    return None, None


def _vllm_max_seqs(default=None):
    """从 vLLM 进程 cmdline 读 --max-num-seqs。

    为什么要读进程参数：KV 容量算出的是「显存能装多少路」，而调度上限是
    --max-num-seqs，两者可能差很多（实测 KV 支持 23.7 路、参数只给 8 路）。
    只读 /proc/<pid>/cmdline，不落文件、不进上报帧。
    """
    try:
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open("/proc/%s/cmdline" % pid, "rb") as f:
                    raw = f.read().split(b"\0")
            except Exception:
                continue
            args = [a.decode("utf-8", "replace") for a in raw if a]
            if not args:
                continue
            joined = " ".join(args)
            if "vllm" not in joined or "serve" not in joined:
                continue
            try:
                i = args.index("--max-num-seqs")
            except ValueError:
                continue
            if i + 1 < len(args):
                try:
                    return int(args[i + 1])
                except ValueError:
                    pass
    except Exception:
        pass
    return default


def pick_engine():
    """压测上游：vLLM(8084) 优先，回退到 LLM_UPSTREAM（ninfer/llama）。

    返回 (base_url, model, engine_max, is_vllm)。
    探测而不是写死，是因为同一台机器只跑一种引擎，切回 ninfer 时无需改配置。
    """
    if _probe_health(VLLM_PORT):
        m, _ctx = _probe_models(VLLM_PORT)
        if m:
            seqs = _vllm_max_seqs(VLLM_MAX_CONC)
            return ("http://127.0.0.1:%d" % VLLM_PORT), m, seqs, True
    return LLM_UPSTREAM, LLM_MODEL, ENGINE_MAX_CONCURRENCY, False


def bench_worker(i, prompt, out_tokens, mode, q, theme=None, gen=0,
                 base=None, model=None, thinking=True):
    """单个压测请求：流式读，逐块累计，拿到 TTFT 与真实 token 数。"""
    body = {
        "model": model or LLM_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": out_tokens,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if thinking:
        # vLLM 上 Qwen4 默认开思考，压测要的是纯输出速度，关掉以免 max_tokens 被思考链吃掉
        body["chat_template_kwargs"] = {"enable_thinking": False}
    req = urllib.request.Request(
        (base or LLM_UPSTREAM).rstrip("/") + "/v1/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"}, method="POST")

    t0 = time.time()
    t_first = None
    parts = []
    n_delta = 0
    n_chars = 0          # 流式里 delta 数 ≠ token 数（spec decoding 一个 delta 可能含多 token），
                         # 所以进度用字符数估算，最终仍以 usage.completion_tokens 为准
    usage = None
    finish = None
    err = None
    last_emit = 0.0

    try:
        with urllib.request.urlopen(req, timeout=1800) as r:
            reader = getattr(r, "read1", None) or r.read
            buf = b""
            while True:
                if BENCH_CTX["stop"] or BENCH_CTX["gen"] != gen:
                    err = "已取消"
                    break
                chunk = reader(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line = line.strip()
                    if not line.startswith(b"data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == b"[DONE]" or not payload:
                        continue
                    try:
                        d = json.loads(payload)
                    except Exception:
                        continue
                    if d.get("usage"):
                        usage = d["usage"]
                    for ch in (d.get("choices") or []):
                        if ch.get("finish_reason"):
                            finish = ch["finish_reason"]
                        delta = ch.get("delta") or {}
                        c = delta.get("content") or delta.get("reasoning_content")
                        if c:
                            parts.append(c)
                            n_delta += 1
                            n_chars += len(c)
                            # TTFT 只认第一个**有内容**的块：ninfer 会先发一个
                            # delta={"content":"","role":"assistant"} 的空帧，
                            # 若在它上面记时，TTFT 会谎报成 0.004s。
                            if t_first is None:
                                t_first = time.time()
                    now = time.time()
                    if now - last_emit > 0.5:
                        last_emit = now
                        q.put({"kind": "progress", "i": i,
                               "chars": n_chars,
                               "est_tokens": int(n_chars / 3.0),
                               "elapsed": round(now - t0, 2)})
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, str(e)[:180])

    wall = time.time() - t0
    text = "".join(parts)
    gen = (usage or {}).get("completion_tokens") or n_delta
    ttft_val = round(t_first - t0, 3) if t_first else None
    # 纯解码速率：剔除等首 token 的时间（排队 + prefill），只算真正吐字的阶段。
    # tok_s 含等待，是用户体感；decode_s 才是引擎吐字能力。两者必须分开看。
    decode_win = wall - (ttft_val or 0)
    decode_s = round(gen / decode_win, 1) if decode_win > 0.05 else 0
    q.put({
        "kind": "done", "i": i, "mode": mode, "theme": theme,
        "tokens": gen, "wall": round(wall, 2),
        "ttft": ttft_val,
        "tok_s": round(gen / wall, 1) if wall > 0 else 0,
        "decode_s": decode_s,
        "finish": finish, "error": err,
        "text": text if mode == "game" else None,
        "html_bytes": len(text) if mode == "game" else 0,
    })


def bench_run(handler, qs):
    """SSE：起 N 个线程并发跑，边跑边推。"""
    def arg(k, d):
        v = qs.get(k)
        return v[0] if v else d

    try:
        n = max(1, min(32, int(arg("n", "4"))))
        out = max(16, min(16384, int(arg("out", "512"))))
        ctx_raw = arg("ctx", "mid")
        ctx = CTX_PRESETS.get(ctx_raw)
        if ctx is None:
            ctx = max(100, min(120000, int(ctx_raw)))
        mode = arg("mode", "count")
        if mode not in TASK_PROMPTS:
            mode = "count"
    except Exception as e:
        handler._send(400, json.dumps({"kind": "error", "msg": "参数错误: %r" % (e,)},
                                      ensure_ascii=False),
                      "application/json; charset=utf-8")
        return

    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache, no-transform")
    handler.send_header("Connection", "keep-alive")
    handler.send_header("X-Accel-Buffering", "no")
    handler.end_headers()

    def emit(obj):
        handler.wfile.write(("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8"))
        handler.wfile.flush()

    BENCH_CTX["stop"] = False
    BENCH_CTX["gen"] += 1
    my_gen = BENCH_CTX["gen"]

    filler = _fill_words(ctx)
    base_prompt = TASK_PROMPTS[mode]
    # 每路不同主题（mode=count 时主题无意义，用编号占位保持签名一致）
    jobs = []
    for i in range(n):
        theme = GAME_THEMES[i % len(GAME_THEMES)] if mode == "game" else None
        task = base_prompt.replace("{theme}", theme) if theme else base_prompt
        jobs.append(((filler + "\n\n" + task) if filler else task, theme))
    base, model, engine_max, is_vllm = pick_engine()
    q = queue.Queue()
    t_start = time.time()
    emit({"kind": "start", "n": n, "ctx": ctx, "out": out, "mode": mode,
          "themes": [t for _, t in jobs],
          "engine_max": engine_max,
          "engine": "vllm" if is_vllm else "upstream",
          "engine_base": base,
          "engine_model": model})

    for i, (p, theme) in enumerate(jobs):
        threading.Thread(target=bench_worker,
                         args=(i, p, out, mode, q, theme, my_gen,
                               base, model, is_vllm), daemon=True).start()

    results = []
    try:
        while len(results) < n:
            try:
                msg = q.get(timeout=10)
            except queue.Empty:
                handler.wfile.write(b": keepalive\n\n")
                handler.wfile.flush()
                continue
            if msg.get("kind") == "done":
                results.append(msg)
            emit(msg)

        wall = time.time() - t_start
        ok = [r for r in results if not r["error"]]
        total = sum(r["tokens"] for r in ok)
        per = [r["tok_s"] for r in ok]
        agg = round(total / wall, 1) if wall > 0 else 0

        # 剔除等待后的真实吞吐 + TTFT 分布：判断"引擎慢"还是"在排队"的唯一依据
        ttfts = sorted(r["ttft"] for r in ok if r.get("ttft"))
        # 解码阶段的墙钟 = 最后一个请求完成 - 最早一次首 token。
        # 各路 wall/ttft 都相对各自 t0，而 t0 几乎同时（同一循环起线程），
        # 所以可直接相减：max(wall) 是最后完成时刻，min(ttft) 是首 token 时刻。
        # 不能用 sum(wall-ttft)：并发时各路时间重叠，相加会把并行能力算成串行。
        if ok:
            dec_span = max(r["wall"] for r in ok) - min(ttfts if ttfts else [0])
        else:
            dec_span = 0
        agg_decode = round(total / dec_span, 1) if dec_span > 0.05 else 0
        ttft_p50 = round(ttfts[len(ttfts) // 2], 2) if ttfts else None
        ttft_max = round(ttfts[-1], 2) if ttfts else None
        # 排队判定：真排队时 TTFT 会跳一个数量级（等前面整轮跑完），
        # 而不是簇内几秒的顺序差。所以门槛取 max(8s, 最短 TTFT 的 3 倍)，
        # 否则并行 prefill 的顺序差（5s vs 8s）会被误报成排队。
        queued = 0
        if ttfts and len(ttfts) > 1:
            gate = max(8.0, ttfts[0] * 3.0)
            queued = sum(1 for t in ttfts if t > gate)

        if n == 1 and agg:
            BENCH_BASELINE["tok_s"] = agg
        base = BENCH_BASELINE.get("tok_s")
        speedup = round(agg / base, 2) if (base and n > 1 and agg) else None

        emit({"kind": "summary", "wall": round(wall, 2),
              "total_tokens": total, "agg_tok_s": agg,
              "agg_decode": agg_decode,
              "ttft_p50": ttft_p50, "ttft_max": ttft_max,
              "queued": queued,
              "per_req_avg": round(sum(per) / len(per), 1) if per else 0,
              "speedup": speedup, "baseline_tok_s": base,
              "ok": len(ok), "n": n})
    except Exception:
        pass
    finally:
        try:
            handler.close_connection = True
        except Exception:
            pass


def main():
    global USAGE_COLLECTOR

    if usage_db is not None:
        try:
            # vLLM may still be loading during boot. Its collector retries until
            # metrics are ready; a transient outage must not select a dead log.
            USAGE_COLLECTOR = usage_db.make_collector(
                USAGE_DB, port=VLLM_PORT, log_path=NINFER_LOG,
                source=USAGE_SOURCE, interval=5.0)
            USAGE_COLLECTOR.tick()
            USAGE_COLLECTOR.start()
        except Exception as e:
            print("  用量账本启动失败: %r" % (e,))

    srv = Server((HOST, PORT), Handler)
    target = collector_local if local_mode else collector_ssh
    threading.Thread(target=target, daemon=True).start()
    print("V100 监控已启动")
    print("  模式   : %s" % ("本机直采" if local_mode else "SSH 采集"))
    print("  监听   : %s:%d" % (HOST, PORT))
    print("  访问   : http://127.0.0.1:%d" % PORT)
    print("  用量   : http://127.0.0.1:%d/usage" % PORT)
    print("  健康   : http://127.0.0.1:%d/api/health" % PORT)
    if USAGE_COLLECTOR is not None:
        st = USAGE_COLLECTOR.stat
        print("  账本   : %s 行=%s 末端=%s 错误=%s"
              % (USAGE_DB, st.get("inserted"), st.get("last_ts"), st.get("err")))
    elif USAGE_ERR:
        print("  账本   : 不可用 (%s)" % USAGE_ERR)
    print("  Ctrl+C 退出")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        srv.shutdown()


if __name__ == "__main__":
    main()
