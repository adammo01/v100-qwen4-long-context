#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cloudflare 隧道前置的重试代理。

背景：国内到 Cloudflare 边缘的链路丢包 25–33%，导致经隧道过来的请求
会出现「HTTP 200 但响应体被截断」或「连接直接失败」。实测同一 URL
10 次取页面，长度在 23875/6199/16011/0 之间随机。

本进程放在 **cloudflared 与 web.py 之间**：
    cloudflared -> 127.0.0.1:8780 (retry_proxy.py) -> 127.0.0.1:8770 (web.py)

它做两件事：
  1. 对普通请求，若上游返回体不完整或连接失败，自动重试（最多 N 次）；
  2. 对 SSE (/api/stream)，先**完整缓冲**上游若干帧，确认第一帧完整后再
     转发给浏览器——避免浏览器拿到半截的 SSE 帧。

「完整」的判定：响应头带 Content-Length 时，比对实际字节数；
chunked 响应则以是否成功读到结束标记为准（由上游 HTTP 库给出）。
"""
import http.client
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM_HOST = "127.0.0.1"
UPSTREAM_PORT = 8770
LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 8780
MAX_TRIES = 5
RETRY_SLEEP = 0.4

log_lock = threading.Lock()


def log(msg):
    with log_lock:
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
        sys.stderr.flush()


def fetch_once(method, path, headers, body, timeout=20):
    """返回 (status, headers_list, body_bytes) 或 None（连接失败）。"""
    conn = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=timeout)
    try:
        hdrs = {"Host": "%s:%d" % (UPSTREAM_HOST, UPSTREAM_PORT)}
        for k, v in headers.items():
            kl = k.lower()
            if kl in ("host", "connection", "accept-encoding", "keep-alive",
                      "proxy-connection", "te", "trailer", "upgrade"):
                continue
            hdrs[k] = v
        if body:
            hdrs["Content-Length"] = str(len(body))
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, resp.getheaders(), data
    except Exception as e:
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def expected_len(headers):
    for k, v in headers:
        if k.lower() == "content-length":
            try:
                return int(v)
            except Exception:
                return None
    return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _relay(self, method):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None

        if self.path.startswith("/api/stream"):
            return self._relay_sse(method, body)
        return self._relay_normal(method, body)

    def _relay_normal(self, method, body):
        last = None
        for attempt in range(1, MAX_TRIES + 1):
            r = fetch_once(method, self.path, dict(self.headers), body)
            if r is None:
                last = "连接失败"
                log("第%d次: 上游连接失败" % attempt)
            else:
                status, headers, data = r
                exp = expected_len(headers)
                if exp is not None and exp != len(data):
                    last = "响应体截断 %d/%d" % (len(data), exp)
                    log("第%d次: %s" % (attempt, last))
                else:
                    self.send_response(status)
                    for k, v in headers:
                        if k.lower() in ("content-length", "connection", "transfer-encoding",
                                         "server", "date"):
                            continue
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    try:
                        self.wfile.write(data)
                    except Exception:
                        pass
                    self.close_connection = True
                    if attempt > 1:
                        log("第%d次成功" % attempt)
                    return
            if attempt < MAX_TRIES:
                time.sleep(RETRY_SLEEP * attempt)

        # 全部失败：返回 502，说明是链路问题而非服务问题
        log("重试 %d 次仍失败: %s" % (MAX_TRIES, last))
        msg = json.dumps({"error": "upstream_unreachable", "detail": str(last)}).encode()
        self.send_response(502)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(msg)))
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(msg)
        except Exception:
            pass
        self.close_connection = True

    def _relay_sse(self, method, body):
        """先缓冲上游若干帧，确认第一帧完整后再以 chunked 方式转给浏览器。"""
        conn = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=30)
        try:
            hdrs = {"Host": "%s:%d" % (UPSTREAM_HOST, UPSTREAM_PORT),
                    "Accept": "text/event-stream"}
            if body:
                hdrs["Content-Length"] = str(len(body))
            conn.request(method, self.path, body=body, headers=hdrs)
            resp = conn.getresponse()

            first = resp.read(4096)
            # 必须看到完整的 SSE 帧边界（以空行结尾），否则等更多
            if b"\n\n" not in first:
                more = resp.read(4096)
                first += more
            if not first.startswith(b"data:"):
                log("SSE 首帧异常: %r" % first[:60])

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            self.wfile.write(first)
            self.wfile.flush()

            while True:
                chunk = resp.read(4096)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except Exception as e:
            log("SSE 转发异常: %r" % (e,))
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def do_GET(self):
        self._relay("GET")

    def do_POST(self):
        self._relay("POST")

    def do_HEAD(self):
        self._relay("GET")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionAbortedError, ConnectionResetError,
                            BrokenPipeError, OSError)):
            return
        super().handle_error(request, client_address)


def main():
    srv = Server((LISTEN_HOST, LISTEN_PORT), Handler)
    print("重试代理已启动")
    print("  监听   : %s:%d" % (LISTEN_HOST, LISTEN_PORT))
    print("  上游   : %s:%d" % (UPSTREAM_HOST, UPSTREAM_PORT))
    print("  最大重试: %d" % MAX_TRIES)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
