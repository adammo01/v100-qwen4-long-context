
(function(){
  "use strict";

  var MAXPTS = 900;
  var hist = { g0:[], g1:[], dec:[] };
  var lastFrameAt = 0;
  var es = null;

  var $ = function(id){ return document.getElementById(id); };
  var setTxt = function(id, v){ var e = $(id); if(e && e.textContent !== v) e.textContent = v; };
  var fmt = function(v, d){ return (v === null || v === undefined || isNaN(v)) ? "—" : Number(v).toFixed(d === undefined ? 1 : d); };
  var esc = function(s){
    return String(s === null || s === undefined ? "" : s).replace(/[&<>"]/g, function(c){
      return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c];
    });
  };

  function heatColor(pct){
    if(pct < 60) return "var(--ok)";
    if(pct < 85) return "var(--warn)";
    return "var(--bad)";
  }
  function pwColor(pw, limit){
    var r = limit ? pw / limit : 0;
    if(r < .6) return "var(--ok)";
    if(r < .87) return "var(--warn)";
    return "var(--bad)";
  }
  function tempColor(t){
    if(t < 65) return "var(--txt)";
    if(t < 80) return "var(--warn)";
    return "var(--bad)";
  }
  function dur(sec){
    if(sec === null || sec === undefined) return "—";
    sec = Math.floor(sec);
    var d = Math.floor(sec/86400), h = Math.floor(sec%86400/3600), m = Math.floor(sec%3600/60);
    if(d > 0) return d + "d " + h + "h";
    if(h > 0) return h + "h " + m + "m";
    return m + "m";
  }

  /* ---------- 32 核柱 ---------- */
  var coreEls = [];
  (function buildCores(){
    var host = $("coreBars");
    for(var i = 0; i < 32; i++){
      var slot = document.createElement("div");
      slot.className = "slot";
      slot.title = "core " + i;
      var b = document.createElement("i");
      slot.appendChild(b);
      host.appendChild(slot);
      coreEls.push(b);
    }
  })();

  /* ---------- canvas ---------- */
  function setupCanvas(cv){
    var dpr = window.devicePixelRatio || 1;
    var w = cv.clientWidth || 600, h = cv.clientHeight || 132;
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
    var ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx: ctx, w: w, h: h };
  }

  function drawChart(cv, series, yMax, unit){
    var s = setupCanvas(cv), ctx = s.ctx, w = s.w, h = s.h;
    var padL = 4, padR = 40, padT = 8, padB = 16;
    var iw = w - padL - padR, ih = h - padT - padB;

    ctx.clearRect(0, 0, w, h);

    // 网格
    ctx.strokeStyle = "#1a2230";
    ctx.lineWidth = 1;
    ctx.font = "10px " + getComputedStyle(document.body).getPropertyValue("--mono");
    ctx.fillStyle = "#4d5666";
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    for(var gi = 0; gi <= 4; gi++){
      var y = padT + ih * gi / 4;
      ctx.beginPath();
      ctx.moveTo(padL, Math.round(y) + .5);
      ctx.lineTo(padL + iw, Math.round(y) + .5);
      ctx.stroke();
      var val = yMax * (4 - gi) / 4;
      ctx.fillText(val >= 100 ? Math.round(val) : val.toFixed(0), padL + iw + 6, y);
    }

    var n = 0;
    series.forEach(function(s){ n = Math.max(n, s.data.length); });
    if(n < 2){
      ctx.fillStyle = "#3a4352";
      ctx.textAlign = "center";
      ctx.fillText("等待数据…", padL + iw/2, padT + ih/2);
      return;
    }

    series.forEach(function(sr){
      var d = sr.data;
      if(d.length < 2) return;
      var step = iw / (MAXPTS - 1);
      var xoff = iw - (d.length - 1) * step;

      // 面积
      var grd = ctx.createLinearGradient(0, padT, 0, padT + ih);
      grd.addColorStop(0, sr.fill || "rgba(77,159,255,.20)");
      grd.addColorStop(1, "rgba(0,0,0,0)");
      ctx.beginPath();
      ctx.moveTo(xoff, padT + ih);
      for(var i = 0; i < d.length; i++){
        var px = xoff + i * step;
        var py = padT + ih - Math.min(1, d[i] / yMax) * ih;
        ctx.lineTo(px, py);
      }
      ctx.lineTo(xoff + (d.length - 1) * step, padT + ih);
      ctx.closePath();
      ctx.fillStyle = grd;
      ctx.fill();

      // 线
      ctx.beginPath();
      for(var j = 0; j < d.length; j++){
        var xx = xoff + j * step;
        var yy = padT + ih - Math.min(1, d[j] / yMax) * ih;
        if(j === 0) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
      }
      ctx.strokeStyle = sr.color;
      ctx.lineWidth = 1.6;
      ctx.lineJoin = "round";
      ctx.stroke();

      // 末端点 + 值
      var lx = xoff + (d.length - 1) * step;
      var ly = padT + ih - Math.min(1, d[d.length - 1] / yMax) * ih;
      ctx.beginPath();
      ctx.arc(lx, ly, 2.4, 0, Math.PI * 2);
      ctx.fillStyle = sr.color;
      ctx.fill();
    });
  }

  function niceMax(v){
    if(!v || v < 10) return 20;
    var step = v <= 50 ? 10 : (v <= 200 ? 25 : (v <= 500 ? 50 : 100));
    return Math.ceil(v * 1.2 / step) * step;
  }

  function redraw(){
    var g2 = hist.g0.length && hist.g1.length
      ? { g0: hist.g0, g1: hist.g1 } : null;
    drawChart($("cvPower"), g2 ? [
      { data: hist.g0, color: "#4d9fff", fill: "rgba(77,159,255,.18)" },
      { data: hist.g1, color: "#a78bfa", fill: "rgba(167,139,250,.16)" }
    ] : [], 320, "W");
    var spdMax = 0;
    for(var i = 0; i < hist.dec.length; i++){ if(hist.dec[i] > spdMax) spdMax = hist.dec[i]; }
    drawChart($("cvSpeed"), hist.dec.length ? [
      { data: hist.dec, color: "#fbbf24", fill: "rgba(251,191,36,.18)" }
    ] : [], niceMax(spdMax), "tok/s");
  }

  /* ---------- 渲染一帧 ---------- */
  function render(f){
    lastFrameAt = Date.now();
    document.body.classList.remove("stale");

    var gpus = f.gpus || [];
    for(var i = 0; i < 2; i++){
      var g = gpus[i];
      var p = i === 0 ? "g0" : "g1";
      if(!g){
        setTxt(p + "pw", "—"); setTxt(p + "t", "—"); setTxt(p + "u", "—");
        setTxt(p + "mem", "—"); setTxt(p + "clk", "—"); setTxt(p + "tag", "缺失");
        continue;
      }
      setTxt(p + "pw", fmt(g.pw, 1));
      setTxt(p + "t", g.t + " °C");
      setTxt(p + "u", g.u + " %");
      setTxt(p + "mem", (g.mu/1024).toFixed(1) + " / " + (g.mt/1024).toFixed(0) + " GB");
      setTxt(p + "clk", g.c + " / " + g.cm + " MHz");
      setTxt(p + "tag", "上限 " + fmt(g.pl, 0) + " W");

      var bar = $(p + "bar");
      bar.style.width = Math.min(100, g.pw / (g.pl || 300) * 100) + "%";
      bar.style.background = pwColor(g.pw, g.pl);

      var tEl = $(p + "t");
      tEl.style.color = tempColor(g.t);
    }

    // CPU
    setTxt("cpuPct", fmt(f.cpu, 1));
    var cb = $("cpuBar");
    cb.style.width = Math.min(100, f.cpu || 0) + "%";
    cb.style.background = heatColor(f.cpu || 0);

    var temps = f.cores_temp || [];
    setTxt("cpuTemp", (f.pkg_temp !== null && f.pkg_temp !== undefined) ? fmt(f.pkg_temp, 1) + " °C" : "—");
    setTxt("cpuMhz", f.mhz ? (f.mhz/1000).toFixed(2) + " GHz" : "—");
    var ld = f.load || [];
    setTxt("cpuL1", ld.length ? fmt(ld[0], 2) : "—");
    setTxt("cpuL5", ld.length > 2 ? fmt(ld[1],2) + " / " + fmt(ld[2],2) : "—");

    var pcs = f.cores_pct || [];
    for(var c = 0; c < coreEls.length; c++){
      var v = pcs[c];
      var el = coreEls[c];
      if(v === null || v === undefined){
        el.style.height = "3px"; el.style.background = "#1e2631";
      }else{
        el.style.height = Math.max(2, Math.min(40, v / 100 * 40)) + "px";
        el.style.background = v > 0.5 ? heatColor(v) : "#1b2430";
        el.parentNode.title = "core " + c + " · " + v.toFixed(0) + "%";
      }
    }

    // 实时速度：优先 engine（llama-server /slots 差分），回退 ninfer 日志 stats
    var eng = f.engine || null;
    var thr = f.thr || null;
    var live = null;

    if(eng && eng.kind === "llama"){
      live = {
        decode: eng.decode, prefill: eng.prefill,
        active: eng.active, slots: eng.slots, ctx: eng.ctx,
        kind: "llama", port: eng.port, model: eng.model
      };
      setTxt("thrAt", "llama.cpp :" + eng.port + (eng.model ? " · " + eng.model : ""));
      setTxt("sPreK", "prefill");
      setTxt("sBatchK", "槽位上下文");
      setTxt("sBatch", eng.ctx ? String(eng.ctx) : "—");
      setTxt("sRate", "1 Hz · 差分");
    }else if(eng && eng.kind === "vllm"){
      live = {
        decode: eng.decode_aggregate, prefill: eng.prefill,
        decode_single: eng.decode_request,
        active: eng.active, waiting: eng.waiting,
        slots: null, ctx: eng.ctx,
        kind: "vllm", port: eng.port, model: eng.model, kv: eng.kv,
        kv_tok: eng.kv_tok, kv_cap: eng.kv_cap
      };
      setTxt("thrAt", "vLLM :" + eng.port + (eng.model ? " · " + eng.model : ""));
      setTxt("sPreK", "prefill 实时");
      setTxt("sBatchK", "KV 缓存池占用");
      var ct = "—";
      if(eng.kv_tok !== null && eng.kv_tok !== undefined && eng.kv_cap){
        ct = fmtTok(eng.kv_tok) + " / " + fmtTok(eng.kv_cap) + " · " + fmt(eng.kv, 1) + "%";
      }else if(eng.kv !== null && eng.kv !== undefined){
        ct = fmt(eng.kv, 1) + " %";
      }
      setTxt("sBatch", ct);
      setTxt("sRate", "1 Hz · /metrics");
    }else if(eng && eng.kind === "ninfer"){
      if(thr){
        var tage = (thr.age === null || thr.age === undefined) ? 999 : thr.age;
        var idle = tage > 3.5;
        live = {
          decode: idle ? 0 : thr.decode, prefill: idle ? 0 : thr.prefill,
          active: thr.run, slots: null, ctx: null,
          kind: "ninfer", port: eng.port, age: tage
        };
      }
      setTxt("thrAt", "ninfer :" + eng.port);
      setTxt("sPreK", "prefill");
      setTxt("sBatchK", "batch");
      setTxt("sBatch", thr ? thr.batch : "—");
      setTxt("sRate", "1 Hz · 日志");
    }else{
      setTxt("thrAt", f.svc === "active" ? "引擎探测中…" : "无引擎");
      setTxt("sPreK", "prefill");
      setTxt("sBatchK", "槽位上下文");
      setTxt("sBatch", "—");
      setTxt("sRate", "—");
      if(thr) live = { decode:0, prefill:0, active:0, slots:null, ctx:null, kind:"none", port:null };
    }

    if(eng && eng.metrics_stale){ live = null; setTxt("sRate", "指标采集失败"); }
    if(live){
      setTxt("sDec", fmt(live.decode, 1));
      setTxt("sSingleDec", fmt(live.decode_single, 1));
      setTxt("sPre", fmt(live.prefill, 0));
      setTxt("sRun", live.active + (live.slots ? " / " + live.slots : ""));
      $("sDec").style.color = live.active > 0 ? "var(--txt)" : "var(--dim2)";
      $("sPre").style.color = live.active > 0 ? "var(--txt)" : "var(--dim2)";
      var ph;
      if(live.active === 0) ph = "当前无活跃请求";
      else if(live.prefill > live.decode && live.prefill > 5) ph = "<b>prefill</b> " + fmt(live.prefill, 0) + " tok/s";
      else ph = live.active + " 个请求生成中";
      $("sPhase").innerHTML = ph;
    }else{
      setTxt("sDec", "—"); setTxt("sPre", "—"); setTxt("sRun", "—"); setTxt("sBatch", "—");
      setTxt("sSingleDec", "—");
      $("sPhase").textContent = eng && eng.metrics_stale ? "等待指标恢复" : "等待引擎";
    }

    var vr = (gpus[0] && gpus[0].mu) ? (gpus[0].mu/1024).toFixed(1) + " GB" : "—";
    setTxt("sVram", vr);

    var done = f.done;
    var rl = $("reqLine");
    var html = null;
    if(live && live.kind === "llama"){
      html = '<span>引擎 <b>llama-server</b></span>'
        + '<span>端口 <b>:' + live.port + '</b></span>'
        + '<span>模型 <b>' + esc(live.model || "—") + '</b></span>'
        + '<span class="pill">口径 Σ槽位 token 增量 ÷ 实际帧间隔</span>'
        + '';
    }else if(live && live.kind === "vllm"){
      html = '<span>引擎 <b>vLLM</b></span>'
        + '<span>端口 <b>:' + live.port + '</b></span>'
        + '<span>模型 <b>' + esc(live.model || "—") + '</b></span>'
        + (live.ctx ? '<span>单请求上限 <b>' + Math.round(live.ctx/1024) + 'K</b></span>' : '')
        + '<span>KV <b>' + fmt(live.kv,1) + '%</b></span>'
        + ((eng && eng.spec_pct !== null && eng.spec_pct !== undefined)
            ? '<span>投机接受 <b>' + fmt(eng.spec_pct,1) + '%</b> (' + fmt(eng.spec_tok,2) + ' tok/轮)</span>' : '')
        + (live.waiting ? '<span>排队 <b>' + live.waiting + '</b></span>' : '')
        + ((eng.cache_hit !== null && eng.cache_hit !== undefined)
            ? '<span>前缀命中 <b>' + fmt(eng.cache_hit, 1) + '%</b></span>' : '')
        + (eng.recent
            ? '<span>近完成 <b>' + eng.recent.n + '</b> 单 · TTFT <b>'
              + fmt(eng.recent.ttft_ms, 0) + ' ms</b> · decode <b>'
              + fmt(eng.recent.decode_tps, 1) + ' tok/s</b></span>' : '')
        + '<span class="pill">聚合：全部并发生成增量 ÷ 实际时间（近5秒）· 单路：近完成请求参考</span>'
        + '';
    }else if(done){
      var html = '<span>最近请求 <b>#' + done.req + '</b></span>'
        + '<span class="pill">' + done.finish + '</span>'
        + '<span>ttft <b>' + done.ttft + ' ms</b></span>'
        + '<span>prefill <b>' + done.prefill + '</b></span>'
        + '<span>decode <b>' + fmt(done.decode,1) + ' tok/s</b></span>'
        + '<span>生成 <b>' + done.gen + '</b> tok</span>'
        + '<span>耗时 <b>' + fmt(done.wall,2) + ' s</b></span>'
        + '<span>投机 <b>' + fmt(done.spec_pct,1) + '%</b> (' + fmt(done.spec,2) + ' tok/round)</span>'
        + (done.at ? '<span style="color:var(--dim2)">' + done.at + '</span>' : '');
    }
    if(html && rl._html !== html){ rl.innerHTML = html; rl._html = html; }

    // 环境
    setTxt("eUp", dur(f.up));
    setTxt("ePid", (f.pids && f.pids.length) ? f.pids.join(", ") : "—");
    setTxt("upTag", f.up ? "up " + dur(f.up) : "—");

    var m = f.mem || {};
    setTxt("eMem", m.tot ? (100 - (m.avail/m.tot*100)).toFixed(1) + " %" : "—");
    setTxt("fMem", m.tot ? (m.tot - m.avail).toFixed(1) + " / " + m.tot.toFixed(0) + " GB" : "—");
    var mb = $("fMemBar");
    mb.style.width = (m.pct || 0) + "%";
    mb.style.background = heatColor(m.pct || 0);

    var d = f.disk || {};
    setTxt("eDisk", d.tot ? d.pct.toFixed(0) + " %" : "—");
    setTxt("fDisk", d.tot ? d.free.toFixed(0) + " / " + d.tot.toFixed(0) + " GB 可用" : "—");
    var db = $("fDiskBar");
    db.style.width = (d.pct || 0) + "%";
    db.style.background = heatColor(d.pct || 0);

    var engineUp = !!(f.engine && f.engine.kind);
    var svcTxt, svcOk;
    if(f.engine && f.engine.kind === "llama"){
      svcTxt = "llama :" + f.engine.port; svcOk = true;
    }else if(f.engine && f.engine.kind === "ninfer"){
      svcTxt = "ninfer :" + f.engine.port; svcOk = (f.svc === "active");
    }else{
      svcTxt = f.svc || "无"; svcOk = (f.svc === "active");
    }
    setTxt("txtSvc", svcTxt);
    $("txtSvc").style.color = svcOk ? "var(--ok)" : "var(--bad)";
    setTxt("txtBuild", f.building ? "进行中" : "空闲");
    $("txtBuild").style.color = f.building ? "var(--warn)" : "var(--dim)";

    // 主机标识与地址
    if(f.host){ setTxt("hTitle", f.host); }
    if(f.ip){
      setTxt("hSub", "双 V100-SXM2-32G · NVLink · " + f.ip);
    }

    // A telemetry timeout must not be presented as a stopped engine.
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

    // 速度图与主数字使用同一聚合滑动窗口；停止生成后窗口自然归零。
    if(gpus.length >= 2){
      hist.g0.push(gpus[0].pw); hist.g1.push(gpus[1].pw);
      if(hist.g0.length > MAXPTS){ hist.g0.shift(); hist.g1.shift(); }
    }
    hist.dec.push(live ? live.decode : 0);
    if(hist.dec.length > MAXPTS) hist.dec.shift();
    updateOverview(f);
    redraw();

    $("chipClock").textContent = new Date().toLocaleTimeString("zh-CN", {hour12:false});
  }

  /* ---------- SSE ---------- */
  var es = null;
  var retryCount = 0;
  var MAX_RETRY = 8;

  function connect(){
    if(es) try{ es.close(); }catch(e){}
    es = new EventSource("/api/stream");

    es.onopen = function(){
      $("dotConn").className = "dot on";
      setTxt("txtConn", "已连接");
      retryCount = 0;
      stateChange("connection", true, "实时采样连接已建立");
    };
    es.onmessage = function(ev){
      var d;
      try{ d = JSON.parse(ev.data); }catch(e){ return; }
      if(d.kind === "conn"){
        $("dotConn").className = "dot " + (d.ok ? "on" : "off");
        setTxt("txtConn", d.msg || (d.ok ? "已连接" : "未连接"));
        return;
      }
      if(d.kind === "sample") render(d);
    };
    es.onerror = function(){
      $("dotConn").className = "dot off";
      document.body.classList.add("stale");
      stateChange("connection", false, "采样连接断开，正在重连", "warn");
      // 跨境链路偶发断流：EventSource 自带重连，但跨境丢包下可能连续失败，
      // 这里叠加指数退避重连，最多重试 MAX_RETRY 次后转为长间隔保活。
      retryCount++;
      var delay = Math.min(15000, 1000 * Math.pow(1.6, Math.min(retryCount, 6)));
      setTxt("txtConn", retryCount <= MAX_RETRY
        ? "断开，" + Math.round(delay/1000) + "s 后重连…"
        : "断线重连中…");
      try{ es.close(); }catch(e){}
      setTimeout(connect, delay);
    };
  }

  /* ---------- 帧龄 + resize ---------- */
  setInterval(function(){
    if(!lastFrameAt){ setTxt("fAge", "—"); return; }
    var age = (Date.now() - lastFrameAt) / 1000;
    var el = $("fAge");
    el.textContent = age.toFixed(1) + " s";
    el.style.color = age > 3 ? "var(--bad)" : (age > 1.5 ? "var(--warn)" : "var(--dim)");
    if(age > 6) document.body.classList.add("stale");
  }, 500);

  var rt = null;
  window.addEventListener("resize", function(){
    clearTimeout(rt);
    rt = setTimeout(redraw, 120);
  });

  /* ---------- 上下文用量（独立于 SSE 采样，30s 轮询账本） ---------- */
  function fmtTok(n){
    n = n || 0;
    if(n >= 1e9) return (n/1e9).toFixed(2) + "B";
    if(n >= 1e6) return (n/1e6).toFixed(2) + "M";
    if(n >= 1e3) return (n/1e3).toFixed(1) + "K";
    return Math.round(n).toString();
  }
  function fmtYuan(n){
    n = n || 0;
    if(n >= 100) return "¥" + n.toFixed(1);
    if(n >= 1) return "¥" + n.toFixed(2);
    return "¥" + n.toFixed(3);
  }
  function loadCtx(){
    fetch("/api/usage/snapshot", {cache:"no-store"}).then(function(r){ return r.json(); })
      .then(function(j){
        if(!j || !j.ok) return;
        var d = j.data || {};
        var h = d.hour || {}, t = d.today || {}, w = d.week || {}, m = d.month || {};
        setTxt("ctxNow", fmtTok(h.per_hour_window || h.total_tok || 0));
        setTxt("ctxHour", fmtTok(h.total_tok || 0) + " tok");
        setTxt("ctxToday", fmtTok(t.total_tok || 0) + " tok");
        setTxt("ctxWeek", fmtTok(w.total_tok || 0) + " tok");
        setTxt("ctxMonth", fmtTok(m.total_tok || 0) + " tok");
        setTxt("ctxYuan", fmtYuan(t.ds_yuan));
        setTxt("ctxYuanM", fmtYuan(m.ds_yuan));
        setTxt("ctxHit", t.prompt_tok ? t.cache_hit_pct.toFixed(1) + "%" : "暂无请求");
        setTxt("ctxHitHour", h.prompt_tok ? h.cache_hit_pct.toFixed(1) + "%" : "暂无请求");
        var accounting = d.cache_accounting || {}, corrected = accounting.since_fix || {};
        setTxt("ctxHitFixed", corrected.prompt_tok ? corrected.cache_hit_pct.toFixed(1) + "%" : "等待新样本");
        setTxt("cacheTodayTop", t.prompt_tok ? t.cache_hit_pct.toFixed(1) + "%" : "暂无请求");
        setTxt("cacheFixedTop", corrected.prompt_tok ? corrected.cache_hit_pct.toFixed(1) + "%" : "等待新样本");
        setTxt("cacheTodayTopLabel", accounting.legacy_today_batches ? "今日账本缓存（含旧口径）" : "今日账本缓存命中");
        $("cacheTodayTop").title = accounting.note || "今日 00:00 至今，按输入 token 加权";
        $("cacheFixedTop").title = "从采集修正后开始计数，历史旧记录不回填；" + (corrected.req || 0) + " 条请求";
        setTxt("ctxHitLabel", accounting.legacy_today_batches ? "今日账本缓存（含旧口径）" : "今日账本缓存命中");
        setTxt("cacheAccountingNote", accounting.note || "账本按窗口统计；引擎累计按本次启动统计，二者不能直接横比。");
        $("ctxHitFixed").title = accounting.since_fix_start ? "从 " + new Date(accounting.since_fix_start*1000).toLocaleString("zh-CN", {hour12:false}) + " 开始的新口径，" + corrected.req + " 条完成请求" : "等待修正后的完成请求样本";
        setTxt("ctxRows", (d.db && d.db.rows ? d.db.rows.toLocaleString() : "—") + " 条");
        var dot = $("dotCtx");
        if(dot) dot.className = "dot " + (d.db && d.db.rows ? "on" : "off");
      })
      .catch(function(){
        var dot = $("dotCtx");
        if(dot) dot.className = "dot off";
      });
  }
  loadCtx();
  setInterval(loadCtx, 30000);

  // Observatory: presentation-only controls; existing power authorization stays intact.
  var latestFrame = null, chartPaused = false, visiblePoints = 120, toastTimer;
  var observed = {}, previousState = null, sampleTimes = [], sessionEnergyWh = 0, energyLast = null;
  hist.kv = []; hist.t0 = []; hist.t1 = [];
  function notify(message){
    setTxt('toast', message); $('toast').classList.add('show');
    clearTimeout(toastTimer); toastTimer = setTimeout(function(){$('toast').classList.remove('show');},3000);
  }
  function eventNote(message, level){
    var list = $('activityList');
    if(list.dataset.empty){list.textContent='';delete list.dataset.empty;}
    var item=document.createElement('li'), clock=document.createElement('time'), dot=document.createElement('i'), text=document.createElement('span');
    item.className=level||'';clock.textContent=new Date().toLocaleTimeString('zh-CN',{hour12:false});text.textContent=message;
    item.append(clock,dot,text);list.prepend(item);while(list.children.length>20) list.lastElementChild.remove();
  }
  function stateChange(key,value,message,level){
    if(observed[key]!==value){
      if(observed[key]!==undefined || value) eventNote(message,level);
      observed[key]=value;
    }
  }
  function healthRow(id,label,value,level){
    var row=$(id);row.className='health-item '+(level||'');row.querySelector('b').textContent=label;row.querySelector('span').textContent=value;
  }
  function updateOverview(f){
    latestFrame=f;
    var eng=f.engine||{}, gs=f.gpus||[], now=Date.now();
    var hasEngine=!!eng.kind, active=Number(eng.active)||0, waiting=Number(eng.waiting)||0;
    var max=Number(eng.ctx)||0, kv=Number.isFinite(eng.kv)?eng.kv:null;
    setTxt('contextLimit', max ? (max/1024).toLocaleString('zh-CN',{maximumFractionDigits:1}) : '—');
    setTxt('contextExact', max ? max.toLocaleString('zh-CN')+' tokens · 输入 + 输出合计' : '等待服务报告上限');
    setTxt('modelName',eng.model||'模型信息暂不可用');
    setTxt('poolRatio',kv===null?'—':kv.toFixed(1)+'%');
    setTxt('poolUsed',eng.kv_tok==null?'—':eng.kv_tok.toLocaleString('zh-CN'));
    setTxt('poolCap',eng.kv_cap==null?'—':eng.kv_cap.toLocaleString('zh-CN'));
    $('kvRing').style.strokeDashoffset=kv===null?327:327*(1-Math.min(100,Math.max(0,kv))/100);
    $('kvRing').style.stroke=kv>90?'var(--warn)':'var(--g0)';
    var phase=eng.metrics_stale?'指标采集暂不可用':!hasEngine?'服务待就绪':waiting?'有请求排队':active?'正在处理请求':'服务就绪 · 当前空闲';
    setTxt('systemState',phase);$('systemState').className='status-pill '+(!hasEngine?'bad':eng.metrics_stale||waiting?'warning':'');
    setTxt('queueNow',eng.metrics_stale?'活跃 / 排队数据暂不可用':active+' 活跃 / '+waiting+' 排队');
    setTxt('cacheNow',eng.cache_hit==null?'—':eng.cache_hit.toFixed(2)+'%');
    setTxt('recentLatency',eng.recent&&eng.recent.ttft_ms!=null?fmt(eng.recent.ttft_ms,0)+' ms':'暂无近期样本');
    var power=gs.reduce(function(total,g){return total+(Number(g.pw)||0);},0);
    setTxt('totalPower',gs.length?power.toFixed(1)+' W':'—');
    if(energyLast && now-energyLast<5000) sessionEnergyWh+=power*(now-energyLast)/3600000;
    energyLast=now;setTxt('sessionEnergy',sessionEnergyWh.toFixed(2)+' Wh');
    var hottest=gs.length?Math.max.apply(null,gs.map(function(g){return Number(g.t)||0;})):null;
    healthRow('healthService',eng.metrics_stale?(f.svc==='active'?'推理 API 健康':'API 健康检查失败'):hasEngine?'推理引擎在线':'推理引擎未就绪',eng.metrics_stale?'指标采集失败 · '+f.svc:hasEngine?eng.kind+' · :'+eng.port:'等待采集',eng.metrics_stale?'warn':hasEngine?'':'bad');
    healthRow('healthTemp','GPU 最高温度',hottest===null?'暂无数据':hottest+' °C',hottest>=80?'bad':hottest>=70?'warn':'');
    var disk=f.disk||{};healthRow('healthDisk','系统盘空间',disk.free==null?'暂无数据':disk.free.toFixed(1)+' GB 可用',disk.pct>=95?'bad':disk.pct>=85?'warn':'');
    healthRow('healthQueue','请求队列',eng.metrics_stale?'采样暂不可用':waiting?waiting+' 条等待':'无排队',waiting?'warn':'');
    var addr=(f.ip&&/^\d{1,3}(\.\d{1,3}){3}$/.test(f.ip)?f.ip:location.hostname);
    setTxt('apiEndpoint',hasEngine?'http://'+addr+':'+eng.port+'/v1':'等待 API 地址');
    stateChange('engine',hasEngine,hasEngine?'推理服务在线':'推理服务暂不可用',hasEngine?'':'bad');
    var state=active?(eng.prefill>eng.decode&&eng.prefill>5?'prefill':'decode'):'idle';
    if(previousState!==null && previousState!==state) eventNote(state==='idle'?'引擎进入空闲，缓存可继续保留':state==='prefill'?'开始处理输入上下文':'进入输出生成阶段');
    previousState=state;
    stateChange('queue',waiting>0,waiting?'请求进入等待队列':'等待队列已清空',waiting?'warn':'');
    stateChange('hot',hottest!==null&&hottest>=70,hottest>=70?'GPU 温度达到 70°C，请关注散热':'GPU 温度已回落');
    stateChange('disk',disk.pct>=85,disk.pct>=85?'系统盘使用率超过 85%':'系统盘空间恢复','warn');
    hist.kv.push(kv);hist.t0.push(gs[0]?gs[0].t:null);hist.t1.push(gs[1]?gs[1].t:null);sampleTimes.push(now);
    ['kv','t0','t1'].forEach(function(k){if(hist[k].length>MAXPTS) hist[k].shift();});if(sampleTimes.length>MAXPTS) sampleTimes.shift();
    setTxt('rangeNote','本页已采集 '+sampleTimes.length+' 帧 · 最多保留 15 分钟');
    $('sRun').title='引擎当前报告的活跃请求数；不是允许并发的上限';
  }
  var baseRedraw=redraw;
  redraw=function(){
    if(chartPaused) return;
    var originals={};Object.keys(hist).forEach(function(k){originals[k]=hist[k];hist[k]=hist[k].slice(-visiblePoints);});
    var saved=MAXPTS;MAXPTS=visiblePoints;
    baseRedraw();
    drawChart($('cvKv'),[{data:hist.kv,color:'#56d8ed',fill:'rgba(86,216,237,.14)'}],100,'%');
    drawChart($('cvTemp'),[{data:hist.t0,color:'#56d8ed'},{data:hist.t1,color:'#9d9cff'}],100,'°C');
    Object.keys(originals).forEach(function(k){hist[k]=originals[k];});MAXPTS=saved;
  };
  ['cvPower','cvSpeed','cvKv','cvTemp'].forEach(function(id){
    $(id).addEventListener('mousemove',function(ev){
      if(chartPaused) return;
      var box=this.getBoundingClientRect(), n=Math.min(sampleTimes.length,visiblePoints);
      if(!n) return;
      var ratio=Math.max(0,Math.min(1,(ev.clientX-box.left)/(box.width-40)));
      var ago=Math.round((1-ratio)*(visiblePoints-1)), idx=sampleTimes.length-1-ago;
      if(idx<0){setTxt(id+'Readout','该时刻尚未采集数据');return;}
      var keys=id==='cvPower'?['g0','g1']:id==='cvTemp'?['t0','t1']:id==='cvKv'?['kv']:['dec'];
      var unit=id==='cvPower'?' W':id==='cvTemp'?' °C':id==='cvKv'?' %':' tok/s';
      setTxt(id+'Readout',new Date(sampleTimes[idx]).toLocaleTimeString('zh-CN',{hour12:false})+' · '+keys.map(function(k){return fmt(hist[k][idx],1)+unit;}).join(' / '));
    });
    $(id).addEventListener('mouseleave',function(){setTxt(id+'Readout','悬停查看采样读数');});
  });
  document.querySelectorAll('[data-range]').forEach(function(btn){btn.addEventListener('click',function(){
    visiblePoints=Number(this.dataset.range);document.querySelectorAll('[data-range]').forEach(function(b){b.setAttribute('aria-pressed',String(b===btn));});
    if(chartPaused){chartPaused=false;setTxt('pauseCharts','暂停曲线');$('pauseCharts').setAttribute('aria-pressed','false');}redraw();
  });});
  $('pauseCharts').addEventListener('click',function(){chartPaused=!chartPaused;this.textContent=chartPaused?'继续曲线':'暂停曲线';this.setAttribute('aria-pressed',String(chartPaused));notify(chartPaused?'曲线已暂停，实时数值和后台采样继续更新':'曲线已恢复');if(!chartPaused) redraw();});
  $('focusMode').addEventListener('click',function(){var on=document.body.classList.toggle('focus-mode');this.setAttribute('aria-pressed',String(on));this.textContent=on?'退出专注':'专注模式';redraw();});
  $('fullScreen').addEventListener('click',function(){
    var op=document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen();if(op&&op.catch) op.catch(function(){notify('当前浏览器未允许全屏');});
  });
  $('copyApi').addEventListener('click',function(){
    var text=$('apiEndpoint').textContent;if(!latestFrame||!latestFrame.engine){notify('尚未获取 API 地址');return;}
    function fallback(){var el=document.createElement('textarea');el.value=text;el.style.position='fixed';el.style.opacity='0';document.body.append(el);el.select();var ok=document.execCommand('copy');el.remove();notify(ok?'已复制 OpenAI 兼容 API 地址':'复制未成功，请在健康概览中选择地址复制');}
    if(navigator.clipboard&&window.isSecureContext) navigator.clipboard.writeText(text).then(function(){notify('已复制 OpenAI 兼容 API 地址');}).catch(fallback);else fallback();
  });
  $('exportSnapshot').addEventListener('click',function(){
    if(!latestFrame){notify('等待首帧数据后再导出');return;}
    // Export only telemetry, never /api/power tokens or credentials.
    var doc={exported_at:new Date().toISOString(),sample:latestFrame,notes:{context:'engine.ctx 是单请求输入+输出上限',kv_pool:'engine.kv_cap 是缓存池容量，不是单请求上限',energy:'仅本页观测到的 GPU 功耗积分，不含整机功耗'}};
    var url=URL.createObjectURL(new Blob([JSON.stringify(doc,null,2)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download='v100-snapshot-'+Date.now()+'.json';a.click();setTimeout(function(){URL.revokeObjectURL(url);},1000);notify('监控快照已导出');
  });
  document.querySelectorAll('[data-watts]').forEach(function(btn){btn.addEventListener('click',function(){
    if($('powerWatts').disabled){notify('当前连接只允许查看功耗');return;} $('powerWatts').value=this.dataset.watts;$('powerWatts').focus();notify('已填入 '+this.dataset.watts+' W，点击应用后才会生效');
  });});


  var powerToken = null, powerBusy = false, powerInitialized = false;
  function renderPower(data){
    if(!data.ok) throw new Error(data.error || "读取功耗失败");
    powerToken = data.token;
    $("powerCurrent").textContent = data.gpus.map(function(g){return "GPU " + g.index + " · " + g.watts + " W";}).join(" / ");
    var low = Math.max.apply(null, data.gpus.map(function(g){return g.min;}));
    var high = Math.min.apply(null, data.gpus.map(function(g){return g.max;}));
    $("powerWatts").min = low; $("powerWatts").max = high;
    $("powerRange").textContent = "允许范围 " + low + "–" + high + " W / 卡；应用后立即生效，无需重启推理。";
    $("powerBoot").textContent = "开机上限：" + (data.boot_watts == null ? "未设置" : data.boot_watts + " W / 卡") + (data.can_control ? "" : " · 仅局域网可修改，公网访问只读");
    if(!powerInitialized && data.gpus.length){$("powerWatts").value = data.gpus[0].watts;powerInitialized = true;}
    ["powerWatts","powerPersist","powerApply"].forEach(function(id){$(id).disabled = !data.can_control || powerBusy;});
  }
  function loadPower(){
    if(powerBusy) return;
    fetch("/api/power",{cache:"no-store"}).then(function(r){return r.json();}).then(renderPower).catch(function(e){
      powerToken = null; $("powerApply").disabled = true;
      $("powerMessage").textContent = "功耗读取失败：" + e.message;
    });
  }
  $("powerForm").addEventListener("submit",function(event){
    event.preventDefault();
    if(powerBusy || !powerToken || !$("powerForm").reportValidity()) return;
    var watts = Number($("powerWatts").value), persist = $("powerPersist").checked;
    if(!Number.isInteger(watts)) return;
    powerBusy = true; $("powerApply").disabled = true; $("powerMessage").textContent = "正在应用…";
    fetch("/api/power",{method:"POST",headers:{"Content-Type":"application/json","X-Power-Token":powerToken},body:JSON.stringify({watts:watts,persist:persist})})
      .then(function(r){return r.json();}).then(function(data){
        if(!data.ok) throw new Error(data.error || "设置失败");
        $("powerMessage").textContent = "已应用 " + watts + " W / 卡" + (persist ? "，重启后保持" : "，仅本次生效");
      }).catch(function(e){$("powerMessage").textContent = e.message;})
      .finally(function(){powerBusy = false;loadPower();});
  });
  loadPower(); setInterval(loadPower,15000);

  connect();

  /* ---------- 首屏完整性自检 + 自动重载 ----------
     跨境链路丢包时，首次 HTML 可能被截断（实测同一 URL 返回长度在
     23875/6199/16150/0 之间随机）。截断的页面里关键 DOM 会缺失，
     表现为「一直转圈 / 数值永远不更新」。检测到关键元素缺失就重载。 */
  (function guardFirstLoad(){
    var need = ["g0pw","sDec","coreBars","cvPower","alert"];
    var missing = need.filter(function(id){ return !document.getElementById(id); });
    if(missing.length === 0) return;
    var n = parseInt(sessionStorage.getItem("_v100_reload") || "0", 10);
    if(n >= 5) return;                 // 最多重载 5 次
    sessionStorage.setItem("_v100_reload", String(n + 1));
    setTimeout(function(){ location.reload(); }, 800 * (n + 1));
  })();
})();
