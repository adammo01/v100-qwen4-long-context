"""Compact owner view, composed after the Observatory build."""
from pathlib import Path
import re


def apply(html):
    css = Path(__file__).with_name('dense.css').read_text(encoding='utf-8')
    html = html.replace('</style>', '\n'+css+'\n</style>', 1)
    start = html.index('  <section class="overview"')
    end = html.index('</section>', start)+len('</section>')
    html = html[:start]+'''  <section class="overview" aria-label="引擎与容量">
    <div class="overview-main"><div class="model-block"><b id="modelName">等待模型信息</b>
      <div class="overview-foot"><span id="systemState" class="status-pill">等待采样</span><span id="queueNow">—</span></div></div>
      <div class="limit-block"><div class="overview-number"><strong id="contextLimit">—</strong><span>K · 单请求上限</span></div><p id="contextExact">输入 + 输出</p></div></div>
    <div class="capacity-panel"><div class="capacity-ring" aria-hidden="true"><svg viewBox="0 0 120 120"><circle class="ring-track" cx="60" cy="60" r="52"/><circle class="ring-value" id="kvRing" cx="60" cy="60" r="52"/></svg><div class="ring-text"><b id="poolRatio">—</b></div></div>
      <div class="capacity-content"><h3>共享 KV 缓存池 · 已用 / 总容量</h3><div class="capacity-value"><span id="poolUsed">—</span> <small>/ <span id="poolCap">—</span> tokens</small></div>
      <details><summary>容量口径说明</summary><p>单请求上限包含输入和输出。KV 缓存池供多请求与保留状态共用，不代表单请求上限；并发接收由独立准入预算决定。</p></details></div></div>
  </section>'''+html[end:]
    start = html.index('  <div class="section-head"><h2>实时趋势')
    end = html.index('  <div class="bottom-grid">', start)
    trends = html[start:end]
    opening = '  <div class="charts">'
    first = trends.index(opening)
    second = trends.index(opening, first + len(opening))
    closing = trends.rfind('  </div>', first, second)
    assert not trends[closing + len('  </div>'):second].strip()
    trends = trends[:closing] + trends[closing+len('  </div>'):second] + trends[second+len(opening):]
    html = html[:start]+html[end:]
    anchor = '  <div class="hardware-section">'
    assert anchor in html
    html = html.replace(anchor, '<section id="trendArea">'+trends+'</section>\n'+anchor, 1)
    html = html.replace('<div class="k">前缀缓存命中率</div>', '<div class="k" title="引擎本次启动以来的累计 token 命中率">引擎累计缓存命中</div>')
    html = html.replace('<span class="name">实时输出速度</span>', '<span class="name">输出吞吐 · 最近采样窗口</span>')
    html = html.replace('空闲 · 无活跃请求', '当前无活跃请求')
    html = html.replace('<span class="pill">空闲自动归零</span>', '')
    anchor='<div class="cell"><div class="k">近期请求首字延迟</div><div class="v" id="recentLatency">—</div></div>'
    assert anchor in html
    html = html.replace(anchor, anchor+'''<div class="cell"><div class="k" id="cacheTodayTopLabel">今日账本缓存命中</div><div class="v" id="cacheTodayTop">—</div></div>
        <div class="cell"><div class="k">修正后缓存命中</div><div class="v" id="cacheFixedTop">等待新样本</div></div>''', 1)
    html = html.replace('<div class="k">采样</div><div class="v" id="sRate">', '<div class="k">采样来源</div><div class="v" id="sRate">')
    html = html.replace('<span class="name">上下文用量</span>', '<span class="name">用量与缓存统计</span>')
    html = html.replace('<div class="cell"><div class="k">本月</div><div class="v" id="ctxMonth">—</div></div>', '''<div class="cell"><div class="k">本月</div><div class="v" id="ctxMonth">—</div></div>
      <div class="cell"><div class="k">近 1h 账本缓存命中</div><div class="v" id="ctxHitHour">—</div></div>
      <div class="cell"><div class="k">修正后缓存命中</div><div class="v" id="ctxHitFixed">等待新样本</div></div>''')
    html = html.replace('<div class="k">今日缓存命中率</div>', '<div class="k" id="ctxHitLabel">今日账本缓存命中</div>')
    html = html.replace('  <section class="card" id="usagePanel"', '  <section class="card" id="usagePanel"',1)
    anchor='  <div class="bottom-grid">'
    # Put accounting note inside its card, not between unrelated cards.
    pos=html.index('id="ctxRows"');end=html.index('  </section>',pos)
    html=html[:end]+'    <div class="account-note" id="cacheAccountingNote">账本缓存命中按输入 token 加权；与引擎启动累计口径不同。</div>\n'+html[end:]
    html=html.replace('setTxt("ctxHit", (t.cache_hit_pct || 0).toFixed(1) + "%");', '''setTxt("ctxHit", t.prompt_tok ? t.cache_hit_pct.toFixed(1) + "%" : "暂无请求");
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
        $("ctxHitFixed").title = accounting.since_fix_start ? "从 " + new Date(accounting.since_fix_start*1000).toLocaleString("zh-CN", {hour12:false}) + " 开始的新口径，" + corrected.req + " 条完成请求" : "等待修正后的完成请求样本";''')
    html=html.replace("setTxt('cacheNow',eng.cache_hit==null?'—':eng.cache_hit.toFixed(1)+'%');", "setTxt('cacheNow',eng.cache_hit==null?'—':eng.cache_hit.toFixed(2)+'%');")
    return html
