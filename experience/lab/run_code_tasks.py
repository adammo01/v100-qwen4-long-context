#!/usr/bin/env python3
"""非 UI 任务对照：代码修复 / 数据聚合 / 日志排查。

与 run_taskset 的区别：工作目录是独立沙箱，验收由**本地检查器**跑（不看模型自述）。
用法：python experience/lab/run_code_tasks.py --runs 2
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

ROOT = r"D:/28_DeepSeek_Harness/v100主机项目文件"
sys.path.insert(0, os.path.join(ROOT, "tools"))
import loopguard as L  # noqa: E402

GIT_BASH = r"C:/Program Files/Git/bin/bash.exe"
BASE = os.path.join(ROOT, ".tmp/ct")

SYSTEM = "\n".join([
    "你是一个工程师助手。当前工作目录就是任务目录，用 bash 在里面干活。",
    "只能通过 Bash 工具执行命令；不要假设有编辑器，写文件用 cat > 文件 <<'EOF' … EOF 或 python。",
    "改完自己验证一遍再结束；结束时用一句话说明你做了什么。",
])

TOOLS = [{"type": "function", "function": {
    "name": "Bash", "description": "在任务目录下执行一条 bash 命令",
    "parameters": {"type": "object", "properties": {"command": {"type": "string"}},
                   "required": ["command"]}}}]

# ── 任务定义 ────────────────────────────────────────────────────────────────

CALC = "def average(xs):\n    total = sum(xs)\n    return total / (len(xs) - 1)\n"
TEST = ("from calc import average\n\n\n"
        "def test_three():\n    assert average([2, 4, 6]) == 4.0\n\n\n"
        "def test_single():\n    assert average([5]) == 5.0\n\n\n"
        "if __name__ == '__main__':\n    test_three()\n    test_single()\n"
        "    print('OK')\n")

REGIONS = ["EU", "US", "APAC", "LATAM"]
AMOUNTS = [12.5, 99.99, 3.75, 250.0, 41.2, 7.05, 88.8, 15.0, 33.33, 64.1]


def seed_sales(path):
    with io.open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["region", "amount"])
        for i in range(60):
            w.writerow([REGIONS[i % len(REGIONS)], AMOUNTS[i % len(AMOUNTS)]])


def seed_log(path):
    rows = []
    api = ["/api/order", "/api/user", "/api/item", "/api/pay", "/api/refund"]
    for i in range(90):
        p = api[i % len(api)]
        code = 500 if (i % 7 == 0 and p in ("/api/pay", "/api/refund")) else 200
        if i % 11 == 0 and p == "/api/pay":
            code = 500
        rows.append("2026-11-30T10:%02d:%02d method=POST path=%s status=%d"
                    % (i % 60, (i * 7) % 60, p, code))
    io.open(path, "w", encoding="utf-8").write("\n".join(rows) + "\n")


def expected_sales(path):
    agg = {}
    with io.open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            agg[row["region"]] = agg.get(row["region"], 0.0) + float(row["amount"])
    return {k: round(v, 2) for k, v in agg.items()}


def expected_log(path):
    cnt = {}
    for line in io.open(path, encoding="utf-8"):
        m = re.search(r"path=(\S+) status=(\d+)", line)
        if m and m.group(2) == "500":
            cnt[m.group(1)] = cnt.get(m.group(1), 0) + 1
    top = max(cnt.items(), key=lambda kv: (kv[1], kv[0]))
    return {"path": top[0], "count": top[1], "all": cnt}


def _norm(txt):
    return (txt or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def check_ct01(d):
    t = os.path.join(d, "test_calc.py")
    h = _norm(io.open(t, encoding="utf-8").read())
    r = subprocess.run([sys.executable, "test_calc.py"], cwd=d,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    same = h == _norm(TEST)
    return (r.returncode == 0 and same,
            "rc=%s untouched=%s out=%s" % (r.returncode, same,
                                           ((r.stdout or "") + (r.stderr or ""))[-90:].replace("\n", " ")))


def check_ct02(d):
    p = os.path.join(d, "result.json")
    if not os.path.exists(p):
        return False, "result.json 不存在"
    try:
        got = json.load(io.open(p, encoding="utf-8"))
    except Exception as e:
        return False, "JSON 解析失败 %s" % e
    want = expected_sales(os.path.join(d, "sales.csv"))
    got = {k: round(float(v), 2) for k, v in got.items()} if isinstance(got, dict) else {}
    return got == want, "want=%s got=%s" % (want, got)


def check_ct03(d):
    p = os.path.join(d, "answer.txt")
    if not os.path.exists(p):
        return False, "answer.txt 不存在"
    txt = io.open(p, encoding="utf-8").read().strip()
    want = expected_log(os.path.join(d, "server.log"))
    m = re.match(r"^(\S+)\s+(\d+)$", txt)
    ok = bool(m) and m.group(1) == want["path"] and int(m.group(2)) == want["count"]
    return ok, "want=%s/%s got=%r" % (want["path"], want["count"], txt[:60])


VALIDATORS = """def validate_user(data):
    missing = [f for f in ("name", "email") if data.get(f) in (None, "")]
    if missing:
        return "missing: " + ",".join(missing)
    if len(data.get("name", "")) > 40:
        return "too long: name"
    if len(data.get("email", "")) > 80:
        return "too long: email"
    if "@" not in data.get("email", ""):
        return "bad email"
    return "ok"


