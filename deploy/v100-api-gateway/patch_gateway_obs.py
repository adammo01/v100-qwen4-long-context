# -*- coding: utf-8 -*-
"""网关补充：key 5s 缓存、来源 IP 记录（只改可观测性，不改转发逻辑）。"""
import io
import sys

P = "D:/28_DeepSeek_Harness/v100主机项目文件/deploy/v100-api-gateway/gateway.py"

OLD_KEYS = '''def load_keys() -> set[str]:
    try:
        raw = KEY_FILE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set()
    return {ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.startswith("#")}'''

NEW_KEYS = '''_keys_cache = {"at": 0.0, "val": set()}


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
    return val'''

OLD_LOG = '''def log_line(text: str) -> None:'''

NEW_LOG = '''def client_ip(req: web.Request) -> str:
    """经 CF 隧道时对端恒为 127.0.0.1，真实来源在 CF-Connecting-IP。"""
    return (
        req.headers.get("CF-Connecting-IP")
        or req.headers.get("X-Forwarded-For")
        or req.remote
        or "-"
    )


def log_line(text: str) -> None:'''

OLD_ENTER = '''    log_line("%s %s ENTER len=%d" % (req.method, path, len(body)))'''
NEW_ENTER = '''    log_line("%s %s ENTER len=%d ip=%s" % (req.method, path, len(body), client_ip(req)))'''

OLD_END = '''            log_line("%s %s %d %.2fs" % (req.method, path, up.status, time.time() - started))'''
NEW_END = '''            log_line("%s %s %d %.2fs ip=%s"
                     % (req.method, path, up.status, time.time() - started, client_ip(req)))'''


def main():
    src = io.open(P, encoding="utf-8").read()
    pairs = [(OLD_KEYS, NEW_KEYS), (OLD_LOG, NEW_LOG), (OLD_ENTER, NEW_ENTER), (OLD_END, NEW_END)]
    miss = []
    for old, new in pairs:
        if old not in src:
            miss.append(old.strip().splitlines()[0][:60])
            continue
        src = src.replace(old, new, 1)
    if miss:
        print("MISS:", miss)
        return 2
    io.open(P, "w", encoding="utf-8", newline="").write(src)
    print("patched gateway.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
