from pathlib import Path
p=Path('ops/monitor-health-20261212/agent.py');s=p.read_text(encoding='utf-8')
a=s.index('def svc_state():');b=s.index('\ndef log_stats():',a)
s=s[:a]+'''def vllm_health():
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
                    args = f.read().decode("utf-8", "replace").strip("\\0").split("\\0")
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

''' +s[b:]
a=s.index('    if m is None:\n',s.index('def vllm_meter'));b=s.index('\n    prev = ',a)
s=s[:a]+'''    if m is None:
        # Missing telemetry is not an engine restart. Counter reset protection
        # below still prevents joining different engine lifetimes.
        return None
''' +s[b:]
s=s.replace('def engine_frame(now):','def engine_frame(now, pids=None):')
needle='''    try:
        kind, port, slots = detect_engine()'''
s=s.replace(needle,'''    if pids:
        meta = _vllm_meta.get(VLLM_PORT)
        return {"kind": "vllm", "port": VLLM_PORT,
                "model": meta[1] if meta else None,
                "ctx": meta[2] if meta else None,
                "metrics_stale": True}
    try:
        kind, port, slots = detect_engine()''')
s=s.replace('''        frame["svc"] = svc_state()
        frame["pids"] = svc_pids()''','''        frame["pids"] = svc_pids()''')
s=s.replace('''        frame["engine"] = engine_frame(time.time())''','''        frame["engine"] = engine_frame(time.time(), frame["pids"])
        engine = frame["engine"] or {}
        frame["svc"] = ("active" if engine.get("kind") and not engine.get("metrics_stale")
                        else svc_state(frame["pids"]))''')
p.write_text(s,encoding='utf-8')
p=Path('deploy/v100-monitor-vllm/index.html');s=p.read_text(encoding='utf-8')
s=s.replace('<b>推理服务未运行</b>','<b id="alertTitle">推理服务状态异常</b>')
a=s.index('    // 服务未运行时的显式提示');b=s.index('    // 速度图',a)
s=s[:a]+'''    // A telemetry timeout must not be presented as a stopped engine.
    var alertBox = $("alert");
    var metricsStale = !!(f.engine && f.engine.metrics_stale);
    if(metricsStale || (!svcOk && f.svc)){
      alertBox.style.display = "block";
      var pids = (f.pids && f.pids.length) ? f.pids.join(",") : "无";
      setTxt("alertTitle", svcOk ? "监控指标暂不可用" : "推理服务健康检查未通过");
      setTxt("alertDetail", svcOk
        ? "8084 API 健康检查正常，本次指标采集失败；实时指标留空，等待下一次采样。（PID: " + pids + "）"
        : "8084 健康检查未通过，请检查模型日志；本页不自动重启服务。（PID: " + pids + "）");
      alertBox.style.borderColor = svcOk ? "var(--warn)" : "var(--bad)";
      alertBox.style.color = svcOk ? "var(--warn)" : "var(--bad)";
    }else{
      alertBox.style.display = "none";
    }

''' +s[b:]
s=s.replace("var phase=!hasEngine?'服务待就绪':waiting?", "var phase=eng.metrics_stale?'指标采集暂不可用':!hasEngine?'服务待就绪':waiting?")
s=s.replace("var hasEngine=!!eng.kind, active=", "var hasEngine=!!eng.kind, active=")
s=s.replace("setTxt('queueNow',active+' 活跃 / '+waiting+' 排队');", "setTxt('queueNow',eng.metrics_stale?'活跃 / 排队数据暂不可用':active+' 活跃 / '+waiting+' 排队');")
s=s.replace("healthRow('healthQueue','请求队列',waiting?", "healthRow('healthQueue','请求队列',eng.metrics_stale?'采样暂不可用':waiting?")
s=s.replace("hasEngine?eng.kind+' · :'+eng.port:'等待采集',hasEngine?'':'bad'", "eng.metrics_stale?'指标采集失败 · '+f.svc:hasEngine?eng.kind+' · :'+eng.port:'等待采集',eng.metrics_stale?'warn':hasEngine?'':'bad'")
p.write_text(s,encoding='utf-8')
