import io

p = "/home/ubuntu/v100-monitor/agent.py"
s = io.open(p, encoding="utf-8", newline="").read()

old = '''def svc_state():
    return run(["systemctl", "is-active", "ninfer-serve.service"], timeout=3).strip()


def svc_pids():
    out = run(["pgrep", "-f", "libexec/ninfer-serve"], timeout=3)
    pids = []
    for x in out.split("\\n"):
        x = x.strip()
        if x.isdigit():
            pids.append(int(x))
    return pids'''

new = '''def svc_state():
    """引擎存活状态。vLLM(:8084) 优先，llama 次之；ninfer-serve 已于 2026-12-05 下线，仅兜底。"""
    if http_json(VLLM_PORT, "/v1/models", 0.6):
        return "active"
    for p in LLAMA_PORTS:
        if http_json(p, "/health", 0.6):
            return "active"
    return run(["systemctl", "is-active", "ninfer-serve.service"], timeout=3).strip()


def svc_pids():
    """引擎进程 PID。vLLM 主进程优先，ninfer 已下线仅兜底。"""
    for pat in ("vllm-venv/bin/vllm serve", "libexec/ninfer-serve"):
        out = run(["pgrep", "-f", pat], timeout=3)
        pids = [int(x) for x in out.split() if x.strip().isdigit()]
        if pids:
            return pids
    return []'''

if old not in s:
    raise SystemExit("pattern not found; head=%r" % s[s.find("def svc_state"):s.find("def svc_state")+120])

io.open(p, "w", encoding="utf-8", newline="").write(s.replace(old, new, 1))
print("patched ok")
