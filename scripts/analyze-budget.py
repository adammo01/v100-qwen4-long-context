# -*- coding: utf-8 -*-
"""C 步：专家显存预算与差距归因（纯计算，不跑模型）"""

line = "=" * 62

print(line)
print("A. 资产事实（已实测）")
print(line)
GGUF_GB = 98421788672 / 1e9
print("  GGUF 文件            : %.2f GB (91.66 GiB)" % GGUF_GB)
print("  总参数张量           : 1224")
print("  PLE n-gram 表        : 26.8 GiB (IQ4_NL, 320001536 rows) -> 进 pinned RAM")
print("  路由专家 gate/up     : IQ4_XS  (96 个张量 = 48层 x 2)")
print("  路由专家 down        : IQ4_NL 42 + Q5_1 6 (共48层)")
print()

print(line)
print("B. 显存预算（两张 32GB V100 = 64 GiB 名义）")
print(line)
KV_GIB = 4.5      # --kv-resident 16384 下 attention 窗口 + session
BUF_GIB = 2.5     # 每卡 buffers / draft state / prompt 缓冲
DENSE_GIB = 4.8   # 每卡一份 dense 副本（MULTI_GPU.md: every card holds a copy）
for label, per_card in [("KV+session", KV_GIB),
                        ("buffers/draft", BUF_GIB),
                        ("dense 副本", DENSE_GIB)]:
    print("  每卡 %-14s: %5.2f GiB" % (label, per_card))
overhead = (KV_GIB + BUF_GIB + DENSE_GIB) * 2
print("  -- 开销合计         : %.2f GiB" % overhead)
print("  可用于专家           : %.2f GiB" % (64 - overhead))
print()

print(line)
print("C. 各量化档能否 100% 驻留（关键判定）")
print(line)
# (档位, 专家GiB, 单卡V100实测tok/s, 质量top1%)
quants = [
    ("Q2_0",    34.0, 76.4, 80.6),
    ("IQ2_XS",  35.5, 71.2, None),
    ("IQ3_XXS", 43.0, 62.0, 84.5),
    ("IQ3_S",   50.0, 75.0, 87.7),
    ("IQ4_XS",  55.4, 26.3, 88.9),
]
header = "  %-9s %8s %10s %14s %10s" % ("档位", "专家GiB", "双卡容纳", "单卡V100实测", "质量top1")
print(header)
for name, exp, spd, top1 in quants:
    fit = "是" if exp <= 55.0 else "否"
    q = "%.1f%%" % top1 if top1 else "n/a"
    print("  %-9s %8.1f %10s %14.1f %10s" % (name, exp, fit, spd, q))
print()
print("  注: 单卡实测出自 bench/results/2026-10-05-community-v100-sxm2")
print("      (V100-SXM2-32GB, Threadripper 2990WX 无 AVX-512, 32K 上下文)")
print()

print(line)
print("D. 我们 vs 视频 vs 社区基准（归因）")
print(line)
rows = [
    ("视频作者 IQ3_S 中位",      "172.0", "中位",      "100%驻留, 无NVLink"),
    ("视频作者 IQ3_S 峰值",      "190.3", "峰值",      "他自述最乐观值"),
    ("视频作者 日常体感",        "78~93", "他自述",    "开思考, 真实体验"),
    ("我们 IQ4_XS 双卡",         "63.9",  "实测",      "84%驻留, PCIe x8"),
    ("社区单卡 V100 IQ4_XS",     "26.3",  "实测",      "单卡"),
    ("社区单卡 V100 IQ2_XS",     "71.2",  "实测",      "单卡 2.25bit"),
    ("社区单卡 V100 Q2_0",       "76.4",  "实测",      "单卡 2bit"),
    ("双卡 P100 IQ3_S",          "31.2",  "实测",      "16GB卡 128K ctx"),
    ("双卡 P40 IQ3_S",           "35.0",  "实测",      "24GB卡 131K ctx"),
]
print("  %-26s %7s %9s  %s" % ("配置", "tok/s", "口径", "备注"))
for a, b, c, d in rows:
    print("  %-26s %7s %9s  %s" % (a, b, c, d))
print()

print(line)
print("E. 差距归因（我们 63.9 -> 视频 172 中位）")
print(line)
items = [
    ("专家档位", "IQ4_XS 55.4GiB 装不下", "IQ3_S 50GiB 100%驻留",
     "84% -> 100% 驻留，消除 PCIe 回读", "+15~25%"),
    ("PCIe 宽度", "x8 (6.2 GB/s)", "未记录（可能 x16 = 13.1 GB/s）",
     "prefill 3.8x 差距的主要来源", "prefill 显著"),
    ("V100 专用开关", "仅开 1/6", "作者调优过 20+ 参数",
     "WMMA+10%, GDN+6~9%, Q8GATHER+11%", "+10~25%"),
    ("spec 窗口", "spec 3", "未知", "他 98.6% 接受率", "未知"),
    ("CPU 内存带宽", "19.8 GB/s (E5-2698B v3)", "未记录",
     "官方基准机 EPYC 7452 = 106 GB/s", "硬约束"),
]
print("  %-14s %-26s %-26s %-32s %s" % ("维度", "我们", "视频作者", "影响", "量级"))
for a, b, c, d, e in items:
    print("  %-14s %-26s %-26s %-32s %s" % (a, b, c, d, e))