#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""设置电子税务局「全量发票查询」的开票日期区间（TDesign 日期框）。

    python etax_set_range.py 2026-10-01 2026-11-30 [TABID]

为什么分两阶段（evaluate 导航 + 真实点击）：
    TDesign 的日期 cell 只认 trusted 鼠标事件。实测 el.click() 后 input 值不变，
    真实点击后立即更新。所以 evaluate 只做「打开面板 + 导航到年月 + 返回坐标」，
    点日由 browser_click 完成。

输出一行 JSON：{"start":{...},"end":{...},"ok":true}
退出码：0 都成功 / 2 入参错 / 3 有一侧失败
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
DB = os.path.abspath(os.path.join(REPO, "..", "dev-browser"))
TMP = os.path.join(REPO, ".tmp")
TEMPLATE = os.path.join(HERE, "etax_nav_one.js")


def mcp(tool, payload, timeout=120):
    """调用 mcpcall，返回 (ok, 解析后的 dict 或原始文本)。"""
    os.makedirs(TMP, exist_ok=True)
    fd, path = tempfile.mkstemp(suffix=".json", dir=TMP)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        r = subprocess.run(
            ["node", "scripts/mcpcall.js", tool, "--args-file", path],
            cwd=DB, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            env=dict(os.environ, MSYS_NO_PATHCONV="1"),
        )
        raw = (r.stdout or "") + (r.stderr or "")
        try:
            return True, json.loads(raw)
        except Exception:
            return False, raw.strip()[:400]
    except Exception as e:
        return False, "exc: %s" % e
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def nav(ph, iso, tab):
    """阶段 1：打开面板、导航年月，返回目标日坐标。"""
    js = open(TEMPLATE, encoding="utf-8").read()
    js = js.replace("__PH__", ph).replace("__ISO__", iso)
    ok, out = mcp("browser_evaluate", {"tabId": tab, "expression": js}, timeout=90)
    if not isinstance(out, dict):
        return {"ok": False, "err": "evaluate unparsable", "raw": out}
    if isinstance(out.get("result"), dict):
        out = out["result"]
    return out


def read_value(ph, tab):
    """回读输入框当前值。"""
    expr = (
        "(()=>{const e=[...document.querySelectorAll('input')]"
        ".find(i=>i.placeholder===%s&&i.getClientRects().length);"
        "return {value:e?e.value:null}})()" % json.dumps(ph)
    )
    ok, out = mcp("browser_evaluate", {"tabId": tab, "expression": expr}, timeout=60)
    if isinstance(out, dict) and isinstance(out.get("result"), dict):
        out = out["result"]
    return (out or {}).get("value") if isinstance(out, dict) else None


def set_one(ph, iso, tab, retries=3):
    """设置单侧日期。失败重试：TDesign 在上一请求刚改完页面时偶发点击不落地
    （实测同一目标连跑两次，第一次 val 未变、第二次成功）。"""
    import time
    attempts = []
    for attempt in range(retries + 1):
        r = nav(ph, iso, tab)
        if not r.get("nav"):
            attempts.append({"try": attempt, "stage": "nav", "err": r.get("err")})
            time.sleep(0.8)
            continue
        ok, _ = mcp("browser_click", {"tabId": tab, "x": r["x"], "y": r["y"]}, timeout=90)
        time.sleep(0.45)
        val = read_value(ph, tab)
        if val == iso:
            return {"ok": True, "ph": ph, "want": iso, "value": val,
                    "ym": r.get("ym"), "cell": r.get("cellCls"),
                    "tries": attempt + 1, "trace": r.get("trace")}
        attempts.append({"try": attempt, "stage": "click", "got": val,
                         "cell": r.get("cellCls"), "ym": r.get("ym"),
                         "stable": r.get("stable")})
        time.sleep(0.9)
    return {"ok": False, "ph": ph, "want": iso, "value": read_value(ph, tab),
            "err": "value mismatch after retries", "attempts": attempts}


def read_summary(tab):
    """读页面底部的查询结果汇总（金额/税额/条数）。"""
    expr = """(()=>{
      const info=document.querySelector('.statistics-info');
      const nums=info?[...info.querySelectorAll('.info-number')].map(e=>e.textContent.trim()):[];
      const txt=document.body.innerText||'';
      const m=txt.match(/共\\s*(\\d+)\\s*条/);
      return {amount:nums[0]||null,tax:nums[1]||null,rows:m?m[1]:null,
              text:info?info.textContent.trim().slice(0,120):null};
    })()"""
    ok, out = mcp("browser_evaluate", {"tabId": tab, "expression": expr}, timeout=60)
    if isinstance(out, dict) and isinstance(out.get("result"), dict):
        out = out["result"]
    return out if isinstance(out, dict) else {}


