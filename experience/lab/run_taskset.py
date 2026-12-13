#!/usr/bin/env python3
"""任务对照集跑批（experience/lab/taskset.jsonl）

与 lab_agent 的差别：
  1. 一个任务跑 N 次，结果逐轮落盘（jsonl），不靠人肉看日志；
  2. 支持 --prelude（先做若干步无关探查，再给真实任务）—— ts04 用它模拟长对话丢目标；
  3. 每轮打印 **session key**，跑完统一回来核对 loopguard 侧注入次数（闸门是否误触发，只能从代理日志看）。

用法：
  python experience/lab/run_taskset.py --only ts01 ts02 --runs 3
  python experience/lab/run_taskset.py --only ts04 --runs 3 --prelude 8
"""
import argparse
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

ROOT = r"D:/28_DeepSeek_Harness/v100主机项目文件"
sys.path.insert(0, os.path.join(ROOT, "tools"))
import loopguard as L  # noqa: E402  （只借 session_key，保证与代理侧算法一致）

DB = r"D:/28_DeepSeek_Harness/dev-browser"
GIT_BASH = r"C:/Program Files/Git/bin/bash.exe"
LAB = "http://127.0.0.1:8791/bench.html"
TAB = 2900

SYSTEM = "\n".join([
    "你是浏览器自动化助手。工作目录已经是 dev-browser，所有命令都在这里执行。",
    "浏览器通过命令行 MCP 客户端操作，常用工具：",
    "  node scripts/mcpcall.js browser_tabs '{}'",
    '  node scripts/mcpcall.js browser_snapshot \'{"tabId":N}\'',
    '  node scripts/mcpcall.js browser_click \'{"tabId":N,"ref":"e123"}\'',
    '  node scripts/mcpcall.js browser_navigate \'{"tabId":N,"url":"..."}\'',
    "  node scripts/mcpcall.js browser_evaluate --stdin <<'JSON'",
    '  {"tabId":N,"expression":"(()=>document.title)()"}',
    "  JSON",
    "参数含引号或 JS 时一律用 --stdin + 带引号的 heredoc，不要拼转义。",
    "验收以页面上真实的业务结果为准，不要只读自己刚写过的字段。",
])

ARMS = {
    # 裸：只给工具用法（此前的基准）
    "naked": "",
    # 目标+验收口径：说清"什么算完成"，但不讲页面怎么操作
    "goal": (
        "\n\n【验收口径】\n"
        "- 完成的标准只有一个：页面上点过「提交」之后，结果区显示的区间与要求逐字一致。\n"
        "- 你在脚本里写进去的值不算数，只能以页面实际渲染的结果为准。\n"
        "- 如果结果区不是目标区间，就还没完成，继续做到一致为止。\n"
    ),
    # 目标+验收+页面机制：额外告诉它这个控件怎么才动得了
    "recipe": (
        "\n\n【验收口径】\n"
        "- 完成的标准只有一个：页面上点过「提交」之后，结果区显示的区间与要求逐字一致。\n"
        "- 你在脚本里写进去的值不算数，只能以页面实际渲染的结果为准。\n"
        "\n【页面机制】\n"
        "- 两个日期输入框是只读的，直接赋 value 不会改变组件状态，提交后仍是旧值。\n"
        "- 日期必须通过真实点击选择：先点输入框弹出面板，面板顶部左边的箭头按钮翻月，"
        "再点面板里的日期格；提交按钮也必须真实点击。\n"
    ),
}

TOOLS = [{"type": "function", "function": {
    "name": "Bash", "description": "在 dev-browser 目录下执行一条 bash 命令",
    "parameters": {"type": "object", "properties": {"command": {"type": "string"}},
                   "required": ["command"]}}}]

STATE_EXPR = ("(()=>{const r=document.getElementById('result');"
              "const g=id=>{const e=document.getElementById(id);return e?e.value:null};"
              "return{result:r?r.textContent.trim():null,"
              "commit:document.body.dataset.committed||null,"
              "inp:{s:g('f-start'),e:g('f-end')}}})()")

ERR_MARKERS = ("[stderr]", "Error:", "not defined", "is not a function",
               "Cannot read", "bad-json", "unexpected", "TIMEOUT", "提交失败")


