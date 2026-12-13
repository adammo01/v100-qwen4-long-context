#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V100 API 网关：给 vLLM(:8084) 加 Bearer 鉴权，并原样透传流式响应。

为什么需要它：vLLM 本身没开 --api-key，直接经 Cloudflare 隧道暴露 = 任何人不带
凭据就能调用，等于把两张 V100 的算力白送。这里不改引擎（不重启、不打断在跑的
请求），只在前面加一层薄网关。

约束与取舍：
  - 只监听 127.0.0.1，公网只从隧道进来（不额外开公网监听面）。
  - 只放行 /v1/* 与 /health；/metrics、/docs 等一律 404，避免泄漏内部指标。
  - 流式（SSE）逐块转发，不缓冲整体 —— 客户端拿到的第一个 token 时间不受影响。
  - 长 prefill（1M 上下文可到 5 分钟以上）不能被读超时掐断，故 sock_read=3600。
  - 访问日志只记 method/path/status/耗时，不记任何 header，凭据不进日志。
  - 多 key：~/.vllm-api-key 一行一个，便于轮换与按客户分发。
"""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, TCPConnector, web

UPSTREAM = "http://127.0.0.1:8084"
LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = int(os.environ.get("GATEWAY_PORT", "8085"))
KEY_FILE = Path(os.environ.get("GATEWAY_KEY_FILE", str(Path.home() / ".vllm-api-key")))
LOG_FILE = Path(__file__).resolve().parent / "access.log"

ALLOW_PREFIX = ("/v1/",)
ALLOW_EXACT = ("/health",)
HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length",
}


_keys_cache = {"at": 0.0, "val": set()}


def load_keys() -> set[str]:
    """5s 缓存：key 文件改动后最多 5 秒生效，免去每请求一次 IO。"""
    if time.time() - _keys_cache["at"] < 5.0:
        return _keys_cache["val"]
    try:
        raw = KEY_FILE.read_text(encoding="utf-8")
        val = {ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.startswith("#")}
    except FileNotFoundError:
        val = set()
    _keys_cache.update(at=time.time(), val=val)
    return val


def allowed_path(p: str) -> bool:
    return p in ALLOW_EXACT or any(p.startswith(x) for x in ALLOW_PREFIX)


def present_key(req: web.Request) -> str | None:
    auth = req.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return req.headers.get("x-api-key") or req.headers.get("api-key")


def json_error(status: int, message: str, code: str = "invalid_api_key") -> web.Response:
    return web.json_response(
        {"error": {"message": message, "type": "invalid_request_error", "code": code}},
        status=status,
    )


def client_ip(req: web.Request) -> str:
    """经 CF 隧道时对端恒为 127.0.0.1，真实来源在 CF-Connecting-IP。"""
    return (
        req.headers.get("CF-Connecting-IP")
        or req.headers.get("X-Forwarded-For")
        or req.remote
        or "-"
    )


def log_line(text: str) -> None:
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except Exception:
        pass


async def handle(req: web.Request) -> web.StreamResponse:
    started = time.time()
    path = req.path

    if not allowed_path(path):
        log_line("%s %s 404" % (req.method, path))
        return json_error(404, "not found", "not_found")

    keys = load_keys()
    if not keys:
        log_line("%s %s 503 no-key-configured" % (req.method, path))
        return json_error(503, "gateway has no key configured", "gateway_misconfigured")
    got = present_key(req)
    if not got or got not in keys:
        log_line("%s %s 401" % (req.method, path))
        return json_error(401, "invalid api key")

    body = await req.read()
    log_line("%s %s ENTER len=%d ip=%s" % (req.method, path, len(body), client_ip(req)))
    headers = {k: v for k, v in req.headers.items() if k.lower() not in HOP}

    session: ClientSession = req.app["session"]
    url = UPSTREAM + path
    if req.query_string:
        url += "?" + req.query_string

    try:
        async with session.request(req.method, url, headers=headers, data=body or None) as up:
            out_headers = {k: v for k, v in up.headers.items() if k.lower() not in HOP}
            resp = web.StreamResponse(status=up.status, headers=out_headers)
            if req.method != "HEAD":
                await resp.prepare(req)
                async for chunk in up.content.iter_any():
                    await resp.write(chunk)
                await resp.write_eof()
            else:
                await resp.prepare(req)
                await resp.write_eof()
            log_line("%s %s %d %.2fs ip=%s"
                     % (req.method, path, up.status, time.time() - started, client_ip(req)))
            return resp
    except asyncio.CancelledError:
        log_line("%s %s cancelled %.2fs" % (req.method, path, time.time() - started))
        raise
    except Exception as exc:
        log_line("%s %s 502 %r" % (req.method, path, exc))
        return json_error(502, "upstream error: %s" % exc.__class__.__name__, "upstream_error")


async def on_prepare(app: web.Application):
    timeout = ClientTimeout(total=None, sock_connect=10, sock_read=3600)
    app["session"] = ClientSession(connector=TCPConnector(limit=64), timeout=timeout)


async def on_cleanup(app: web.Application):
    await app["session"].close()


def main() -> None:
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.on_startup.append(on_prepare)
    app.on_cleanup.append(on_cleanup)
    app.router.add_route("GET", "/health", handle)
    app.router.add_route("POST", "/v1/{tail:.*}", handle)
    app.router.add_route("GET", "/v1/{tail:.*}", handle)
    app.router.add_route("DELETE", "/v1/{tail:.*}", handle)
    app.router.add_route("HEAD", "/v1/{tail:.*}", handle)

    log_line("gateway start upstream=%s listen=%s:%d keys=%d"
             % (UPSTREAM, LISTEN_HOST, LISTEN_PORT, len(load_keys())))
    web.run_app(app, host=LISTEN_HOST, port=LISTEN_PORT, access_log=None, print=None)


if __name__ == "__main__":
    main()
