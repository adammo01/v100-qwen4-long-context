#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V100-S23 采集探针（只读）。

两种用法：
  1) 被 server.py import，同机直接采集（部署在 V100 上时的常态）
  2) 独立运行：python3 agent.py  → 每秒向 stdout 输出一行 JSON
     （用于 SSH 模式：ssh host python3 - < agent.py）

不写任何文件、不改任何配置、不重启任何服务。
"""
import glob
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request

LOG = "/home/ubuntu/ninfer/logs/systemd-ninfer.log"

# llama-server 默认 8090；允许用 V100_LLAMA_PORTS="8090,8080" 覆盖
LLAMA_PORTS = [
    int(x) for x in os.environ.get("V100_LLAMA_PORTS", "8090,8081,8082").split(",") if x.strip()
]
NINFER_PORT = int(os.environ.get("V100_NINFER_PORT", "8080"))
# vLLM（OpenAI 兼容 + Prometheus /metrics）；默认 8084
VLLM_PORT = int(os.environ.get("V100_VLLM_PORT", "8084"))

RE_THR = re.compile(
    r"throughput interval=([\d.]+)s prefill=([\d.]+)tok/s decode=([\d.]+)tok/s "
    r"running=(\d+) prefilling=(\d+) decode_ready=(\d+) waiting=(\d+) "
    r"avg_decode_batch=([\d.]+|n/a)"
)
RE_DONE = re.compile(
    r"\[req (\d+)\] done finish=(\S+) prompt=(\d+) gen=(\d+) cache=(\d+) "
    r"reuse=(\S+) ttft=(\d+)ms prefill=(\S+) decode=([\d.]+)tok/s "
    r"wall=([\d.]+)s speculative=mtp ([\d.]+)tok/round \(([\d.]+)%\)"
)


def rd(path, default=None):
    try:
        with open(path, "r") as f:
            return f.read().strip()
    except Exception:
        return default


def run(cmd, timeout=4):
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout
        ).stdout
    except Exception:
        return ""


def read_gpus():
    out = run(
        [
            "nvidia-smi",
            "--query-gpu=index,power.draw,power.limit,temperature.gpu,"
            "utilization.gpu,memory.used,memory.total,clocks.sm,clocks.max.sm,"
            "utilization.memory",
            "--format=csv,noheader,nounits",
        ]
    )
    gpus = []
    for line in out.strip().split("\n"):
        p = [x.strip() for x in line.split(",")]
        if len(p) < 10:
            continue
        try:
            gpus.append(
                {
                    "i": int(p[0]),
                    "pw": float(p[1]),
                    "pl": float(p[2]),
                    "t": int(p[3]),
                    "u": int(p[4]),
                    "mu": int(p[5]),
                    "mt": int(p[6]),
                    "c": int(p[7]),
                    "cm": int(p[8]),
                    "mutil": int(p[9]),
                }
            )
        except Exception:
            continue
    return gpus


def cpu_snapshot():
    """返回 {总时间片, 每核时间片} 或 None。"""
    txt = rd("/proc/stat")
    if not txt:
        return None
    total = None
    cores = {}
    for line in txt.split("\n"):
        if not line.startswith("cpu"):
            continue
        parts = line.split()
        try:
            vals = [int(x) for x in parts[1:]]
        except Exception:
            continue
        if parts[0] == "cpu":
            total = vals
        else:
            cores[parts[0]] = vals
    if total is None:
        return None
    return {"total": total, "cores": cores}


def pct_of(prev, cur):
    if not prev or not cur:
        return None
    n = min(len(prev), len(cur))
    d = [max(0, cur[i] - prev[i]) for i in range(n)]
    tot = sum(d)
    if tot <= 0:
        return 0.0
    idle = d[3] + (d[4] if n > 4 else 0)
    return round((tot - idle) / tot * 100.0, 1)


def core_temps():
    """返回 (封装温度, 各通道温度按通道号保序)。

    coretemp 的 temp1_input 通常是 package id 0，不能排序后取第一个，
    否则「封装温度」会变成某个核的温度。
    """
    temps = []
    for h in glob.glob("/sys/class/hwmon/hwmon*"):
        if rd(h + "/name") != "coretemp":
            continue
        files = glob.glob(h + "/temp*_input")

        def ch(p):
            m = re.search(r"temp(\d+)_input", p)
            return int(m.group(1)) if m else 999

        for f in sorted(files, key=ch):
            v = rd(f)
            if not v:
                continue
            try:
                temps.append(round(int(v) / 1000.0, 1))
            except Exception:
                pass
        break
    return (temps[0] if temps else None), temps


def cpu_mhz():
    vals = []
    for line in (rd("/proc/cpuinfo") or "").split("\n"):
        if line.startswith("cpu MHz"):
            try:
                vals.append(float(line.split(":", 1)[1]))
            except Exception:
                pass
    return round(sum(vals) / len(vals)) if vals else None


def meminfo():
    d = {}
    for line in (rd("/proc/meminfo") or "").split("\n"):
        p = line.split(":", 1)
        if len(p) != 2:
            continue
        v = p[1].strip().split()
        if v:
            try:
                d[p[0]] = int(v[0])
            except Exception:
                pass
    tot = d.get("MemTotal", 0)
    avail = d.get("MemAvailable", 0)
    if not tot:
        return {}
    return {
        "tot": round(tot / 1048576.0, 1),
        "avail": round(avail / 1048576.0, 1),
        "pct": round((tot - avail) / tot * 100.0, 1),
    }


def disk_root():
    try:
        s = os.statvfs("/")
        tot = s.f_blocks * s.f_frsize
        free = s.f_bavail * s.f_frsize
        return {
            "tot": round(tot / float(2 ** 30), 1),
            "free": round(free / float(2 ** 30), 1),
            "pct": round((tot - free) / float(tot) * 100.0, 1) if tot else 0,
        }
    except Exception:
        return {}


def svc_state():
    return run(["systemctl", "is-active", "ninfer-serve.service"], timeout=3).strip()


def svc_pids():
    out = run(["pgrep", "-f", "libexec/ninfer-serve"], timeout=3)
    pids = []
    for x in out.split("\n"):
        x = x.strip()
        if x.isdigit():
            pids.append(int(x))
    return pids


def log_stats():
    """从日志尾部取最近一条 throughput 与最近一条 done，并给出距今秒数。"""
    txt = ""
    try:
        txt = subprocess.run(
            ["tail", "-c", "30000", LOG],
            capture_output=True,
            text=True,
            timeout=3,
        ).stdout
    except Exception:
        return {}

    def line_age(line, now):
        m = re.match(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\]", line)
        if not m:
            return None
        try:
            ts = m.group(1)
            base = time.mktime(time.strptime(ts[:19], "%Y-%m-%d %H:%M:%S"))
            frac = float(ts[19:]) if len(ts) > 19 else 0.0
            return round(now - base - frac, 1)
        except Exception:
            return None

    now = time.time()
    thr = None
    done = None
    for line in reversed(txt.split("\n")):
        if thr is None:
            m = RE_THR.search(line)
            if m:
                thr = {
                    "at": line[1:24] if line.startswith("[") else None,
                    "age": line_age(line, now),
                    "interval": float(m.group(1)),
                    "prefill": float(m.group(2)),
                    "decode": float(m.group(3)),
                    "run": int(m.group(4)),
                    "pf": int(m.group(5)),
                    "rdy": int(m.group(6)),
                    "wait": int(m.group(7)),
                    "batch": m.group(8),
                }
        if done is None:
            m = RE_DONE.search(line)
            if m:
                done = {
                    "at": line[1:24] if line.startswith("[") else None,
                    "age": line_age(line, now),
                    "req": int(m.group(1)),
                    "finish": m.group(2),
                    "prompt": int(m.group(3)),
                    "gen": int(m.group(4)),
                    "ttft": int(m.group(7)),
                    "prefill": m.group(8),
                    "decode": float(m.group(9)),
                    "wall": float(m.group(10)),
                    "spec": float(m.group(11)),
                    "spec_pct": float(m.group(12)),
                }
        if thr is not None and done is not None:
            break
    return {"thr": thr, "done": done}


def building():
    out = run(["pgrep", "-f", "ninja|cmake --build|nvcc"], timeout=2)
    return bool(out.strip())


# ---------------------------------------------------------------- 引擎实时速度
def http_json(port, path, timeout=1.2, key=None):
    """本机回环取 JSON；失败返回 None（不抛、不落文件）。"""
    try:
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path))
        if key:
            req.add_header("Authorization", "Bearer " + key)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


_model_cache = {}
_key_cache = {}
_slot_prev = {}      # slot_id -> (id_task, generated, prompt_processed)
_llama_t = [None]    # 上一帧时间，用于算真实间隔


def llama_key(port, refresh=False):
    """取 llama-server 的 --api-key 只用于本地请求头。

    只读 /proc/<pid>/cmdline，仅存在内存；不写日志、不进上报帧。
    """
    if refresh:
        _key_cache.pop(port, None)
    if port in _key_cache:
        return _key_cache[port]
    key = None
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
            if not args or "llama-server" not in args[0]:
                continue
            try:
                pi = args.index("--port")
                if pi + 1 < len(args) and args[pi + 1] != str(port):
                    continue
            except ValueError:
                pass
            try:
                ki = args.index("--api-key")
            except ValueError:
                continue
            if ki + 1 < len(args):
                key = args[ki + 1]
                break
    except Exception:
        key = None
    _key_cache[port] = key
    return key


def slots_json(port):
    """取 /slots；免鉴权失败时用进程里的 key 重试（含换 key 的刷新）。"""
    s = http_json(port, "/slots", 0.9)
    if isinstance(s, list):
        return s
    for refresh in (False, True):
        k = llama_key(port, refresh)
        if not k:
            break
        s = http_json(port, "/slots", 0.9, k)
        if isinstance(s, list):
            return s
    return None


def llama_model(port):
    v = _model_cache.get(port)
    if v and time.time() - v[1] < 60:
        return v[0]
    d = http_json(port, "/props", 1.0)
    if not isinstance(d, dict):
        k = llama_key(port)
        if k:
            d = http_json(port, "/props", 1.0, k)
    name = None
    if isinstance(d, dict):
        name = d.get("model_alias") or d.get("model_path") or d.get("model")
    _model_cache[port] = (name, time.time())
    return name


# ---------------------------------------------------------------- vLLM 实时速度
_vllm_prev = {}   # port -> (ts, {metric: value})，跨帧差分用
_vllm_meta = {}   # port -> (ts, model, ctx)，模型名 60s 缓存

VLLM_KEYS = (
    "vllm:prompt_tokens_total",
    "vllm:generation_tokens_total",
    "vllm:num_requests_running",
    "vllm:num_requests_waiting",
    "vllm:kv_cache_usage_perc",
    "vllm:spec_decode_num_drafts_total",
    "vllm:spec_decode_num_draft_tokens_total",
    "vllm:spec_decode_num_accepted_tokens_total",
    "vllm:request_success_total",
)


def vllm_scrape(port, timeout=1.5):
    """抓 vLLM /metrics，返回所需累计值；失败返回 None（不抛、不落文件）。

    Prometheus 文本形如：
      vllm:prompt_tokens_total{engine="0",model_name="X"} 307910.0
    多个 engine/model 标签按同名求和（TP 单进程通常只有 1 个）。
    """
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/metrics" % port)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode("utf-8", "replace")
    except Exception:
        return None
    out = {}
    for line in text.splitlines():
        if not line or line[0] == "#":
            continue
        try:
            name, rest = line.split("{", 1)
            val = float(rest.rsplit("}", 1)[1].strip())
        except Exception:
            continue
        n = name.strip()
        if n in VLLM_KEYS:
            out[n] = out.get(n, 0.0) + val
    if "vllm:generation_tokens_total" not in out:
        return None
    return out


def vllm_meta(port):
    """模型 id 与 max_model_len，60s 缓存（/v1/models 响应很小但不必每帧取）。"""
    now = time.time()
    hit = _vllm_meta.get(port)
    if hit and now - hit[0] < 60:
        return hit[1], hit[2]
    model = ctx = None
    d = http_json(port, "/v1/models", 1.0)
    if isinstance(d, dict):
        items = d.get("data") or []
        if items and isinstance(items[0], dict):
            model = items[0].get("id")
            ctx = items[0].get("max_model_len")
    _vllm_meta[port] = (now, model, ctx)
    return model, ctx


def vllm_meter(port, now):
    """差分算 vLLM 实时速度。

    vLLM 不写逐请求日志，只在 /metrics 暴露累计计数器：
      prompt_tokens_total      累计 prefill token
      generation_tokens_total  累计生成 token
    ⇒ 帧间差值 ÷ 实际帧间隔 = 本帧平均吞吐；无请求时差值为 0，自动归零。
    prefill 的累计值在请求完成 prefill 时一次性加上，所以读数是「本帧完成的
    prefill 吞吐」，短请求下呈尖峰——语义与持续速度不同，页面已标注口径。
    """
    m = vllm_scrape(port)
    if m is None:
        _vllm_prev.pop(port, None)
        return None

    prev = _vllm_prev.get(port)
    _vllm_prev[port] = (now, m)

    dec = pre = 0.0
    if prev is not None:
        t_prev, m_prev = prev
        dt = now - t_prev
        if dt < 0.05:
            dt = 1.0
        d_prompt = m.get("vllm:prompt_tokens_total", 0.0) - m_prev.get("vllm:prompt_tokens_total", 0.0)
        d_gen = m.get("vllm:generation_tokens_total", 0.0) - m_prev.get("vllm:generation_tokens_total", 0.0)
        if d_prompt > 0:
            pre = d_prompt / dt
        if d_gen > 0:
            dec = d_gen / dt

    drafts = m.get("vllm:spec_decode_num_drafts_total", 0.0)
    draft_tokens = m.get("vllm:spec_decode_num_draft_tokens_total", 0.0)
    accepted = m.get("vllm:spec_decode_num_accepted_tokens_total", 0.0)
    spec_pct = round(accepted / draft_tokens * 100.0, 1) if draft_tokens > 0 else None
    spec_tok = round(accepted / drafts, 2) if drafts > 0 else None

    model, ctx = vllm_meta(port)
    return {
        "kind": "vllm",
        "port": port,
        "model": model,
        "decode": round(dec, 1),
        "prefill": round(pre, 1),
        "active": int(m.get("vllm:num_requests_running", 0.0)),
        "waiting": int(m.get("vllm:num_requests_waiting", 0.0)),
        "kv": round(m.get("vllm:kv_cache_usage_perc", 0.0) * 100.0, 1),
        "spec_pct": spec_pct,
        "spec_tok": spec_tok,
        "ctx": ctx,
        "slots": None,
    }


def detect_engine():
    """返回 (kind, port, slots_json)。llama 优先，ninfer 兜底。"""
    for p in LLAMA_PORTS:
        s = slots_json(p)
        if isinstance(s, list) and s and isinstance(s[0], dict) and "is_processing" in s[0]:
            return "llama", p, s
    h = http_json(NINFER_PORT, "/health", 0.8)
    if isinstance(h, dict):
        return "ninfer", NINFER_PORT, None
    return None, None, None


def llama_meter(slots, port, now):
    """按 slot 差分算实时速度。

    llama.cpp 的 /slots 没有现成 tok/s：
      n_prompt_tokens            本次任务上下文总 token（prompt + 已生成）
      n_prompt_tokens_processed  已处理的 prompt token（prefill 进度）
    ⇒ 已生成 = n_prompt_tokens - n_prompt_tokens_processed
    只在同一 id_task 内做差分；槽位释放或换任务就丢弃基准。
    """
    dec = 0
    pre = 0
    active = 0
    for s in slots:
        sid = s.get("id")
        if not s.get("is_processing"):
            _slot_prev.pop(sid, None)
            continue
        active += 1
        task = s.get("id_task")
        try:
            npt = int(s.get("n_prompt_tokens") or 0)
            npp = int(s.get("n_prompt_tokens_processed") or 0)
        except Exception:
            continue
        gen = max(0, npt - npp)
        prev = _slot_prev.get(sid)
        if prev is not None and prev[0] == task:
            dg = gen - prev[1]
            dp = npp - prev[2]
            if dp > 0:
                # prefill 阶段：npt 含尚未处理的 prompt，dg 不能算 decode
                pre += dp
            elif dg > 0:
                dec += dg
        _slot_prev[sid] = (task, gen, npp)

    t0 = _llama_t[0]
    _llama_t[0] = now
    dt = (now - t0) if t0 else 1.0
    if dt < 0.05:
        dt = 1.0
    return {
        "kind": "llama",
        "port": port,
        "model": llama_model(port),
        "decode": round(dec / dt, 1),
        "prefill": round(pre / dt, 1),
        "active": active,
        "slots": len(slots),
        "ctx": slots[0].get("n_ctx") if slots else None,
    }


def ninfer_model(port):
    """从 /v1/models 取模型 id；失败返回 None。"""
    d = http_json(port, "/v1/models", 1.0)
    if isinstance(d, dict):
        items = d.get("data") or []
        if items and isinstance(items[0], dict):
            return items[0].get("id")
    return None


def engine_frame(now):
    # vLLM 优先：它暴露 /metrics 累计计数器，不吃 ninfer 的日志正则。
    # 同时只跑一种推理引擎（都占双卡），所以先探 vLLM 不会遮蔽其它引擎。
    v = vllm_meter(VLLM_PORT, now)
    if v is not None:
        return v
    try:
        kind, port, slots = detect_engine()
    except Exception:
        return None
    if kind == "llama":
        return llama_meter(slots, port, now)
    if kind == "ninfer":
        return {"kind": "ninfer", "port": port, "model": ninfer_model(port)}
    _slot_prev.clear()
    _llama_t[0] = None
    return None


def uptime():
    v = rd("/proc/uptime")
    try:
        return round(float(v.split()[0]), 1)
    except Exception:
        return None


def local_ip():
    """取默认路由上的本机 IPv4。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.4)
        s.connect(("192.168.1.1", 9))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


