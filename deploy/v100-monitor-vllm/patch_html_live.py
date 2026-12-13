# -*- coding: utf-8 -*-
"""前端把 vLLM 的实时口径显示出来：prefill 标注「实时」、上下文按 token 显示、
补前缀命中与最近完成请求统计。只动渲染层，不动采集与其它分支。"""
import io
import shutil
import sys
import time

P = "/home/ubuntu/v100-monitor/index.html"

PAIRS = [
    (
        '<div class="cell"><div class="k">prefill</div><div class="v" id="sPre">\u2014</div></div>',
        '<div class="cell"><div class="k" id="sPreK">prefill</div><div class="v" id="sPre">\u2014</div></div>',
    ),
    (
        '''      setTxt("sBatchK", "槽位上下文");
      setTxt("sBatch", eng.ctx ? String(eng.ctx) : "\\u2014");
      setTxt("sRate", "1 Hz · 差分");''',
        '''      setTxt("sPreK", "prefill");
      setTxt("sBatchK", "槽位上下文");
      setTxt("sBatch", eng.ctx ? String(eng.ctx) : "\\u2014");
      setTxt("sRate", "1 Hz · 差分");''',
    ),
    (
        '''      live = {
        decode: eng.decode, prefill: eng.prefill,
        active: eng.active, waiting: eng.waiting,
        slots: null, ctx: eng.ctx,
        kind: "vllm", port: eng.port, model: eng.model, kv: eng.kv
      };
      setTxt("thrAt", "vLLM :" + eng.port + (eng.model ? " · " + eng.model : ""));
      setTxt("sBatchK", "KV 占用");
      setTxt("sBatch", (eng.kv === null || eng.kv === undefined) ? "\\u2014" : eng.kv.toFixed(1) + " %");
      setTxt("sRate", "1 Hz · /metrics 差分");''',
        '''      live = {
        decode: eng.decode, prefill: eng.prefill,
        active: eng.active, waiting: eng.waiting,
        slots: null, ctx: eng.ctx,
        kind: "vllm", port: eng.port, model: eng.model, kv: eng.kv,
        kv_tok: eng.kv_tok, kv_cap: eng.kv_cap
      };
      setTxt("thrAt", "vLLM :" + eng.port + (eng.model ? " · " + eng.model : ""));
      setTxt("sPreK", "prefill 实时");
      setTxt("sBatchK", "上下文占用");
      var ct = "\\u2014";
      if(eng.kv_tok !== null && eng.kv_tok !== undefined && eng.kv_cap){
        ct = fmtTok(eng.kv_tok) + " / " + fmtTok(eng.kv_cap) + " · " + fmt(eng.kv, 1) + "%";
      }else if(eng.kv !== null && eng.kv !== undefined){
        ct = fmt(eng.kv, 1) + " %";
      }
      setTxt("sBatch", ct);
      setTxt("sRate", "1 Hz · /metrics");''',
    ),
    (
        '''      setTxt("sBatchK", "batch");
      setTxt("sBatch", thr ? thr.batch : "\\u2014");
      setTxt("sRate", "1 Hz · 日志");''',
        '''      setTxt("sPreK", "prefill");
      setTxt("sBatchK", "batch");
      setTxt("sBatch", thr ? thr.batch : "\\u2014");
      setTxt("sRate", "1 Hz · 日志");''',
    ),
    (
        '''      setTxt("thrAt", f.svc === "active" ? "引擎探测中\\u2026" : "无引擎");
      setTxt("sBatchK", "槽位上下文");''',
        '''      setTxt("thrAt", f.svc === "active" ? "引擎探测中\\u2026" : "无引擎");
      setTxt("sPreK", "prefill");
      setTxt("sBatchK", "槽位上下文");''',
    ),
    (
        '''        + (live.waiting ? '<span>排队 <b>' + live.waiting + '</b></span>' : '')
        + '<span class="pill">口径 \\u03a3token 增量 \\u00f7 实际帧间隔</span>\'''',
        '''        + (live.waiting ? '<span>排队 <b>' + live.waiting + '</b></span>' : '')
        + ((eng.cache_hit !== null && eng.cache_hit !== undefined)
            ? '<span>前缀命中 <b>' + fmt(eng.cache_hit, 1) + '%</b></span>' : '')
        + (eng.recent
            ? '<span>近完成 <b>' + eng.recent.n + '</b> 单 · TTFT <b>'
              + fmt(eng.recent.ttft_ms, 0) + ' ms</b> · decode <b>'
              + fmt(eng.recent.decode_tps, 1) + ' tok/s</b></span>' : '')
        + '<span class="pill">口径 KV 增速 = prefill \\u00b7 5s 窗口 = decode</span>\'''',
    ),
]


def main():
    src = io.open(P, encoding="utf-8").read()
    if 'id="sPreK"' in src:
        print("ALREADY_PATCHED")
        return 0
    bak = P + ".bak-live-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copyfile(P, bak)
    miss = []
    for old, new in PAIRS:
        if old not in src:
            miss.append(old.splitlines()[0][:70])
            continue
        src = src.replace(old, new, 1)
    if miss:
        print("MISS %d:" % len(miss))
        for m in miss:
            print("   ", m)
        print("备份保留：", bak)
        return 2
    io.open(P, "w", encoding="utf-8", newline="").write(src)
    print("patched index.html backup=%s" % bak)
    for must in ("sPreK", "kv_tok", "cache_hit", "recent", "上下文占用"):
        print("contains %-10s %s" % (must, must in src))
    return 0


if __name__ == "__main__":
    sys.exit(main())