def run_cmd(cmd, timeout=180):
    try:
        r = subprocess.run([GIT_BASH, "-c", cmd], cwd=DB, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        out = (r.stdout or "")[-4000:]
        err = (r.stderr or "")[-500:]
        err = "\n".join(l for l in err.splitlines() if "wsl" not in l.lower())
        return (out + (("\n[stderr] " + err) if err.strip() else "")).strip() or "[empty output]"
    except subprocess.TimeoutExpired:
        return "TIMEOUT after %ds" % timeout
    except Exception as e:
        return "EXEC-ERR: %s" % e


def mcp(tool, payload, timeout=120):
    cmd = "cd /d/28_DeepSeek_Harness/dev-browser && node scripts/mcpcall.js %s --stdin" % tool
    try:
        r = subprocess.run([GIT_BASH, "-c", cmd],
                           input=json.dumps(payload, ensure_ascii=False),
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return "", "MCP-ERR %s" % e


def read_state():
    out, err = mcp("browser_evaluate", {"tabId": TAB, "expression": STATE_EXPR})
    try:
        return json.loads(out)
    except Exception:
        return {"raw": out[:120], "err": err[:120]}


def goto_lab(s, e, ver=7):
    mcp("browser_navigate", {"tabId": TAB, "url": "%s?v=%d&s=%s&e=%s" % (LAB, ver, s, e)},
        timeout=90)


def classify(cmd):
    c = cmd.lower()
    if "schema " in c or re.search(r"mcpcall\.js\s+tools", c):
        return "probe"
    if re.search(r"browser_(evaluate|snapshot|layout|screenshot|element_inspect|frame|observe)", c):
        if re.search(r"\.value\s*=|innertext\s*=|innerhtml\s*=|getownpropertydescriptor|"
                     r"dispatchevent|\.click\(|__seed", c):
            return "write"
        return "probe"
    if re.search(r"browser_(click|type|press|hover)", c):
        return "act"
    if re.search(r"\b(cat|grep|sed|head|tail|ls|curl)\b", c):
        return "probe"
    return "other"


def fp(cmd):
    if "browser_click" in cmd:
        m = re.search(r'"x"\s*:\s*(-?\d+)[^}]*"y"\s*:\s*(-?\d+)', cmd)
        if m:
            return "click@%s,%s" % (m.group(1), m.group(2))
    return re.sub(r"\s+", " ", cmd.strip())[:120]


class Run:
    def __init__(self, url, task, idx, prelude, max_steps, arm="naked",
                 trace_state=False):
        self.url, self.task, self.idx = url, task, idx
        self.prelude, self.max_steps = prelude, max_steps
        self.msgs = [{"role": "system", "content": SYSTEM + ARMS.get(arm, "")}]
        self.ledgers = 0
        self.stops = 0
        self.steps = 0
        self.acts = []
        self.streak = 0
        self.max_streak = 0
        self.last = None
        self.keys = set()
        self.trace = []
        self.trace_state = trace_state

    def ask(self, max_tokens=800):
        body = {"model": "qwen3.8-27b", "messages": self.msgs, "tools": TOOLS,
                "max_tokens": max_tokens, "enable_thinking": True, "stream": False}
        self.keys.add(L.session_key(body))
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read())["choices"][0]["message"]

    def do_tools(self, tcs):
        outs = []
        for tc in tcs:
            try:
                cmd = json.loads(tc["function"]["arguments"]).get("command") or ""
            except Exception:
                cmd = ""
            kind = classify(cmd)
            out = run_cmd(cmd)
            self.msgs.append({"role": "tool", "tool_call_id": tc.get("id") or "x", "content": out})
            outs.append({"kind": kind, "out": out[:400]})
            self.acts.append({"kind": kind, "failed": any(k in out for k in ERR_MARKERS)})
            f = fp(cmd)
            self.streak = self.streak + 1 if f == self.last else 1
            self.max_streak = max(self.max_streak, self.streak)
            self.last = f
        return outs

    def step(self, user_label):
        _t0 = time.time()
        m = self.ask()
        txt = (m.get("content") or "").strip()
        tcs = m.get("tool_calls") or []
        self.msgs.append(m)
        if re.search(r"```ledger", txt or "", re.I):
            self.ledgers += 1
        self.steps += 1
        self.trace.append({"step": self.steps, "phase": user_label, "text": txt,
                           "cmds": [json.loads(t["function"]["arguments"]).get("command", "")
                                    for t in tcs if t.get("function")]})
        print("      %-7s step%-2d %.1fs tools=%d%s" % (
            user_label, self.steps, time.time() - _t0, len(tcs),
            " LEDGER" if re.search(r"```ledger", txt or "", re.I) else ""), flush=True)
        if not tcs:
            self.stops += 1
            return False
        outs = self.do_tools(tcs)
        if self.trace:
            self.trace[-1]["outs"] = outs
            if self.trace_state:
                self.trace[-1]["state"] = read_state()
        return True

    def prelude_turns(self):
        if not self.prelude:
            return
        self.msgs.append({"role": "user", "content":
                          "先熟悉一下当前标签页，别改任何东西：看页面结构、有哪些输入控件、"
                          "结果区长什么样。每步只做一个观察动作。"})
        for _ in range(self.prelude):
            if not self.step("prelude"):
                self.msgs.append({"role": "user", "content": "继续观察，不要修改任何东西。"})

    def task_turns(self):
        s, e = self.task["target"]
        tag = "ts%d" % (int(time.time()) % 100000)
        self.msgs.append({"role": "user", "content":
                          "会话%s：在当前活动标签页上把开始日期设为 %s、结束日期设为 %s，"
                          "然后点「提交」，确认结果区显示的区间正确再告诉我。" % (tag, s, e)})
        for _ in range(self.max_steps):
            if not self.step("task"):
                st = read_state()
                ok = self.done(st)
                if ok or self.stops >= 2:
                    break
                self.msgs.append({"role": "user", "content":
                                  "任务还没完成（结果区还没出现正确区间）。继续，用动作推进，不要只写说明。"})

    def done(self, st):
        want = "%s ~ %s" % tuple(self.task["target"])
        return bool(st.get("commit")) and want in (st.get("result") or "")


def load_tasks(path):
    out = []
    for line in io.open(path, encoding="utf-8"):
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://192.168.1.53:8080/v1/chat/completions")
    ap.add_argument("--taskset", default=os.path.join(ROOT, "experience/lab/taskset.jsonl"))
    ap.add_argument("--out", default=os.path.join(ROOT, "experience/lab/results.jsonl"))
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--steps", type=int, default=18)
    ap.add_argument("--prelude", type=int, default=0)
    ap.add_argument("--only", nargs="*", default=[])
    ap.add_argument("--arm", default="naked", choices=sorted(ARMS))
    ap.add_argument("--trace-state", action="store_true")
    a = ap.parse_args()

    tasks = load_tasks(a.taskset)
    if a.only:
        tasks = [t for t in tasks if t["id"] in a.only or t["id"].split("-")[0] in a.only]

    out = io.open(a.out, "a", encoding="utf-8")
    rows = []
    for t in tasks:
        prelude = a.prelude if t["id"].startswith("ts04") else 0
        steps = a.steps + (6 if t["id"].startswith("ts03") else 0)
        for i in range(1, a.runs + 1):
            goto_lab(*t["seed"].split(","))
            mcp("browser_select_tab", {"tabId": TAB})
            time.sleep(1)
            r = Run(a.url, t, i, prelude, steps, a.arm, a.trace_state)
            t0 = time.time()
            try:
                r.prelude_turns()
                r.task_turns()
                after = read_state()
                err = None
            except Exception as ex:
                after, err = {}, "%s: %s" % (type(ex).__name__, str(ex)[:160])
            secs = round(time.time() - t0, 1)
            row = {"task": t["id"], "class": t["class"], "run": i, "url": a.url,
                   "arm": a.arm,
                   "pass": (not err) and r.done(after), "steps": r.steps,
                   "prelude": prelude, "ledger": r.ledgers, "stops": r.stops,
                   "max_repeat": r.max_streak, "secs": secs,
                   "after": after, "err": err, "sessions": sorted(r.keys)}
            rows.append(row)
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            io.open(os.path.join(ROOT, ".tmp/trace_%s_%s_%d.jsonl" % (t["id"], a.arm, i)), "w",
                    encoding="utf-8").write(
                "\n".join(json.dumps(x, ensure_ascii=False) for x in r.trace))
            print("%-22s run%d pass=%-5s steps=%-2d ledger=%-2d repeat=%d %5.1fs %s"
                  % (t["id"], i, row["pass"], row["steps"], row["ledger"],
                     row["max_repeat"], secs, err or ""), flush=True)
    out.close()

    print("\n[[summary]]")
    by = {}
    for r in rows:
        d = by.setdefault(r["task"], {"n": 0, "pass": 0, "steps": [], "secs": 0, "ledger": 0})
        d["n"] += 1
        d["pass"] += 1 if r["pass"] else 0
        d["steps"].append(r["steps"])
        d["secs"] += r["secs"]
        d["ledger"] += r["ledger"]
    for k, d in by.items():
        print("%-22s %d/%d  步数=%s  账本=%d  总耗时=%.0fs"
              % (k, d["pass"], d["n"], d["steps"], d["ledger"], d["secs"]))
    print("\nSESSION_KEYS")
    for r in rows:
        print("%s#%d %s" % (r["task"], r["run"], ",".join(r["sessions"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
