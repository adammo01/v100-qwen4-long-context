#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V100-S23 采集探针（只读）。

两种用法：
  1) 被 server.py import，同机直接采集（部署在 V100 上时的常态）
  2) 独立运行：python3 agent.py  → 每秒向 stdout 输出一行 JSON
     （用于 SSH 模式：ssh host python3 - < agent.py）

不写任何文件、不改任何配置、不重启任何服务。
"""
import collections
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


def vllm_health():
    # /health returns an empty HTTP 200 body; it must not use the JSON reader.
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:%d/health" % VLLM_PORT, timeout=1.5
        ) as response:
            return response.status == 200
    except Exception:
        return False


def svc_state(pids=None):
    """Separate API health from process existence; never consult retired ninfer."""
    if vllm_health():
        return "active"
    return "degraded" if pids else "unavailable"


def svc_pids(proc_root="/proc"):
    """Find the API process independently of its virtualenv version."""
    pids = []
    try:
        for pid in os.listdir(proc_root):
            if not pid.isdigit():
                continue
            try:
                with open(os.path.join(proc_root, pid, "cmdline"), "rb") as f:
                    args = f.read().decode("utf-8", "replace").strip("\0").split("\0")
                cli = any(os.path.basename(a) == "vllm" and i + 1 < len(args)
                          and args[i + 1] == "serve" for i, a in enumerate(args))
                module = any(a == "-m" and i + 1 < len(args)
                             and args[i + 1] == "vllm.entrypoints.openai.api_server"
                             for i, a in enumerate(args))
                if cli or module:
                    pids.append(int(pid))
            except (OSError, ValueError):
                continue
    except OSError:
        pass
    return sorted(pids)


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
_vllm_prev = {}     # port -> (ts, {metric: value})：帧间差分
_vllm_meta = {}     # port -> (ts, model, ctx)：模型名 60s 缓存
_vllm_ema = {}      # port -> prefill 速率 EMA（KV 按 2048 block 量化，需平滑）
_vllm_hist = {}     # port -> deque[(ts, gen_tokens)]：decode 5s 滑动窗口
_vllm_ratio = {}    # port -> (ts, tok/s)：最近一次完成请求的真实解码速率
_vllm_done_at = {}  # port -> ts：最近一次有请求完成的时刻（判空闲用）
_vllm_acc = {}      # port -> deque[(ts, {delta})]：60s 滚动窗口，算「最近完成请求」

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
    # 前缀缓存
    "vllm:prefix_cache_queries_total",
    "vllm:prompt_tokens_cached_total",
    # 请求级聚合（请求结束时一次性累加，用于「最近完成请求」）
    "vllm:request_prompt_tokens_sum",
    "vllm:request_prompt_tokens_count",
    "vllm:time_to_first_token_seconds_sum",
    "vllm:time_to_first_token_seconds_count",
    "vllm:request_prefill_time_seconds_sum",
    "vllm:request_decode_time_seconds_sum",
    "vllm:request_prefill_time_seconds_count",
    "vllm:request_decode_time_seconds_count",
    "vllm:request_generation_tokens_sum",
    "vllm:request_queue_time_seconds_sum",
)


def vllm_scrape(port, timeout=1.5):
    """抓 vLLM /metrics，返回所需累计值；失败返回 None（不抛、不落文件）。

    Prometheus 文本形如：
      vllm:prompt_tokens_total{engine="0",model_name="X"} 307910.0
    多个 engine/model 标签按同名求和（TP 单进程通常只有 1 个）。
    额外从 vllm:cache_config_info 的标签里取 num_gpu_blocks * block_size，
    换算成 KV 池总 token 容量（上下文用量要按 token 显示，不能只给百分比）。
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
        except ValueError:
            continue
        n = name.strip()
        if n == "vllm:cache_config_info":
            try:
                blocks = int(re.search(r'num_gpu_blocks="(\d+)"', rest).group(1))
                bsize = int(re.search(r'block_size="(\d+)"', rest).group(1))
                # Global block_size is not the hybrid cache capacity.
                out["physical_block_size"] = float(bsize)
                out["n_blocks"] = float(blocks)
            except Exception:
                pass
            continue
        if n not in VLLM_KEYS:
            continue
        try:
            out[n] = out.get(n, 0.0) + float(rest.rsplit("}", 1)[1].strip())
        except Exception:
            continue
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


_capacity_cache = {}


def parse_reported_capacity(text, api_pid):
    # Restrict evidence to the API process currently owning this log.
    marker = "(APIServer pid=%d)" % api_pid
    start = text.find(marker)
    if start < 0:
        return None
    match = re.search(r"GPU KV cache size: ([\d,]+) tokens", text[start:])
    return int(match.group(1).replace(",", "")) if match else None