class Collector:
    """保持跨帧状态（CPU 时间片差分需要上一帧）。"""

    def __init__(self):
        self.prev = cpu_snapshot()

    def once(self):
        t0 = time.time()
        frame = {"ts": round(time.time(), 3)}

        frame["gpus"] = read_gpus()

        cur = cpu_snapshot()
        if cur is not None and self.prev is not None:
            frame["cpu"] = pct_of(self.prev["total"], cur["total"])
            pcs = []
            for i in range(len(cur["cores"])):
                name = "cpu%d" % i
                pcs.append(pct_of(self.prev["cores"].get(name), cur["cores"].get(name)))
            frame["cores_pct"] = pcs
        else:
            frame["cpu"] = None
            frame["cores_pct"] = []
        self.prev = cur

        loads = (rd("/proc/loadavg", "0 0 0") or "0 0 0").split()
        frame["load"] = [
            float(x) for x in loads[:3] if re.match(r"^[\d.]+$", x)
        ]
        pkg_temp, core_ch = core_temps()
        frame["pkg_temp"] = pkg_temp
        frame["cores_temp"] = core_ch
        frame["mhz"] = cpu_mhz()
        frame["mem"] = meminfo()
        frame["disk"] = disk_root()
        frame["svc"] = svc_state()
        frame["pids"] = svc_pids()
        frame["up"] = uptime()
        frame["building"] = building()
        frame["engine"] = engine_frame(time.time())
        frame["host"] = socket.gethostname()
        frame["ip"] = local_ip()
        frame.update(log_stats())

        frame["_cost_ms"] = int((time.time() - t0) * 1000)
        return frame


def main():
    c = Collector()
    while True:
        frame = c.once()
        sys.stdout.write(json.dumps(frame, ensure_ascii=False) + "\n")
        sys.stdout.flush()
        time.sleep(1.0)


if __name__ == "__main__":
    try:
        main()
    except (BrokenPipeError, KeyboardInterrupt):
        pass
