# nvdriver 评估报告（存档）

- **评估日期**：2026-12-03
- **评估对象**：[QuixiAI/nvdriver](https://github.com/QuixiAI/nvdriver)
- **评估机**：`192.168.1.53`（双 Tesla V100-SXM2-32GB，256 GiB）
- **结论**：**不采用**。改为采用 FBR-ROM `v100-unlock` 路线（保留官方驱动，只改 HBM2 时钟）。
- **状态**：已在本机完成构建与离线/空载验证；**未做真 GPU 加载测试，未替换生产驱动**（主动放弃，见文末）。

---

## 1. 项目是什么

用 Rust `#![no_std]` 从零实现的 NVIDIA Linux 内核驱动，声称是官方闭源驱动的 drop-in 替代品。

| 项 | 值 |
|---|---|
| 仓库 | QuixiAI/nvdriver |
| 语言 | Rust（`#![no_std]`，静态链入最小 C shim） |
| 协议 | MIT |
| 建仓 | 2026-11-27 |
| 评估时 stars / forks | 5,704 / 735 |
| 发布 | v0.1.0 / v0.2.0（评估时 master `e15765d`） |
| 核心贡献者 | 6 人（含组织 QuixiAI） |
| 开发方式 | AI 辅助（Claude Code / Codex / Cursor / Gemini CLI） |
| 覆盖架构 | Maxwell → Rubin（含 GSP-RM 与 pre-GSP 双路径） |
| 评估时真机验证 | 仅 8× V100-SXM2-32GB（作者自建平台） |

## 2. 核心宣传点 vs 实测

README 宣传 **Tesla V100 显存带宽 +26.2%**（877.5 → 1107 MHz，1041.7 GB/s）。

**带宽数字属实**，但**对 LLM serving 是净负收益**。

### 决定性证据：issue #367

作者仓库内 issue（2026-12-03 02:21 提交，早于本次评估数小时）实测：

> 4× V100 主机上 `nvidia_rs` 在 LLM prefill 上**比官方驱动慢 9%**，尽管 HBM2 带宽 +26%。

| 指标 | stock 580.178.04 | nvdriver @877 | nvdriver @1107 |
|---|---|---|---|
| HBM 带宽 (GPU0 SXM2) | 821.5 GB/s | 820.0 | 1034.4 |
| prefill 4K (tok/s) | 839 | 742 | 768（**-8.5%**）|
| decode 512 tok | 57.5 | — | 57.5（无差异）|

**根因**：`src/nvidia/kernel/pmu_bringup.rs:2577`
```rust
let target_gpc = if req_gpc > 172 && !volt_raised { 172 } else { req_gpc };
```
`172` = 1290 MHz。官方驱动在重负载下能到 1530 MHz，nvdriver 默认只有 1290 → **SM 降频 19%**，把带宽收益吃光。

### 172 封顶的真实原因（不是硬件限制）

`docs/PARITY_AND_UNLOCKS.md:108`：
> 8 张卡中有 2 张在 **1425 MHz + boot 电压（~0.83V）** 下触发 `SM_HWW_GLOBAL_ESR (0x419e84) = 0x1c01`；降到 1290 MHz 使 8/8 全稳定。

`reports/perf-optimization-log.md:181`（更细）：
> `NV_THERM_VID0_PWM_PRIV_LEVEL_MASK` (`0x20324`) = `0x0000008f`，写需 **bit 7 = Level 3 HS-only**。
> CPU Level-0 与 PMU SEQ Level-2 写 `0x20344` 均被拒。

即：**1425 MHz 需要 0.95V，升压权限要 Priv Level 3，而 L3 走 PMU Sequencer** → issue #353 PMU halt（Xid 62 / EXCI 0x11 / PC 0x560），需**冷断电**才能恢复。

**关键反证（同文件 :48）**：
> stock `580.178.04` 自己在重 GEMM 下也只 sustain **1342.5 MHz**。

本机 stock 实测 SM = **1440 MHz**。所以换到 nvdriver 的 1290 是**往下走**，不是往上走。

### 作者自己试过并放弃的路径（证明这是硬约束）

`reports/perf-optimization-log.md` R1-02：
| NDIV | 频率 | 结果 |
|---|---|---|
| 190 | 1425 MHz | **passed**（duty 83，FP16 106.80 TFLOPS，clean unload）|
| 194 | 1455 MHz | **TIMED OUT**（`gr_st=0x200021`）|
| 200 | 1500 MHz | **TIMED OUT** |
| 204 | 1530 MHz | **TIMED OUT** |

→ **1425 MHz 是该驱动的天花板**，且只对金标卡安全。

## 3. 本机验证结果

### 构建：成功

```
# Rust 1.100.0 + x86_64-unknown-none
make modules  →  MAKE_EXIT=0
```

产物：`nvidia_rs.ko` (9.4 MB)、`nvidia_rs_modeset.ko`、`nvidia_rs_drm.ko`、`nvidia_rs_peermem.ko`

**内核卫生检查 18/18 全过**（`tools/check_kernel_module.py`）：
`largest_stack: 1016`（< 1024 上限）、0 GOT relocations、0 SIMD/x87、0 Rust unwind sections、0 naked-ret、0 bare-indirect、endbr64 覆盖全部 data relocation target。

模块参数齐备：`v100_hbm_ndiv`、`v100_p0_gpc_ndiv`、`v100_p0_volt_uv`、`dyn_bar1_p2p`、`unlock_ada_tensor`、`unpriv_profiling`、`disable_ecc`、`gsp_abi` 等。

### 离线验证门：32 PASS / 3 FAIL / 1191 tests passed 0 failed

FAIL 三项：`guest` / `guest_iommu` / `result_gate`，**同源**：
QEMU EDU 合成设备上 `rmapi_test` 第 318 行
`make(fd, client, hsub, 0, 0x9096, NULL) == 0x56` 实际返回 EINVAL(22) 而非 0x56 → **错误码语义差异，非崩溃**。

**全程未修改一行 nvdriver 源码**（`git status` 仅 reports/ 产物变化）→ 是仓库当前 commit 的既有状态。

### 空载 live 测试：passed = true

`tools/run_live_control.py`：
- `insmod nvidia_rs.ko pci_target=`（**空，不绑定任何 GPU**）
- 144 项检查全过（DMA roundtrip / ROM FW 947 checks / thread state / nano timer / fault word / MSI+INTx 双 IRQ 模式）
- `rmmod` 干净卸载，`module_unloaded: true`
- **`pci_before == pci_after`**：两张 V100 全程绑定在 `nvidia` 驱动上，生产零影响

### 未做（主动放弃）

**真 GPU VFIO 隔离测试**（`tools/vm/run_vfio_guest.py --bdf ... --driver rust`，目标 77/77 CUDA Parity Suite）。

放弃理由：
1. 需要停 ninfer 并从宿主解绑 GPU（`run_vfio_guest.py:172-218` 会拒绝解绑有活跃客户端的 GPU）→ 约 10 分钟生产窗口
2. 收益价值已下降：FBR 路线已拿到 +12.2% decode 且零风险，nvdriver 即使测试通过也换不来更好结果
3. 风险不对称：#353 的 PMU halt 需冷断电恢复；#76 的 live reclock 会导致 GPU 挂死且需重启
4. 结论已足够：#367 是作者自己仓库的实测数据，比我本机 10 分钟测试更有说服力

## 4. 与最终采用的 FBR 路线对比

| 维度 | nvdriver | FBR `v100-unlock`（采用）|
|---|---|---|
| 驱动 | 整个替换（内核态重写 RMAPI/UVM）| **不动** |
| SM 核心频率 | 改（1290 / 1425 MHz）| **不动**（1440 保持）|
| 电压 | 改（VID0_PWM + Level-3 升压）| **不动** |
| 干预面 | 整卡重新标定 | **1 个寄存器**（HBMPLL coeff `0x98BC98`）|
| VBIOS / InfoROM | 换驱动栈 | **不动**，重启即还原 |
| HBM2 目标 | 1107 MHz（作者未验证的 PCIe 档）| **1053 MHz**（V100S 出厂规格，实测零 ECC）|
| 回滚 | 换回驱动 + 可能冷断电 | `restore` **秒级** |
| 本机产出 | 无（未上生产）| **decode +12.2%，prefill +2.2%，带宽 +19.5%** |

## 5. 如果将来要重新评估

**触发条件**（满足任一再评估）：
1. issue #353 的 PMU halt 被修复（`PMU halt` 标签关闭），且能验证 Level-3 升压路径
2. issue #367 的实测被更新（作者用 VOLT 路径达到 1425+ MHz 后重跑 A/B）
3. nvdriver 提供 **不需要换驱动** 的 HBM2-only 解法（本质就是 FBR 路线）
4. 本机需要 > 1053 MHz 的显存频率（实测 1107 会产生 double-bit ECC，需先解决）

**必须做的前置**：
- VFIO 隔离环境（KVM + nested VT-d + IOMMU group 独占）。本机已具备：`/dev/kvm` 可用、nested=Y、两卡独占 group 29/30、32 个 IOMMU group
- 先补 `qemu-system-x86_64` + `usermod -aG kvm ubuntu`（本次已装）
- 停 ninfer + 解绑 GPU 的生产窗口
- 备份当前 580.178.04 用户态库与 `/usr/src/nvidia-580.178.04` 固件包

**已就绪的资产**（服务器 `192.168.1.53`）：
- 源码：`~/nvdriver/`（master `e15765d`）
- 构建产物：`~/nvdriver/kernel-open/*.ko`
- 已构建 initramfs：`~/nvdriver/target/vm/initramfs.cpio.gz`
- 已构建 vmlinuz：`~/nvdriver/target/vm/vmlinuz`
- 工具链：rustup 1.100.0 + `x86_64-unknown-none` target + rustfmt + clippy
- 固件包：`/usr/src/nvidia-580.178.04`、`/usr/src/nvidia-srv-580.178.04`

---

## 6. 一句话结论

nvdriver 是个有价值的公开工程（证明了 NVIDIA 在驱动层人为锁了 V100 的 HBM2 能力），但**它的实现路径要付出换驱动 + SM 降频的代价**；同样的目标（+20% 显存带宽）用 FBR 路线可以**零驱动改动**达成，且实测收益更大（decode +12.2% vs nvdriver 官方实测 -9%）。

**保留 nvdriver 作为技术储备**，条件是 #353 的 PMU halt 被修复。

---

## 附：本次评估的工具链安装记录（服务器）

| 项 | 值 |
|---|---|
| rustup | 1.100.0（`--profile minimal`，后补 rustfmt + clippy）|
| target | `x86_64-unknown-none` |
| QEMU | 8.2.2（`qemu-system-x86_64`，原未安装）|
| 内核头 | 6.8.0-151-generic（`/lib/modules/6.8.0-151-generic/build`）|
| 用户组 | ubuntu 已加入 `kvm` |
| root 通道 | `~/bin/sudo_do.py`（避免在命令行传密码）|

**踩坑**：`tools/validate_all.sh` 内用 `sudo -n` → 非交互 ssh 下拿不到密码；
用 `~/bin/sudo_do.py` 包整条命令时，root 的 `PATH`/`CARGO_HOME`/`RUSTUP_HOME` 必须显式传，
否则报 `cargo: not found`，伪装成几十个 FAIL。