def reported_kv_capacity(port):
    """Use this running engine's hybrid-aware startup report, never blocks*bs."""
    for pid in svc_pids():
        try:
            args = open("/proc/%d/cmdline" % pid, "rb").read().split(b"\0")
            if b"--port" in args and int(args[args.index(b"--port") + 1]) != port:
                continue
            log_path = os.readlink("/proc/%d/fd/1" % pid)
            stat = os.stat(log_path)
            key = (pid, log_path, stat.st_ino)
            cached = _capacity_cache.get(port)
            if cached and cached[0] == key and (cached[1] or time.monotonic() - cached[2] < 60):
                return cached[1]
            # Startup messages are at the beginning, not in the growing request tail.
            with open(log_path, "rb") as f:
                text = f.read(2 * 1024 * 1024).decode("utf-8", "replace")
            cap = parse_reported_capacity(text, pid)
            _capacity_cache[port] = (key, cap, time.monotonic())
            return cap
        except (OSError, ValueError, IndexError):
            continue
    return None


def vllm_meter(port, now):
    """差分算 vLLM 实时速度（两个信号，口径不同）。

    decode_aggregate：所有请求 generation_tokens_total 增量 / 真实采样时长，
      使用最近 5 秒内的采样平滑，包含正在生成的请求；不是单卡速度。
    decode_request：近期完成请求 token / 各请求解码时间总和，单路加权参考。
    prefill：prompt_tokens_total 同样是完成时累加（实测一次 +54,032），无法
      反映进行中的速度。真正实时的是 kv_cache_usage_perc：prefill 期间 KV
      按 2048 token/block 线性增长（实测 3.9k tok/s 时每 0.52s 加一块），
      差分即「本帧 KV 增速」，扣除 decode 自身带来的 KV 增长后就是 prefill。
      block 量化会让单帧抖动，故用 EMA 平滑；速率低于 600 tok/s 视为
      decode 的块级抖动，不记作 prefill。
    """
    m = vllm_scrape(port)
    if m is None:
        # Missing telemetry is not an engine restart. Counter reset protection
        # below still prevents joining different engine lifetimes.
        return None

    prev = _vllm_prev.get(port)
    if prev and (now <= prev[0] or m.get("vllm:generation_tokens_total", 0.0)
                 < prev[1].get("vllm:generation_tokens_total", 0.0)):
        # Never join samples across an engine counter reset or clock reversal.
        for state in (_vllm_hist, _vllm_ema, _vllm_acc, _vllm_ratio, _vllm_done_at):
            state.pop(port, None)
        prev = None
    _vllm_prev[port] = (now, m)
    prevm = prev[1] if prev else {}

    cap = reported_kv_capacity(port) or 0.0
    kvp = m.get("vllm:kv_cache_usage_perc", 0.0)
    kv_tok = None  # Physical block occupancy is not a logical token count.

    # ---- Aggregate output and per-request reference are separate measurements.
    # generation_tokens_total advances during generation on the installed engine.
    # Request duration/token histograms update at completion; retain that separate
    # reference for up to 120s, never substitute it for aggregate wall-time rate.
    gen = m.get("vllm:generation_tokens_total", 0.0)
    h = _vllm_hist.get(port)
    if h is None:
        h = _vllm_hist[port] = collections.deque(maxlen=64)
    h.append((now, gen))
    while h and now - h[0][0] > 5.0:
        h.popleft()
    win = 0.0
    span = 0.0
    if len(h) >= 2:
        span = h[-1][0] - h[0][0]
        d_gen = h[-1][1] - h[0][1]
        if span > 0.5 and d_gen > 0:
            win = d_gen / span
    if prev is None:
        d_gen_sum = d_dec_s = 0.0
    else:
        d_gen_sum = m.get("vllm:request_generation_tokens_sum", 0.0) - prevm.get(
            "vllm:request_generation_tokens_sum", 0.0
        )
        d_dec_s = m.get("vllm:request_decode_time_seconds_sum", 0.0) - prevm.get(
            "vllm:request_decode_time_seconds_sum", 0.0
        )
    if d_gen_sum > 0:
        _vllm_done_at[port] = now
    if d_gen_sum > 0 and d_dec_s > 0:
        _vllm_ratio[port] = (now, d_gen_sum / d_dec_s)
    _r = _vllm_ratio.get(port)
    _running = int(m.get("vllm:num_requests_running", 0.0))
    _fresh = (now - _vllm_done_at.get(port, 0.0)) < 2.0
    request_rate = _r[1] if (_r and now - _r[0] < 120.0) else None
    dec_est = request_rate if request_rate is not None else 0.0

    # ---- prefill：KV token 增速，扣掉 decode 自身带来的 KV 增长
    pre = 0.0
    prefill_scale = m.get("n_blocks", 0) * m.get("physical_block_size", 0)
    if prev is not None and prefill_scale:
        dt = now - prev[0]
        if dt >= 0.05:
            d_kv = (kvp - prevm.get("vllm:kv_cache_usage_perc", 0.0)) * prefill_scale
            rate = d_kv / dt
            floor = max(2000.0, 2.0 * dec_est)   # decode 的块级抖动最高约 1.5k，必须压掉
            if rate > floor:
                old = _vllm_ema.get(port, rate)
                _vllm_ema[port] = old * 0.65 + rate * 0.35
                pre = max(0.0, _vllm_ema.get(port, 0.0) - dec_est)
            else:
                _vllm_ema[port] = 0.0

    # ---- 对外 decode：空闲或正在 prefill 都没有输出 token，必须归零
    if (_running == 0 and not _fresh) or pre > 0:
        dec = 0.0
    else:
        dec = dec_est

    # ---- 前缀缓存命中（窗口内 cached / queries）
    # 前缀命中用累计值：帧内无请求时差值为 0，页面会闪成 null
    q_all = m.get("vllm:prefix_cache_queries_total", 0.0)
    c_all = m.get("vllm:prompt_tokens_cached_total", 0.0)
    cache_hit = round(c_all / q_all * 100.0, 1) if q_all > 0 else None

    # ---- 最近完成请求：60s 滚动窗口
    # TTFT 在「首个 token」时计数、完成数在「请求结束」时计数，两者落在不同帧，
    # 按帧取差值会得到 ttft=0（实测踩过）。改用窗口累加，各自的 count 单独做分母。
    _AK = (
        "request_prompt_tokens_count",
        "request_prompt_tokens_sum",
        "time_to_first_token_seconds_sum",
        "time_to_first_token_seconds_count",
        "request_prefill_time_seconds_sum",
        "request_decode_time_seconds_sum",
        "request_generation_tokens_sum",
        "request_queue_time_seconds_sum",
    )
    acc = _vllm_acc.get(port)
    if acc is None:
        acc = _vllm_acc[port] = collections.deque(maxlen=180)
    if prev is None:      # 首帧只有基线，差分会把累计值当增量灌进窗口
        _frame = {k: 0.0 for k in _AK}
    else:
        _frame = {k: m.get("vllm:" + k, 0.0) - prevm.get("vllm:" + k, 0.0) for k in _AK}
    acc.append((now, _frame))
    while acc and now - acc[0][0] > 60.0:
        acc.popleft()
    _tot = {k: sum(x[1][k] for x in acc) for k in _AK}

    n_done = _tot["request_prompt_tokens_count"]
    recent = None
    if n_done >= 1:
        p_sum = _tot["request_prompt_tokens_sum"]
        pref_s = _tot["request_prefill_time_seconds_sum"]
        dec_s = _tot["request_decode_time_seconds_sum"]
        gen_sum = _tot["request_generation_tokens_sum"]
        ttft_s = _tot["time_to_first_token_seconds_sum"]
        ttft_c = _tot["time_to_first_token_seconds_count"]
        q_s = _tot["request_queue_time_seconds_sum"]
        last_done = 0.0
        for _ts, _fr in reversed(acc):
            if _fr["request_prompt_tokens_count"] > 0:
                last_done = _ts
                break
        recent = {
            "n": int(n_done),
            "ttft_ms": int(round(ttft_s / ttft_c * 1000.0)) if ttft_c > 0 else None,
            "queue_ms": int(round(q_s / n_done * 1000.0)),
            "prefill_tps": int(round(p_sum / pref_s)) if pref_s > 0 else None,
            "decode_tps": round(gen_sum / dec_s, 1) if dec_s > 0 else None,
            "prompt": int(p_sum / n_done),
            "gen": int(gen_sum / n_done),
            "age_s": round(now - last_done, 1) if last_done else None,
            "win_s": 60,
        }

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
        "decode_aggregate": round(win, 1) if span > 0.5 else None,
        "decode_aggregate_window_s": round(span, 2),
        "decode_request": round(request_rate, 1) if request_rate is not None else None,
        "prefill": round(pre, 0),
        "active": int(m.get("vllm:num_requests_running", 0.0)),
        "waiting": int(m.get("vllm:num_requests_waiting", 0.0)),
        "kv": round(kvp * 100.0, 1),
        "kv_tok": kv_tok,
        "kv_cap": int(cap) if cap else None,
        "kv_cap_kind": "hybrid_equivalent" if cap else "unknown",
        "kv_cap_source": "active_engine_startup_log" if cap else None,
        "ctx": ctx,
        "spec_pct": spec_pct,
        "spec_tok": spec_tok,
        "cache_hit": cache_hit,
        "recent": recent,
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


def engine_frame(now, pids=None):
    # vLLM 优先：它暴露 /metrics 累计计数器，不吃 ninfer 的日志正则。
    # 同时只跑一种推理引擎（都占双卡），所以先探 vLLM 不会遮蔽其它引擎。
    v = vllm_meter(VLLM_PORT, now)
    if v is not None:
        return v
    if pids:
        meta = _vllm_meta.get(VLLM_PORT)
        return {"kind": "vllm", "port": VLLM_PORT,
                "model": meta[1] if meta else None,
                "ctx": meta[2] if meta else None,
                "metrics_stale": True}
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
        frame["pids"] = svc_pids()
        frame["up"] = uptime()
        frame["building"] = building()
        frame["engine"] = engine_frame(time.time(), frame["pids"])
        engine = frame["engine"] or {}
        frame["svc"] = ("active" if engine.get("kind") and not engine.get("metrics_stale")
                        else svc_state(frame["pids"]))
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
