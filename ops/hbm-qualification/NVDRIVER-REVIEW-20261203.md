# nvdriver 对双 V100 生产推理的适用性核查

核查日期：2026-12-03。结论：暂不替换生产驱动。26% 有显存微基准依据，但现有证据不能支持 Coder390 / Strata 整体推理加速 26%。本轮仅下载、阅读源码和公开报告，没有安装 nvdriver 或改动生产主机。

## 固定版本与方法

- 仓库：https://github.com/QuixiAI/nvdriver
- 本次审查 HEAD：`d7c1f1728abcd8b3f5a6ca471e1f692ee47d1438`。
- 查询到 v0.2.0 标签指向 `37d716a55977dad451adc68912376f4806870ced`。本报告是上述 HEAD 的源码核查，不是对发布版逐项复测。
- 本地审查副本：项目 `.tmp/nvdriver-review-20261203/`，未将第三方全量源码加入生产项目 Git。
- 区分项目作者基准、第三方现场报告、本机此前实测。没有在本机运行 nvdriver，因此不宣称其在本机的具体收益或失败概率。

## 26% 究竟指什么

项目详细性能表在同一块 V100-SXM2-32GB 的 VFIO 虚拟机中，对比官方 580.178.04 与 nvdriver 解锁配置。后者标注 GPC 1425 MHz、HBM 1107 MHz；官方 HBM 877.5 MHz。

| 项目公布的测试 | 官方 | nvdriver 解锁配置 | 变化 |
|---|---:|---:|---:|
| STREAM Triad | 821.85 GB/s | 1040.75 GB/s | +26.6% |
| HBM D2D Copy | 819.01 GB/s | 1018.28 GB/s | +24.3% |
| FP16 GEMM | 97.69 TFLOPS | 106.82 TFLOPS | +9.3% |
| llama.cpp pp512 | 31067 tok/s | 35162 tok/s | +13.2% |
| llama.cpp tg128，135M | 516.84 tok/s | 498.70 tok/s | -3.5% |

HBM 频率本身增加 `1107 / 877.5 - 1 = 26.15%`。同表 nvdriver 在原 HBM 频率时 STREAM 为 831.78 GB/s，仅比官方高约 1.2%。这支持大部分 STREAM 收益来自显存提频，不能把全部收益归为驱动实现效率，也不能将带宽百分比直接换算成请求耗时收益。

`tools/perf_bench.py:47` 默认模型是 SmolLM2-135M-Instruct-Q4_K_M，可以用环境变量覆盖；详细表明确标注生成测试为 135M。这与本机 27B、双卡 TP、长上下文的运行条件不同。

源码快照中找到基准脚本和汇总日志，但未找到日志提及的 `perf-stock-580.json` 文件；本轮未独立复现作者数据。NVLink 性能表存在数值和百分比不一致，不据此推断本机 NV6 链路收益。

来源：[详细性能表](https://github.com/QuixiAI/nvdriver/blob/d7c1f1728abcd8b3f5a6ca471e1f692ee47d1438/docs/PARITY_AND_UNLOCKS.md)、[基准脚本](https://github.com/QuixiAI/nvdriver/blob/d7c1f1728abcd8b3f5a6ca471e1f692ee47d1438/tools/perf_bench.py)。

## 当前源码与宣传配置存在关键差异

`src/nvidia/kernel/pmu_bringup.rs:2577` 在没有成功提高电压时，将请求的 GPC NDIV 封顶为 172，即 1290 MHz。默认 `v100_p0_volt_uv=0` 不尝试电压提升，因而会进入该限制。不能把文档中 1425 MHz 的结果当作当前默认配置的保证。

本机官方驱动此前观测核心 1440–1530 MHz。1290 MHz 相对这两个频率分别低约 10.4% 和 15.7%，可能抵消显存提频收益；实际影响依赖算子和负载，不能仅凭时钟推算总速度。

[Issue #367](https://github.com/QuixiAI/nvdriver/issues/367) 于 2026-12-03 提交：混合四卡 V100 主机上，HBM 带宽约增加 26%，但核心被限制为 1290 MHz，prefill 比官方慢约 8.5%–9.6%，固定长度 decode 无差异。这是其他主机的报告，不能直接断言本机也慢 9%。

[项目收录的 SXM2 现场报告](https://github.com/QuixiAI/nvdriver/blob/d7c1f1728abcd8b3f5a6ca471e1f692ee47d1438/docs/FIELD-REPORT-v100-sxm2.md) 测试了 251B 级 MoE、256k 上下文；控制驻留/分页策略后，驱动间差异约在噪声范围，并未展示 26% 整体推理提升。报告早期的 PMU 根因解释已有后续纠正，本报告仅采用其观测数据。

[Issue #353](https://github.com/QuixiAI/nvdriver/issues/353) 记录另一台双 PCIe V100 主机在实验 VOLT 命令上发生 PMU halt / Xid 62，重新绑定官方驱动也未恢复，需冷启动。因此不能用“开电压参数解除封顶”作为本机生产优化方案。

[封顶源码](https://github.com/QuixiAI/nvdriver/blob/d7c1f1728abcd8b3f5a6ca471e1f692ee47d1438/src/nvidia/kernel/pmu_bringup.rs#L2577)。

## 安装和回滚代价

这是一套替换内核驱动的实现，不是官方驱动的带宽开关。审查的 `install.sh` 默认卸载官方模块，安装 nvdriver 模块、固件，写 modprobe 黑名单、udev 规则，配置设备节点服务及绑定；检测到 Volta 时还会尝试安装单独的 volta-forever 组件，可通过参数跳过。

因此 Git 和模型配置备份不足以完整回滚。未来若安排独立测试，应固定源码与依赖，保留可启动的官方驱动/内核，记录 modprobe、模块、固件、服务和设备挂载状态，并准备冷启动。现阶段不执行安装脚本。

[安装脚本](https://github.com/QuixiAI/nvdriver/blob/d7c1f1728abcd8b3f5a6ca471e1f692ee47d1438/install.sh)。

## 对本机的决定

继续保留官方 580.178.04 与原频。nvdriver 未部署，也没有证据证明它能提高模型回答质量。

此前 FBR 路径只测试到 972 MHz，是另一种实验，不能充当 nvdriver 实测：短 decode 约 +7.5%，34k 输入完整请求耗时中位数只减少约 0.7%，随后已回原频。本机 1107 MHz 的稳定性和推理收益仍未知。

此前 NVIDIA nvbandwidth 原频实测单卡 read 为 885.75 / 886.35 GB/s；早期自定义 Triad 的约 575 GB/s 是该内核有效吞吐，并非显卡峰值上限。原始记录与回滚证据见同目录 `RESULTS-20261203.md`、`nvbandwidth-stock-20261203.txt`。

只有在默认核心限制/电压路径有可信修复，并且出现与本机双卡 TP、实际模型和长上下文相近的稳定性证据后，才值得重新评估维护窗口中的驱动 A/B 测试；不能按宣传数字直接替换生产驱动。