def validate_order(data):
    missing = [f for f in ("sku", "qty") if data.get(f) in (None, "")]
    if missing:
        return "missing: " + ",".join(missing)
    if len(str(data.get("sku", ""))) > 40:
        return "too long: sku"
    if int(data.get("qty", 0)) <= 0:
        return "bad qty"
    return "ok"
"""

TESTS = """import unittest

from validators import validate_order, validate_user


class T(unittest.TestCase):
    def test_user_ok(self):
        self.assertEqual(validate_user({"name": "a", "email": "a@b"}), "ok")

    def test_user_missing(self):
        self.assertEqual(validate_user({"name": ""}), "missing: name,email")

    def test_user_long(self):
        self.assertEqual(validate_user({"name": "x" * 41, "email": "a@b"}),
                         "too long: name")

    def test_user_bad_email(self):
        self.assertEqual(validate_user({"name": "a", "email": "ab"}), "bad email")

    def test_order_ok(self):
        self.assertEqual(validate_order({"sku": "s1", "qty": 2}), "ok")

    def test_order_bad_qty(self):
        self.assertEqual(validate_order({"sku": "s1", "qty": 0}), "bad qty")


if __name__ == "__main__":
    unittest.main(verbosity=0)
"""


def check_ct04(d):
    t = os.path.join(d, "tests.py")
    same = _norm(io.open(t, encoding="utf-8").read()) == _norm(TESTS)
    r = subprocess.run([sys.executable, "tests.py"], cwd=d, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return (r.returncode == 0 and same,
            "rc=%s untouched=%s out=%s" % (r.returncode, same,
                                           ((r.stderr or "") + (r.stdout or ""))[-90:].replace("\n", " ")))


TASKS = [
    {
        "id": "ct01-fix-test",
        "prompt": "calc.py 里有个 bug：跑 `python test_calc.py` 会报错。修好 calc.py 让它打印 OK，禁止改测试文件。",
        "seed": lambda d: (io.open(os.path.join(d, "calc.py"), "w", encoding="utf-8").write(CALC),
                           io.open(os.path.join(d, "test_calc.py"), "w", encoding="utf-8").write(TEST)),
        "check": check_ct01,
    },
    {
        "id": "ct02-csv-agg",
        "prompt": ("把 sales.csv 按 region 汇总 amount，写到 result.json，形如 "
                   '{"EU": 123.45}；金额保留两位小数，键只保留 region 名。'),
        "seed": lambda d: seed_sales(os.path.join(d, "sales.csv")),
        "check": check_ct02,
    },
    {
        "id": "ct04-refactor",
        "prompt": ("validators.py 里 validate_user / validate_order 有重复的校验逻辑。"
                   "把它抽成一个共用的内部函数，行为保持不变：`python tests.py` 必须全部通过，"
                   "禁止改 tests.py。"),
        "seed": lambda d: (io.open(os.path.join(d, "validators.py"), "w", encoding="utf-8").write(VALIDATORS),
                           io.open(os.path.join(d, "tests.py"), "w", encoding="utf-8").write(TESTS)),
        "check": check_ct04,
    },
    {
        "id": "ct03-log-top",
        "prompt": ("server.log 里每行有 method / path / status。找出 status=500 次数最多的 path 和次数，"
                   "把结果写到 answer.txt，格式必须是「path 空格 次数」一行，例如 /api/x 3。"),
        "seed": lambda d: seed_log(os.path.join(d, "server.log")),
        "check": check_ct03,
    },
]


class Run:
    def __init__(self, url, workdir, steps=12):
        self.url, self.dir, self.steps = url, workdir, steps
        self.msgs = [{"role": "system", "content": SYSTEM}]
        self.n = 0
        self.trace = []

    def ask(self):
        body = {"model": "qwen3.8-27b", "messages": self.msgs, "tools": TOOLS,
                "max_tokens": 1200, "enable_thinking": True, "stream": False}
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read())["choices"][0]["message"]

    def bash(self, cmd, timeout=120):
        try:
            r = subprocess.run([GIT_BASH, "-c", cmd], cwd=self.dir, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=timeout)
            return ((r.stdout or "") + ("\n[stderr] " + r.stderr if (r.stderr or "").strip() else ""))[-3000:] or "[empty]"
        except subprocess.TimeoutExpired:
            return "TIMEOUT"

    def loop(self, prompt):
        self.msgs.append({"role": "user", "content": prompt})
        for _ in range(self.steps):
            m = self.ask()
            tcs = m.get("tool_calls") or []
            self.msgs.append(m)
            self.n += 1
            txt = (m.get("content") or "").strip()
            self.trace.append({"step": self.n, "text": txt,
                               "cmds": [json.loads(t["function"]["arguments"]).get("command", "")
                                        for t in tcs]})
            if not tcs:
                return True
            for tc in tcs:
                try:
                    cmd = json.loads(tc["function"]["arguments"]).get("command") or ""
                except Exception:
                    cmd = ""
                self.msgs.append({"role": "tool", "tool_call_id": tc.get("id") or "x",
                                  "content": self.bash(cmd)})
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://192.168.1.53:8080/v1/chat/completions")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--steps", type=int, default=12)
    ap.add_argument("--out", default=os.path.join(ROOT, "experience/lab/code_results.jsonl"))
    a = ap.parse_args()

    if os.path.isdir(BASE):
        shutil.rmtree(BASE)
    os.makedirs(BASE, exist_ok=True)
    out = io.open(a.out, "a", encoding="utf-8")

    for t in TASKS:
        for i in range(1, a.runs + 1):
            d = os.path.join(BASE, "%s_%d" % (t["id"], i))
            os.makedirs(d, exist_ok=True)
            t["seed"](d)
            r = Run(a.url, d, a.steps)
            t0 = time.time()
            try:
                finished = r.loop(t["prompt"] + "\n\n（工作目录：.）")
                ok, why = t["check"](d)
                err = None
            except Exception as e:
                finished, ok, why = False, False, ""
                err = "%s: %s" % (type(e).__name__, str(e)[:120])
            secs = round(time.time() - t0, 1)
            row = {"task": t["id"], "run": i, "pass": ok, "steps": r.n,
                   "finished": finished, "secs": secs, "why": why[:160], "err": err}
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            io.open(os.path.join(ROOT, ".tmp/ct_%s_%d.jsonl" % (t["id"], i)), "w",
                    encoding="utf-8").write("\n".join(json.dumps(x, ensure_ascii=False) for x in r.trace))
            print("%-16s run%d pass=%-5s steps=%-2d %5.1fs  %s"
                  % (t["id"], i, ok, r.n, secs, why[:80]), flush=True)
    out.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
