from pathlib import Path
p=Path('ops/monitor-kv-20261213/agent.py');s=p.read_text(encoding='utf-8')
pos=s.index('def vllm_meter(port, now):')
s=s[:pos]+'''_capacity_cache = {}


def parse_reported_capacity(text, api_pid):
    # Restrict evidence to the API process currently owning this log.
    marker = "(APIServer pid=%d)" % api_pid
    start = text.find(marker)
    if start < 0:
        return None
    match = re.search(r"GPU KV cache size: ([\\d,]+) tokens", text[start:])
    return int(match.group(1).replace(",", "")) if match else None


def reported_kv_capacity(port):
    """Use this running engine's hybrid-aware startup report, never blocks*bs."""
    for pid in svc_pids():
        try:
            args = open("/proc/%d/cmdline" % pid, "rb").read().split(b"\\0")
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


''' +s[pos:]
s=s.replace('    cap = m.get("cap_tokens") or 0.0','    cap = reported_kv_capacity(port) or 0.0')
s=s.replace('    kv_tok = int(round(kvp * cap)) if cap else None','    kv_tok = None  # Physical block occupancy is not a logical token count.')
s=s.replace('                out["cap_tokens"] = float(blocks * bsize)','                # Global block_size is not the hybrid cache capacity.\n                out["physical_block_size"] = float(bsize)')
s=s.replace('        "kv_cap": int(cap) if cap else None,','        "kv_cap": int(cap) if cap else None,\n        "kv_cap_kind": "hybrid_equivalent" if cap else "unknown",\n        "kv_cap_source": "active_engine_startup_log" if cap else None,')
# Keep the historical prefill estimate scale separate from the corrected capacity.
s=s.replace('    if prev is not None and cap:\n', '    prefill_scale = m.get("n_blocks", 0) * m.get("physical_block_size", 0)\n    if prev is not None and prefill_scale:\n')
s=s.replace('prevm.get("vllm:kv_cache_usage_perc", 0.0)) * cap','prevm.get("vllm:kv_cache_usage_perc", 0.0)) * prefill_scale')
p.write_text(s,encoding='utf-8')
p=Path('deploy/v100-monitor-vllm/index.html');s=p.read_text(encoding='utf-8')
s=s.replace('共享 KV 缓存池 · 已用 / 总容量','共享 KV 缓存池 · 占用率 / 折算容量')
s=s.replace('单请求上限包含输入和输出。KV 缓存池供多请求与保留状态共用，不代表单请求上限；并发接收由独立准入预算决定。','占用率来自引擎的物理缓存块使用率；容量来自当前运行引擎启动时按混合缓存结构计算的 token 等效容量。两者不能相乘得到实际已用 token，也不保证任意并发组合均可装满。单请求上限包含输入和输出；接收请求仍由独立准入预算决定。容量来源不可用时留空。')
s=s.replace("setTxt('poolUsed',eng.kv_tok==null?'—':eng.kv_tok.toLocaleString('zh-CN'));", "setTxt('poolUsed',kv===null?'—':kv.toFixed(1)+'%');")
s=s.replace('setTxt("sPreK", "prefill 实时");','setTxt("sPreK", "prefill 估算");')
p.write_text(s,encoding='utf-8')
