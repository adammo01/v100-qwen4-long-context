#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V100-S23 实时监控 —— 本地后端。

架构：
    浏览器 <--SSE--> 本进程 <--SSH(单条长连接)--> v100-s23 上的 remote_agent.py

远端不落任何文件：remote_agent.py 的正文通过 `ssh ... python3 -` 的 stdin 送入执行。
只读采集，不改远端配置、不动服务。

启动：
    python server.py
    然后浏览器打开 http://127.0.0.1:8770

可用环境变量覆盖：
    V100_HOST       默认 192.168.1.53
    V100_USER       默认 ubuntu
    V100_KEY        默认 ~/.ssh/id_ed25519
    V100_HTTP_PORT  默认 8770
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
AGENT_PATH = os.path.join(BASE, "remote_agent.py")
INDEX_PATH = os.path.join(BASE, "index.html")

HOST = os.environ.get("V100_HOST", "192.168.1.53")
USER = os.environ.get("V100_USER", "ubuntu")
KEY = os.path.expanduser(os.environ.get("V100_KEY", "~/.ssh/id_ed25519"))
PORT = int(os.environ.get("V100_HTTP_PORT", "8770"))
SSH = shutil.which("ssh") or r"C:\Windows\System32\OpenSSH\ssh.exe"

with open(AGENT_PATH, "r", encoding="utf-8") as f:
    REMOTE_SRC = f.read()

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


def collector():
    """维持一条到远端的 SSH 长连接，逐行读取 JSON 帧。"""
    global latest
    ssh_args = [
        SSH,
        "-i", KEY,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=3",
        "-o", "ConnectTimeout=8",
        "-o", "LogLevel=ERROR",
        "%s@%s" % (USER, HOST),
        "python3", "-",
    ]
    while True:
        set_conn(False, "SSH 连接中…")
        proc = None
        # 每次重连都重读探针源码：改 remote_agent.py 后不必重启本进程，
        # 只要让 SSH 断一次（或重启 server.py）即可生效。
        try:
            with open(AGENT_PATH, "r", encoding="utf-8") as f:
                src = f.read()
        except Exception:
            src = REMOTE_SRC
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
                proc.stdin.write(src)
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
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_GET(self):
        path = self.path.split("?")[0]

        if path in ("/", "/index.html"):
            try:
                with open(INDEX_PATH, "rb") as f:
                    body = f.read()
            except Exception as e:
                self._send(500, "index.html 读取失败: %r" % (e,), "text/plain; charset=utf-8")
                return
            self._send(200, body, "text/html; charset=utf-8")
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

        if path == "/api/snapshot":
            self._send(200, json.dumps(latest, ensure_ascii=False), "application/json; charset=utf-8")
            return

        if path == "/api/health":
            self._send(
                200,
                json.dumps(
                    {
                        "target": "%s@%s" % (USER, HOST),
                        "connected": conn["ok"],
                        "msg": conn["msg"],
                        "subscribers": len(subs),
                        "last_frame_ts": latest.get("ts"),
                        "age_s": round(time.time() - latest["_recv"], 1) if latest.get("_recv") else None,
                        "clock_offset_s": round(latest["_recv"] - latest["ts"], 1) if latest.get("_recv") else None,
                    },
                    ensure_ascii=False,
                ),
                "application/json; charset=utf-8",
            )
            return

        self._send(404, "not found", "text/plain; charset=utf-8")


def main():
    srv = Server(("127.0.0.1", PORT), Handler)
    threading.Thread(target=collector, daemon=True).start()
    print("V100 监控已启动")
    print("  目标   : %s@%s" % (USER, HOST))
    print("  探针   : %s" % AGENT_PATH)
    print("  地址   : http://127.0.0.1:%d" % PORT)
    print("  健康   : http://127.0.0.1:%d/api/health" % PORT)
    print("  Ctrl+C 退出")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        srv.shutdown()


if __name__ == "__main__":
    main()
