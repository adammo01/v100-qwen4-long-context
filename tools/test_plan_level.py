#!/usr/bin/env python3
"""plan_level 分支单测。决策表最容易在边界出错，逐条钉死。"""
import sys

sys.path.insert(0, "/tmp/lgtest")
import loopguard as lg  # noqa: E402


class A:
    upstream = "http://127.0.0.1:8082"
    think_level = "auto"
    gate_url = ""
    gate_mode = "off"
    gate_timeout = 3


lg.ARGS = A()

CASES = [
    # (说明, 入参, 期望档位, 期望 why 里含的字)
    ("Agent开局(有工具无调用)", dict(has_tools=True, first_step=True, new_fail=False,
                                fam_stuck=False, deep=None, score=0, ptok=30000,
                                high_streak=0, user_len=50), "low", "开局"),
    ("Agent执行步(短user)", dict(has_tools=True, first_step=False, new_fail=False,
                             fam_stuck=False, deep=None, score=0, ptok=30000,
                             high_streak=0, user_len=6), "micro", "执行步"),
    # 关键边界：ptok 超 32K 时 micro 要 prefill 两遍，比 low 还贵，必须走 low
    ("Agent执行步(117K长prompt)", dict(has_tools=True, first_step=False, new_fail=False,
                                  fam_stuck=False, deep=None, score=0, ptok=100000,
                                  high_streak=0, user_len=6), "low", "两段式不划算"),
    ("Agent新需求(长user)", dict(has_tools=True, first_step=False, new_fail=False,
                             fam_stuck=False, deep=None, score=0, ptok=30000,
                             high_streak=0, user_len=800), "low", "新需求"),
    ("受阻-新失败", dict(has_tools=True, first_step=False, new_fail=True,
                     fam_stuck=False, deep=None, score=2, ptok=30000,
                     high_streak=0, user_len=6), "high", "受阻"),
    ("受阻-同族卡死", dict(has_tools=True, first_step=False, new_fail=False,
                      fam_stuck=True, deep=None, score=2, ptok=30000,
                      high_streak=0, user_len=6), "high", "受阻"),
    ("受阻但已压制(streak满)", dict(has_tools=True, first_step=False, new_fail=True,
                             fam_stuck=False, deep=None, score=2, ptok=30000,
                             high_streak=2, user_len=6), "micro", ""),
    ("纯对话 deep高", dict(has_tools=False, first_step=True, new_fail=False,
                       fam_stuck=False, deep=0.92, score=0, ptok=500,
                       high_streak=0, user_len=20), "low", "deep"),
    ("纯对话 deep灰区-短", dict(has_tools=False, first_step=True, new_fail=False,
                           fam_stuck=False, deep=0.45, score=0, ptok=500,
                           high_streak=0, user_len=20), "micro", "deep"),
    ("纯对话 deep灰区-长", dict(has_tools=False, first_step=True, new_fail=False,
                           fam_stuck=False, deep=0.45, score=0, ptok=60000,
                           high_streak=0, user_len=20), "off", "长prompt"),
    ("纯对话 deep低", dict(has_tools=False, first_step=True, new_fail=False,
                        fam_stuck=False, deep=0.10, score=0, ptok=500,
                        high_streak=0, user_len=5), "off", "deep"),
    ("纯对话 规则分高-长", dict(has_tools=False, first_step=True, new_fail=False,
                          fam_stuck=False, deep=None, score=3, ptok=60000,
                          high_streak=0, user_len=200), "low", "rule"),
    ("纯对话 规则分高-短", dict(has_tools=False, first_step=True, new_fail=False,
                          fam_stuck=False, deep=None, score=3, ptok=500,
                          high_streak=0, user_len=200), "micro", "rule"),
    ("纯对话 全无信号", dict(has_tools=False, first_step=True, new_fail=False,
                        fam_stuck=False, deep=None, score=0, ptok=500,
                        high_streak=0, user_len=5), "off", "rule"),
]

fail = 0
for name, kw, want, kw_why in CASES:
    got, why = lg.plan_level(**kw)
    ok = (got == want) and (kw_why in why)
    if not ok:
        fail += 1
    print("%-24s %-6s 期望=%-6s 实际=%-6s  %s  %s"
          % (name, "PASS" if ok else "FAIL", want, got,
             why, "" if ok else "  <-- why 应含 '%s'" % kw_why))

print("\n%d/%d 通过" % (len(CASES) - fail, len(CASES)))

# 补充：guard_output_budget 分级
print("\n--- guard_output_budget 分级 ---")
for lv, mt, want in (("low", 300, 2500), ("high", 300, 4000),
                     ("high", 5000, 5000), ("low", None, None)):
    b = {} if mt is None else {"max_tokens": mt}
    lg.guard_output_budget(b, lv)
    got = b.get("max_tokens")
    print("level=%-5s mt=%-6s -> %-6s 期望=%-6s %s"
          % (lv, mt, got, want, "PASS" if got == want else "FAIL"))

sys.exit(1 if fail else 0)
