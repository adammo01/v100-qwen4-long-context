"""Apply the Observatory presentation to the reviewed original monitoring HTML."""
from pathlib import Path
import argparse

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=ROOT / "deploy/v100-monitor-vllm/index.html")
    parser.add_argument("--output", type=Path, default=ROOT / "deploy/v100-monitor-vllm/index.html")
    args = parser.parse_args()
    html = args.source.read_text(encoding="utf-8")
    if '<!-- Observatory' in html:
        raise SystemExit("Already refreshed: use the saved pre-refresh HTML as --source")

    def replace(old, new):
        nonlocal html
        assert old in html, "Original HTML changed: " + old[:70]
        html = html.replace(old, new, 1)

    replace('</style>', '\n'+HERE.joinpath('refresh.css').read_text(encoding='utf-8')+'\n</style>')
    replace('<title>V100-S23 · 实时监控</title>', '<title>V100 Observatory · 推理控制台</title>')
    replace('<div class="brand">', '<div class="brand"><span class="brandmark" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="5" y="5" width="14" height="14" rx="3"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3"/></svg></span><div>')
    replace('<span class="sub" id="hSub">双 V100-SXM2-32G · NVLink</span>', '<span class="sub" id="hSub">双 V100-SXM2-32G · NVLink</span></div>')
    replace('上下文 <b id="ctxNow">', '用量 <b id="ctxNow">')
    replace('  </header>', '''  </header>
  <!-- Observatory / presentation only -->
  <div class="toolbar"><span class="eyebrow">OBSERVATORY / INFERENCE CONTROL</span>
    <button class="action" id="copyApi" type="button">复制 API</button>
    <button class="action" id="exportSnapshot" type="button">↓ 导出快照</button>
    <button class="action" id="focusMode" type="button" aria-pressed="false">专注模式</button>
    <button class="action" id="fullScreen" type="button">⤢ 全屏</button>
  </div>
  <section class="overview" aria-label="上下文能力与缓存容量">
    <div class="overview-main"><div class="eyebrow">SINGLE REQUEST LIMIT</div><h2>长上下文，清晰掌控。</h2>
      <p id="modelName">等待模型信息</p>
      <div class="overview-number"><strong id="contextLimit">—</strong><span>K tokens · 单请求上限</span></div>
      <p id="contextExact">等待服务报告上限</p>
      <div class="overview-foot"><span id="systemState" class="status-pill">等待实时数据</span><span id="queueNow">—</span><span>NVLink · TP2</span></div>
    </div>
    <div class="capacity-panel"><div class="capacity-ring" aria-hidden="true"><svg viewBox="0 0 120 120"><circle class="ring-track" cx="60" cy="60" r="52"/><circle class="ring-value" id="kvRing" cx="60" cy="60" r="52"/></svg><div class="ring-text"><b id="poolRatio">—</b><small>缓存池占用</small></div></div>
      <div class="capacity-content"><div class="eyebrow">SHARED KV CACHE</div><h3>KV 缓存池</h3><div class="capacity-value"><span id="poolUsed">—</span> <small>/ <span id="poolCap">—</span> tokens</small></div>
      <p>多个请求共用的缓存容量；空闲时也可能保留状态。<br>这里的容量不代表单条请求可以达到此长度。</p>
      <details><summary>512K 和缓存池容量有什么区别？</summary><p>512K = 524,288 tokens，是单次输入与输出合计上限。KV 总容量由引擎的缓存块计算，还需承担多请求与运行状态。并发能否接收由独立准入预算决定，不能按缓存池空闲容量直接推算。</p></details></div>
    </div>
  </section>''')
    # Put inference before hardware, retaining all original metric and control IDs.
    row_start = html.index('  <div class="grid row2"')
    row_end = html.index('\n  <section class="card"', row_start)
    inference = html[row_start:row_end]
    html = html[:row_start]+html[row_end:]
    replace('  <div class="grid row1">', inference+'\n  <div class="hardware-section"><div class="section-head"><h2>硬件遥测</h2><span class="line"></span><span>DUAL VOLTA / LIVE TELEMETRY</span></div>\n  <div class="grid row1">')
    replace('  <section class="card" style="margin-top:12px;--accent:var(--warn)">', '  </div>\n  <section class="card" id="powerPanel" style="margin-top:14px;--accent:var(--warn)">')
    replace('  <section class="card" style="margin-top:12px">', '  <section class="card" id="usagePanel" style="margin-top:14px">')
    replace('<label for="powerWatts">每张卡</label>', '<div class="power-presets" aria-label="功耗预设，仅填入"><button type="button" class="preset" data-watts="185">185 W</button><button type="button" class="preset" data-watts="220">220 W</button><button type="button" class="preset" data-watts="250">250 W</button></div><label for="powerWatts">每张卡</label>')
    replace('<div class="k">活跃 / 槽位</div>', '<div class="k">活跃请求</div>')
    replace('<div class="k">显存</div><div class="v" id="sVram">', '<div class="k">GPU 0 显存</div><div class="v" id="sVram">')
    replace('<span class="name">累计 / 环境</span>', '<span class="name">运行概览</span>')
    replace('      <div class="kv" style="margin-top:4px">', '''      <div class="kv" style="margin:0 0 16px">
        <div class="cell"><div class="k">两卡实时功耗</div><div class="v" id="totalPower">—</div></div>
        <div class="cell"><div class="k">本页 GPU 能耗估算</div><div class="v" id="sessionEnergy" title="本页收到采样后的功耗积分，不含整机功耗">—</div></div>
        <div class="cell"><div class="k">前缀缓存命中率</div><div class="v" id="cacheNow">—</div></div>
        <div class="cell"><div class="k">近期请求首字延迟</div><div class="v" id="recentLatency">—</div></div>
      </div><div class="kv" style="margin-top:4px">''')
    replace('  <div class="charts">', '''  <div class="section-head"><h2>实时趋势</h2><span class="line"></span><span>采样始于本页打开后</span></div>
  <div class="chart-controls"><div class="seg" aria-label="图表时间范围"><button type="button" data-range="120" aria-pressed="true">2 分钟</button><button type="button" data-range="300" aria-pressed="false">5 分钟</button><button type="button" data-range="900" aria-pressed="false">15 分钟</button></div><button class="action" id="pauseCharts" type="button" aria-pressed="false">暂停曲线</button><span class="range-note" id="rangeNote">等待首帧采样</span></div>
  <div class="charts">''')
    replace('GPU 功耗 · 近 2 分钟', 'GPU 功耗')
    replace('decode 吞吐 · 近 2 分钟', '输出吞吐')
    for id in ('cvPower','cvSpeed'):
        replace('<canvas id="'+id+'"></canvas>', '<canvas id="'+id+'" role="img" aria-label="'+('GPU 功耗趋势' if id=='cvPower' else '输出吞吐趋势')+'"></canvas><div class="chart-inspect" id="'+id+'Readout">悬停查看采样读数</div>')
    replace('  <footer>', '''  <div class="charts">
    <div class="chartbox"><h3>KV 缓存池占用<span class="legend"><span><em style="background:var(--g0)"></em>%</span></span></h3><canvas id="cvKv" role="img" aria-label="KV 缓存占用趋势"></canvas><div class="chart-inspect" id="cvKvReadout">悬停查看采样读数</div></div>
    <div class="chartbox"><h3>GPU 温度<span class="legend"><span><em style="background:var(--g0)"></em>GPU0</span><span><em style="background:var(--g1)"></em>GPU1</span></span></h3><canvas id="cvTemp" role="img" aria-label="GPU 温度趋势"></canvas><div class="chart-inspect" id="cvTempReadout">悬停查看采样读数</div></div>
  </div>
  <div class="bottom-grid">
    <section class="card"><div class="ctitle"><span class="name">状态事件</span><span class="tag">仅本页观察 · 最近 20 条</span></div><ul class="activity-list" id="activityList" data-empty="true"><li>等待状态变化…</li></ul></section>
    <section class="card"><div class="ctitle"><span class="name">健康概览</span><span class="tag">阈值提示 · 非硬件故障诊断</span></div><div class="health-items">
      <div class="health-item" id="healthService"><i class="health-light"></i><b>推理引擎</b><span>等待采样</span></div>
      <div class="health-item" id="healthTemp"><i class="health-light"></i><b>GPU 最高温度</b><span>—</span></div>
      <div class="health-item" id="healthDisk"><i class="health-light"></i><b>系统盘空间</b><span>—</span></div>
      <div class="health-item" id="healthQueue"><i class="health-light"></i><b>请求队列</b><span>—</span></div>
      </div><div class="endpoint" id="apiEndpoint">等待 API 地址</div></section>
  </div>
  <footer>''')
    replace('</div>\n\n<script>', '</div>\n<div id="toast" class="toast" role="status" aria-live="polite"></div>\n\n<script>')
    replace('var MAXPTS = 120;', 'var MAXPTS = 900;')
    replace('setTxt("sBatchK", "上下文占用");', 'setTxt("sBatchK", "KV 缓存池占用");')
    replace("'<span>上下文 <b>'", "'<span>单请求上限 <b>'")
    replace('口径 KV增速=prefill · 完成请求解码速率=decode', 'prefill 为 KV 增量估算 · decode 为完成请求统计')
    replace('    redraw();\n\n    $("chipClock")', '    updateOverview(f);\n    redraw();\n\n    $("chipClock")')
    replace('      setTxt("alertDetail",\n', '      setTxt("alertDetail",\n')  # anchor retained for drift detection
    # Avoid presenting obsolete ninfer recovery commands for the vLLM service.
    start=html.index('      setTxt("alertDetail",\n')
    end=html.index('\n    }else{',start)
    html=html[:start]+'''      setTxt("alertDetail", "当前未检测到可用推理引擎。检查 8084 /health 及模型日志；本页不自动重启服务。（PID: " + pids + "）");'''+html[end:]
    replace('    document.body.classList.remove("stale");', '    document.body.classList.remove("stale");')
    # Insert extension initialization before the original connect()/loadPower() calls.
    replace('  var powerToken = null, powerBusy = false, powerInitialized = false;', HERE.joinpath('refresh.js').read_text(encoding='utf-8')+'\n\n  var powerToken = null, powerBusy = false, powerInitialized = false;')
    replace('      document.body.classList.add("stale");\n      // 跨境', '      document.body.classList.add("stale");\n      stateChange("connection", false, "采样连接断开，正在重连", "warn");\n      // 跨境')
    replace('      retryCount = 0;\n    };', '      retryCount = 0;\n      stateChange("connection", true, "实时采样连接已建立");\n    };')
    from dense import apply
    html = apply(html)
    args.output.write_text(html,encoding='utf-8',newline='\n')
    print('Built',args.output)


if __name__ == '__main__':
    main()