def list_months(tab):
    """读月份标签（t-tabs__nav-item），去重并带坐标。"""
    expr = """(()=>{
      const seen=new Set(), out=[];
      for (const e of document.querySelectorAll('.t-tabs__nav-item')) {
        if (!e.getClientRects().length) continue;
        const t=e.textContent.trim();
        if (!/年\\s*\\d+\\s*月/.test(t) || seen.has(t)) continue;
        seen.add(t);
        const r=e.getBoundingClientRect();
        out.push({m:t, x:Math.round(r.x+r.width/2), y:Math.round(r.y+r.height/2),
                  active:e.classList.contains('t-is-active')});
      }
      return out;
    })()"""
    ok, out = mcp("browser_evaluate", {"tabId": tab, "expression": expr}, timeout=60)
    if isinstance(out, dict) and isinstance(out.get("result"), list):
        out = out["result"]
    return out if isinstance(out, list) else []


def run_query_months(tab, wait_s=10, max_months=14):
    """点「查询」→ 逐月点标签 → 汇总每月金额。

    页面规则（实测提示条原文）：系统查询数据按月显示，每月明细需单独点击月份标签。
    所以跨月区间直接查询一定返回 0 条，必须逐月取。
    """
    import time
    expr = ("(()=>{const b=[...document.querySelectorAll('button')]"
            ".find(x=>x.getClientRects().length&&x.textContent.trim()==='查询');"
            "if(!b)return null;const r=b.getBoundingClientRect();"
            "return{x:Math.round(r.x+r.width/2),y:Math.round(r.y+r.height/2)}})()")
    ok, pos = mcp("browser_evaluate", {"tabId": tab, "expression": expr}, timeout=60)
    if isinstance(pos, dict) and isinstance(pos.get("result"), dict):
        pos = pos["result"]
    if not isinstance(pos, dict) or not pos.get("x"):
        return {"clicked": False, "err": "query button not found"}

    ok, _ = mcp("browser_click", {"tabId": tab, "x": pos["x"], "y": pos["y"]}, timeout=90)
    time.sleep(2.0)

    months = list_months(tab)
    if not months:
        # 没有月份标签 = 单月区间，直接读汇总
        time.sleep(1.5)
        s = read_summary(tab)
        return {"clicked": True, "mode": "single", "amount": s.get("amount"),
                "tax": s.get("tax"), "rows": s.get("rows")}

    detail = []
    for mo in months[:max_months]:
        ok, _ = mcp("browser_click", {"tabId": tab, "x": mo["x"], "y": mo["y"]}, timeout=90)
        deadline = time.time() + wait_s
        s = {}
        while time.time() < deadline:
            time.sleep(1.0)
            s = read_summary(tab)
            if s.get("amount") or (s.get("rows") not in (None, "", "0")):
                break
        detail.append({"m": mo["m"], "amount": s.get("amount"),
                       "tax": s.get("tax"), "rows": s.get("rows")})

    def num(v):
        try:
            return float(str(v).replace(",", ""))
        except Exception:
            return 0.0
    return {
        "clicked": True, "mode": "monthly", "months": detail,
        "total_amount": round(sum(num(d.get("amount")) for d in detail), 2),
        "total_tax": round(sum(num(d.get("tax")) for d in detail), 2),
        "total_rows": sum(int(d["rows"]) for d in detail
                          if str(d.get("rows") or "").isdigit()),
    }


def main():
    if len(sys.argv) < 3:
        print("usage: etax_set_range.py START END [TABID] [--query]", file=sys.stderr)
        return 2
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    # 查询默认关闭：页面规则是「按月显示，需逐月点标签」，跨月汇总仍在验证中。
    # 设日期是已验证稳定的核心能力；查询用 --query 显式开启。
    do_query = "--query" in sys.argv
    start, end = args[0], args[1]
    tab = int(args[2]) if len(args) > 2 else 2900

    # ── 操作顺序：页面对"起点不能晚于终点"做硬约束，晚于终点的日期整月 disabled ──
    # 目标整体往后移时必须先把终点推过去，否则起点面板里所有格子都不可点。
    cur_start = read_value("开票日期起", tab)
    cur_end = read_value("开票日期止", tab)
    steps = []
    if cur_end and start > cur_end:
        # 临时把终点推到不早于目标起点（优先用目标终点）
        bridge = max(end, start)
        r = set_one("开票日期止", bridge, tab)
        steps.append({"step": "bridge_end", "to": bridge, "ok": r["ok"], "value": r.get("value")})
        if not r["ok"]:
            print(json.dumps({"start": None, "end": r, "ok": False,
                              "err": "bridge end failed", "curve": steps,
                              "before": {"start": cur_start, "end": cur_end}}, ensure_ascii=False))
            return 3

    a = set_one("开票日期起", start, tab)
    b = set_one("开票日期止", end, tab)
    q = run_query_months(tab) if (do_query and a["ok"] and b["ok"]) else None
    out = {"start": a, "end": b, "ok": bool(a["ok"] and b["ok"]),
           "curve": steps,
           "before": {"start": cur_start, "end": cur_end}}
    if q is not None:
        out["query"] = q
    print(json.dumps(out, ensure_ascii=False))
    return 0 if (a["ok"] and b["ok"]) else 3


if __name__ == "__main__":
    sys.exit(main())
