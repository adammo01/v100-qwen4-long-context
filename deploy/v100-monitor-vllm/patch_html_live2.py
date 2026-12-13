# -*- coding: utf-8 -*-
"""前端把 vLLM 的实时口径显示出来：prefill 标注「实时」、上下文按 token 显示、
补前缀命中与最近完成请求统计。只动渲染层，不动采集与其它分支。
"""
import io
import shutil
import sys
import time

P = "/home/ubuntu/v100-monitor/index.html"

DASH = "—"


def build_pairs():
    dash = DASH
    pairs = []

    pairs.append((
        '<div class="cell"><div class="k">prefill</div><div class="v" id="sPre">' + dash + '</div></div>',
        '<div class="cell"><div class="k" id="sPreK">prefill</div><div class="v" id="sPre">' + dash + '</div></div>',
    ))

    pairs.append((
        '      setTxt("sBatchK", "槽位上下文");\n'
        '      setTxt("sBatch", eng.ctx ? String(eng.ctx) : "' + dash + '");\n'
        '      setTxt("sRate", "1 Hz · 差分");',
        '      setTxt("sPreK", "prefill");\n'
        '      setTxt("sBatchK", "槽位上下文");\n'
        '      setTxt("sBatch", eng.ctx ? String(eng.ctx) : "' + dash + '");\n'
        '      setTxt("sRate", "1 Hz · 差分");',
    ))

    pairs.append((
        '        kind: "vllm", port: eng.port, model: eng.model, kv: eng.kv\n'
        '      };\n'
        '      setTxt("thrAt", "vLLM :" + eng.port + (eng.model ? " · " + eng.model : ""));\n'
        '      setTxt("sBatchK", "KV 占用");\n'
        '      setTxt("sBatch", (eng.kv === null || eng.kv === undefined) ? "' + dash + '" : eng.kv.toFixed(1) + " %");\n'
        '      setTxt("sRate", "1 Hz · /metrics 差分");',
        '        kind: "vllm", port: eng.port, model: eng.model, kv: eng.kv,\n'
        '        kv_tok: eng.kv_tok, kv_cap: eng.kv_cap\n'
        '      };\n'
        '      setTxt("thrAt", "vLLM :" + eng.port + (eng.model ? " · " + eng.model : ""));\n'
        '      setTxt("sPreK", "prefill 实时");\n'
        '      setTxt("sBatchK", "上下文占用");\n'
        '      var ct = "' + dash + '";\n'
        '      if(eng.kv_tok !== null && eng.kv_tok !== undefined && eng.kv_cap){\n'
        '        ct = fmtTok(eng.kv_tok) + " / " + fmtTok(eng.kv_cap) + " · " + fmt(eng.kv, 1) + "%";\n'
        '      }else if(eng.kv !== null && eng.kv !== undefined){\n'
        '        ct = fmt(eng.kv, 1) + " %";\n'
        '      }\n'
        '      setTxt("sBatch", ct);\n'
        '      setTxt("sRate", "1 Hz · /metrics");',
    ))

    pairs.append((
        '      setTxt("sBatchK", "batch");\n'
        '      setTxt("sBatch", thr ? thr.batch : "' + dash + '");\n'
        '      setTxt("sRate", "1 Hz · 日志");',
        '      setTxt("sPreK", "prefill");\n'
        '      setTxt("sBatchK", "batch");\n'
        '      setTxt("sBatch", thr ? thr.batch : "' + dash + '");\n'
        '      setTxt("sRate", "1 Hz · 日志");',
    ))

    pairs.append((
        '      setTxt("thrAt", f.svc === "active" ? "引擎探测中…" : "无引擎");\n'
        '      setTxt("sBatchK", "槽位上下文");',
        '      setTxt("thrAt", f.svc === "active" ? "引擎探测中…" : "无引擎");\n'
        '      setTxt("sPreK", "prefill");\n'
        '      setTxt("sBatchK", "槽位上下文");',
    ))

    pairs.append((
        "        + (live.waiting ? '<span>排队 <b>' + live.waiting + '</b></span>' : '')\n"
        "        + '<span class=\"pill\">口径 Σtoken 增量 ÷ 实际帧间隔</span>'",
        "        + (live.waiting ? '<span>排队 <b>' + live.waiting + '</b></span>' : '')\n"
        "        + ((eng.cache_hit !== null && eng.cache_hit !== undefined)\n"
        "            ? '<span>前缀命中 <b>' + fmt(eng.cache_hit, 1) + '%</b></span>' : '')\n"
        "        + (eng.recent\n"
        "            ? '<span>近完成 <b>' + eng.recent.n + '</b> 单 · TTFT <b>'\n"
        "              + fmt(eng.recent.ttft_ms, 0) + ' ms</b> · decode <b>'\n"
        "              + fmt(eng.recent.decode_tps, 1) + ' tok/s</b></span>' : '')\n"
        "        + '<span class=\"pill\">口径 KV 增速 = prefill · 5s 窗口 = decode</span>'",
    ))
    return pairs


def main():
    src = io.open(P, encoding="utf-8").read()
    if 'id="sPreK"' in src:
        print("ALREADY_PATCHED")
        return 0
    bak = P + ".bak-live-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copyfile(P, bak)
    miss = []
    for old, new in build_pairs():
        if old not in src:
            miss.append(old.splitlines()[0][:70])
            continue
        src = src.replace(old, new, 1)
    if miss:
        print("MISS %d:" % len(miss))
        for m in miss:
            print("   ", m)
        print("未写入，备份：", bak)
        return 2
    io.open(P, "w", encoding="utf-8", newline="").write(src)
    print("patched index.html backup=%s" % bak)
    for must in ("sPreK", "kv_tok", "cache_hit", "recent", "上下文占用"):
        print("contains %-10s %s" % (must, must in src))
    return 0


if __name__ == "__main__":
    sys.exit(main())
