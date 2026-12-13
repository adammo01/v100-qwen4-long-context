# V100-S23 · 机器交接文档

## 当前覆盖说明（2026-12-06）

最新视觉策略优先：按用户1080p～2K截图需求，取消旧512级缩图，原图只补白到32网格，不重采样；每图上限4194304像素、最长边4096，全对话33554432像素/最多32张历史。允许2条带图请求并发（GPU编码batch1）；全局准入589824 tokens，每带图请求额外预留131072。超规格明确拒绝；原4图/缩图/单带图说明属于历史。详见`ops/qwen4-long-context/NATIVE-VISION.md`，新日志`engine-native-vision.log`。

8770监控新增“GPU功耗上限”设置，可输入每卡150–300W整数统一应用两卡，默认勾选重启后保持；仅局域网直连可修改，公网隧道只读。当前运行及开机值均220W。最新开机脚本通过root拥有的`/usr/local/sbin/v100-power-limit.py --restore`读取`/etc/v100-power-limit-watts`，代替此前硬编码220W。实测临时215W→恢复并保存220W、页面按钮、越界与来源拒绝通过；未重启推理服务。源码、备份路径和回滚见`ops/monitor-power-ui/README.md`，此说明优先于下文旧开机脚本描述。

后续增加准入保护：启动脚本默认启用 `admission_guard.AdmissionGuard`，单 API 进程，输入+最大输出超过524288返回400；同时接收最多4条，合计保守预留655360 tokens，超出返回429。未指定输出默认4096。**共享前缀不打折，四路共享512K会被提前拒绝**；仍可双路256K或单路512K加短请求。当前开放已计费文本及图片入口：每条最多4图，自动缩到每图最多262144像素，同时仅1条带图请求，带图额外预留32768 token余量，文本可并发；详见 `ops/qwen4-long-context/ADMISSION.md`。视觉前脚本备份 `~/serve_vllm_tp2.sh.bak-before-vision-20261206`、任务目录 `admission_guard.before-vision.py`；两者同时恢复才能回退文本准入版。此前512K验收是引擎能力历史结果，不代表新准入会全部放行。

当前主用为 **Qwen4-35B-A3B-NVFP4 / 1Cat-vLLM 1.6.0+cu128 / TP2 / MTP4 / 524288总上下文 / 4调度槽**，API在 **8084**。启动入口 `~/serve_vllm_tp2.sh`，`--check`仅检查参数；运行会话为tmux `vllm`。

默认GMU0.78、batch4096、多请求长prefill上限2048；包内有QSA运行时资源预热hook，启动在KV预算分析前计入其开销。已测双路独立256K、四路共享前缀512K及混合长短请求，独立满512K建议单路。HBM1053MHz保持；2026-12-06按用户要求将两卡功耗上限从185W调至220W，已回读确认，并写入现有`/usr/local/sbin/nvidia-after-network.sh`开机脚本。原脚本备份同路径`.bak-before-220w-20261206`；回滚见`ops/qwen4-long-context/POWER-220W.md`。此前性能验收是在185W下完成，未宣称220W的速度收益。

服务器验收与回滚：`/home/ubuntu/qwen4-longctx-qualification-20261205/RESULTS-20261206.md`、`RUNTIME-FIX.md`；本地同文档在 `ops/qwen4-long-context/`。原脚本为 `~/serve_vllm_tp2.sh.bak-longctx-20261206`，原worker在任务目录 `runtime-patch/`，本轮没有替换GPU驱动。

下文ninfer/Strata当前态描述属于早期记录。启动其他GPU引擎前先核对8084请求队列和显存；本轮保留tmux方式，未新增自动启动模型的systemd服务。

> **本机专属**。上一版误用了同批次 `V100-S08` 的文档（16G×2 / PHB / 无 NVLink / MAC 尾 47），
> 五处指纹全不符，已整体替换。若在其他机器上看到内容雷同但机号不同的本文，以机内
> `/etc/v100-machine-id` 为准。
>
> 最后更新：2026-12-06 · 当前运行态见本页顶部；§8保留早期变更依据

---

## 0. 一句话

机队 **V100-S23**：hostname `v100-s23` · 有线 MAC `00:e0:4c:9b:62:3e` · 接口 `enp5s0` ·
双 V100-SXM2-**32G**（合计 64G）+ **NVLink** · 系统盘 KIOXIA KXG60ZNV256G SN `11FA38KXKB33` ·
服务端口 **8080**。

**主用引擎是 ninfer v0.2.2**（QUASAR NVFP4 / Qwen3.8-27B，双卡 TP2），
2026-11-26 装入并实测通过；**Strata + IQ4 512K 作为备用**保留在盘上。
IQ3 模型已按要求删除。

| 形态 | 模型 | 上下文 | 鉴权 | 单路速度 | 备注 |
|---|---|---|---|---|---|
| **ninfer**（主用） | `qwen3.8-27b` QUASAR NVFP4 | 180,000（native） | ⚠️ **默认无** | **93.7 tok/s** | 加载 13.7s，占 16.9G/卡，2 槽并发 152.6 tok/s |
| Strata（备用） | `unsloth-ud-iq4_xs` | 524,288（yarn factor 2） | `strata-v100-local` | 53.0 tok/s | 串行；加载 60s，占 31.5G/卡 |

两者**共用 8080，互斥**，同一时刻只能起一个。

---

## 1. 找机 / 登录

- 路由器按 MAC `00:e0:4c:9b:62:3e` 或 hostname `v100-s23` 找机。**IP 不要写死**（DHCP）。
- SSH 用户 `ubuntu`；密码见出厂交付报告 §5（`/etc/v100-machine-id` 与
  `/home/ubuntu/MACHINE_ID.md` 可自证机号）。
- 管理机公钥已装入 `~/.ssh/authorized_keys`（2026-11-26 追加，原有条目未删）。
- `root` 不能直接 SSH 登录（`PermitRootLogin` 非 yes）；需要 root 权限时用 `sudo`
  （同一密码）。**不要试图用 root 直连排障**。

```bash
ssh ubuntu@<IP>
cat /etc/v100-machine-id          # V100-S23
hostname                          # v100-s23
```

## 2. 硬件指纹（核对用）

| 项 | 值 |
|----|-----|
| 机队编号 | **V100-S23** |
| hostname | `v100-s23` |
| 有线 MAC / 接口 | `00:e0:4c:9b:62:3e` / `enp5s0`（netplan `00-dhcp-ship.yaml` 按 MAC match + dhcp4） |
| 系统盘 | KIOXIA KXG60ZNV256G · SN `11FA38KXKB33` · 238.5G |
| GPU0 | Tesla V100-SXM2-**32GB** · SN `0561119006244` · UUID `GPU-74172634-b099-10e4-d5c9-7c46a206d68d` |
| GPU1 | Tesla V100-SXM2-**32GB** · SN `1321520051138` · UUID `GPU-111c4090-71d1-d87f-0907-8e6578c46c5c` |
| 拓扑 | **NV6（有 NVLink）** —— 与 S08 的 PHB 不同，勿混 |
| PCIe | 当前 ×8 / ×8（max ×16，转接板形态，属正常） |
| 驱动 | 580.178.04 · `nvidia-*` 10 包已 apt-mark hold |
| 内存 / CPU | 128G（125 GiB 可见）/ Xeon E5-2698B v3 · 32 线程 |
| OS | Ubuntu 24.04.5 LTS Server · 内核 6.8.0-147 |

```bash
lsblk -dn -o SERIAL | grep 11FA38KXKB33
nvidia-smi --query-gpu=index,serial,pcie.link.width.current,pcie.link.width.max --format=csv
nvidia-smi topo -m                # 预期 NV6
apt-mark showhold | grep nvidia | head
```

## 3. 推理形态

### 3.0 主用：ninfer v0.2.2 + Coder390 NVFP4 W4A4（2026-11-26 19:33 现状）

```bash
systemctl status ninfer-serve                     # 状态（systemd 托管 + 开机自启）
systemctl restart ninfer-serve                    # 重启
~/ninfer/serve.sh <model.ninfer>                  # 切模型（停旧→等显存归零→tmux 起新→等 health）
```

- 安装目录 `/home/ubuntu/ninfer/ninfer-0.2.2-linux-x86_64-sm70-cuda12.8/`
  （`bin/` `lib/` `libexec/` 必须放在一起，不要只拷 bin）
- **模型** `/home/ubuntu/ninfer/models/coder390/coder390-w4a4-mtp.ninfer`
  （20,496 MiB，SHA256 `c3247e9f…4ff2` 已校验 OK）
  — Coder390-EfficientThink 微调版，官方分 GPQA 177 / MMLU 449 / LCB 89
- 备用模型 `/home/ubuntu/ninfer/models/qwen3_8_27b_nvfp4.ninfer`（官方 QUASAR，**更快 ~200 tok/s 但 LCB 83**）
- 启动参数（systemd unit `/etc/systemd/system/ninfer-serve.service`）：
  `--tp 2 --devices 0,1 --max-context 262144 --kv-capacity auto --kv-dtype int8
   --prefill-chunk 2560 --spec mtp --draft-tokens 5 --lm-head-draft --max-concurrency 2 --no-thinking
   --vision --vision-device gpu`（2026-11-27 00:18 起开启视觉）
- ✅ **视觉可用**（实测识别 4/4，224×224 约 0.3–0.5s/图）：包内含 `vision/layers/*` 324 个 +
  patch_embedding + merger + preprocessor_config；引擎有 Volta 专用 flash attention。
  ⚠️ `--vision-device cpu` 慢 20 倍（7–9s/图），**必须用 gpu**。
  开 vision 后显存 22.0 → **24.0 GiB/卡**（余 8.4 GiB），纯文本吞吐不变。
  ⚠️ **别靠降 `--max-context` 省显存**（262144→131072 会让 KV 从 524288 减半、吞吐掉 36%），
  要省就用 `--vision-max-tokens` 控视觉 scratch。
- **上下文 262144 = 引擎原生上限**，KV auto → 524,288 tokens，22.0 GiB/卡，吞吐 155–167 tok/s
  ⚠️ 曾误设 180000（凭空取值，非显存瓶颈），已修正——**不要退回**
- ⚠️ `--draft-tokens` 硬上限 **5**（引擎拒绝 6/7）。K 扫描单峰：K1=80.6 K2=107.6 K3=138.1
  K4=150.8 **K5=152.9 tok/s**
- ⚠️ `--prefill-chunk 8192` 比 2560 **慢 19%**，别调大
- ⚠️ `--volta-fast-decode` **只支持 QUASAR**，换 Coder390 会被引擎拒绝
- 日志 `verified direct NVLink P2P across 2 ranks` —— 本机有 NVLink，优于其公开测试环境
- ⚠️ **默认无鉴权**（日志 `auth: disabled`）。对外暴露前必须自行加鉴权或限制来源。
- ⚠️ 与 Strata 共用 8080，起 ninfer 前先停 Strata。
- ⚠️ Coder390 产线带 uncensored / heretic 标签，对外提供 API 前评估合规。

实测见 `ninfer-测试报告.md`（同目录）§4A：110K prompt 答案正确 · KV 524,288 tokens ·
22.0 GiB/卡 · 加载 14.8s。

### 3.1 备用：Strata 0.1.59 + UD-IQ4_XS 512K

| systemd unit | 配置文件 | 模型 | ctx | 实测启动 | 开机自启 |
|---|---|---|---|---|---|
| `swift-iq4-serve.service` | `Strata/strata-unsloth-ud-iq4_xs-512k.json` | `unsloth-ud-iq4_xs` | **524288（512K）** | ~60s | disabled |

> IQ3（`swift-iq3-serve.service` / `strata-swift-iq3_xxs.json`）已于 2026-11-26 随模型一并删除，
> unit 与配置、启动脚本、测机目录条目全部清理，`verify-serve.sh` 会检查它不该再出现。

### 3.2 Strata 的上下文长度与 rope 绑定（改 ctx 必须同时改 rope-scale）

模型原生上下文 **262,144**（256K），超过它就要开 YaRN 缩放，缩放因子是硬绑定：
`rope-scale = 目标 ctx ÷ 262144`（依据 `docs/DETAILS.md:631`）。

| 目标 ctx | `--max-context` | `--rope-scale` | 配置文件 |
|---|---|---|---|
| 512K（当前） | 524288 | **2** | `strata-unsloth-ud-iq4_xs-512k.json` |
| 1M | 1048576 | 4 | `strata-unsloth-ud-iq4_xs-1m.json`（保留备选） |
| 原生 256K 以内 | ≤262144 | 不需要 yarn | `strata-unsloth-ud-iq4_xs.json` |

**只改 `--max-context` 不改 `--rope-scale` 会得到错配的位置编码**，长文质量会掉而服务不报错。
切换方式：把 `swift-iq4-serve.service` 的 `--config` 指向对应 json → `daemon-reload` → 重启。
`bin/s23-1m-start.sh` 会从 unit 里解析配置并打印实际生效的 ctx / rope-scale / batch，不写死。

### 3.3 🔴 停服后必须等显存真正归零再起服

IQ4 停服后显存要 **约 12 秒**才释放干净（不是 3 秒）。等不够就启动新实例，`--layer-split auto`
会看到「另一张卡只剩 0.6 GiB」，判定装不下任何一层，于是**静默降级成单卡运行**：
服务照常响应、`/v1/models` 照常 loaded，但速度从 **53 tok/s 掉到 22 tok/s**，GPU1 只占 638 MiB。

日志里的三行指纹（`Strata/strata-unsloth-ud-iq4_xs-*.log`）：

```
short of GPU memory: CUDA1 has only 0.64 GiB free ...
short of GPU memory: no other card has room, so the model runs on CUDA0 alone ...
--layer-split auto: one GPU visible, so no split
```

正常应该是：`layer split: layers 0-24 (CUDA0), 25-47 (CUDA1), one hand-off per window`，
且 `nvidia-smi` 两卡各约 31.5 GiB。`bin/s23-1m-start.sh` 与 `ninfer-ctl.sh stop` 已内置这段等待。

### 3.4 Strata 侧的资源与速度基线

- 引擎：`/home/ubuntu/Strata/engine-cuda12/strata`（**0.1.59**，CUDA 12.9，archs 含 SM70）
- 模型：`/home/ubuntu/models/UD-IQ4_XS`（94G）+ MTP `/home/ubuntu/models/mtp/rt`
- pack：`/home/ubuntu/Strata-data/packs/unsloth-ud-iq4_xs`
- 显存占用：IQ4 512K / 1M ≈ 31.5 GiB + 31.5 GiB（接近占满）
- 单路速度（700 tokens 长输出实测）：**53.0 tok/s**；串行 4 路 ≈ 65 tok/s 聚合
- ⚠️ IQ4 配置**没有 `--batch`**，并发请求按到达顺序排队（Strata 侧并发要另配 `--batch`，
  但 512K 下每卡只剩 1.2 GiB，给不了槽位）

## 4. 启动 / 切换 / 停止

```bash
# ===== 主用：ninfer（systemd 托管，开机自启） =====
systemctl status ninfer-serve              # 状态
systemctl restart ninfer-serve             # 重启（改了 unit 要先 daemon-reload）
sudo systemctl stop ninfer-serve           # 停止（务必等显存归零再起服）
~/ninfer/serve.sh ~/ninfer/models/coder390/coder390-w4a4-mtp.ninfer   # 切到 Coder390
~/ninfer/serve.sh ~/ninfer/models/qwen3_8_27b_nvfp4.ninfer           # 切到官方 QUASAR

# ===== 备用：Strata IQ4 512K =====
/home/ubuntu/bin/s23-1m-start.sh           # 切 IQ4（自动停 IQ3，脚本内含等显存归零的 12s）
/home/ubuntu/bin/s23-kill.sh               # 强杀并等显存释放
/home/ubuntu/bin/verify-serve.sh           # unit 名 ↔ 实际模型 一致性自检（exit 0 才算过）

# 停 Strata
sudo systemctl stop swift-iq4-serve.service

# 就绪探测（两个引擎都有 /health）
curl -s http://127.0.0.1:8080/health
```

> **两者共用 8080，起一个必须先停另一个。**
> ninfer 无鉴权，Strata 需 `Authorization: Bearer strata-v100-local`。

### 4.1 `serve.sh` 的两个坑（写于 2026-11-26，勿改回）

```bash
#!/usr/bin/env bash
set -eu          # ← 绝不能写 set -euo pipefail
```

- 🔴 **不能用 `pkill -f "<模型名>"`**：它按完整命令行匹配，会把执行它的 SSH 命令自身也匹配上，
  于是自杀 → 退出码 255、零输出，看起来像"脚本静默失败"。现按进程名取 PID 再 kill：
  `ps -eo pid,comm | awk '$2=="ninfer-serve"{print $1}'`
- 🔴 **不能开 `pipefail`**：`nvidia-smi ... | head -1` 会让 nvidia-smi 收 SIGPIPE(141)，
  pipefail 判定整条命令替换失败，`set -e` 直接终止脚本 → 服务没起、连日志文件都没有。
  现用 `set -eu` + 管道尾补 `|| echo 0`。
- 起服务用 **tmux**（`tmux new-session -d -s ninfer`）：SSH 非交互会话下 `nohup ... &`
  仍会被会话终止信号带走（日志停在 listening、VRAM 归零、无崩溃记录）。

Strata 侧的浏览器界面：`http://<IP>:8080/`，About 页填 API key `strata-v100-local`。
两个引擎都兼容 OpenAI（`/v1/chat/completions`）与 Anthropic（`/v1/messages`）。

## 5. 防漂移规则（曾因此返工，务必遵守）

**unit 名必须与 `--config` 指向的配置里的 `model_name` 一致。**

历史上 `bin/s23-1m-start.sh` 用正则把 `swift-iq3-serve.service` 的 `--config` 改指向
`runtime-serve.json`（内容是 IQ4 1M），于是 `systemctl start swift-iq3-serve` 起的是 IQ4，
名字与行为完全脱节。该脚本已于 2026-11-26 改写为直接启停专用 unit，不再改写任何 unit 文件。

- 任何时候改了 unit 的 `--config`，跑一次 `/home/ubuntu/bin/verify-serve.sh` 复核；
  全部 OK 才继续。
- `~/.newvis-pretest/switch-serve.sh`（出厂测机用）**会**按所选模型改写对应 unit 的
  `--config` 到 `runtime-serve.json`；测机结束后需把 unit 指回静态配置
  （`~/v100-backup-20261126/` 有原始 unit 可对照）。
- 两个 unit 的 `KillSignal=SIGKILL` 已于 2026-11-26 移除，改为默认 SIGTERM +
  `TimeoutStopSec=8`；此前每次 `stop` 都会被记成 `failed`，需 `reset-failed` 才能再起。
- **2026-11-26 更新**：`verify-serve.sh` 已改为「unit 不存在 = FAIL」而非 SKIP——
  IQ3 unit 已随模型删除，若它重新出现说明有残留。

## 6. 自检

```bash
/home/ubuntu/bin/verify-serve.sh            # Strata unit↔config 一致性（exit 0 才算过）
/home/ubuntu/bin/ninfer-ctl.sh status        # ninfer 进程 + 显存 + 最近日志
curl -s http://127.0.0.1:8080/health         # 就绪探测（两个引擎都有）
nvidia-smi --query-gpu=index,memory.used,temperature.gpu --format=csv
df -h /                                      # 2026-11-26 实测：132G used / 98G avail (58%)
```

## 7. 远程售后（按需开关）

| 项 | 值 |
|----|-----|
| 开启 | `/home/ubuntu/.newvis-pretest/enable-pretest.sh`（frpc → `122.152.236.179:7000`） |
| 关闭 | `/home/ubuntu/.newvis-pretest/disable-pretest.sh` |
| 远端端口 | **28023**（规则 `28000 + 机号`；机内 `remote-port.txt` 实测值） |
| 默认 | 关闭；TTL 4h；不开机自启 |

> ⚠️ 出厂交付报告 §1/§6 与 `MACHINE_ID.md` 写的是 `22023`，与实际规则和
> `remote-port.txt` 不符，以 **28023** 为准。

## 8. 变更记录

### 2026-11-26 19:33（ninfer 换代 + 上下文扩容）

1. **主用模型换成 Coder390**（nerkyor 微调版 NVFP4 W4A4）：
   `~/ninfer/models/coder390/coder390-w4a4-mtp.ninfer`（20496 MiB，SHA256 `c3247e9f…4ff2` 校验一致，
   走 hf-mirror 下载）。官方分 GPQA 177 / MMLU 449 / LCB 89，代价是吞吐比 QUASAR 低约 27%。
   官方 QUASAR 权重保留可随时切回（`~/ninfer/serve.sh ~/ninfer/models/qwen3_8_27b_nvfp4.ninfer`）。
2. **上下文 180000 → 262144**（引擎原生上限）。KV auto 解析从 360,064 → **524,288 tokens**，
   显存 18.8 → 22.0 GiB/卡（余 10.4 GiB），吞吐不降反升（145–153 → 155–167 tok/s）。
   110,973 tokens 的 prompt 实测答案正确（85.6s）；339,533 tokens 被正确拒绝
   （`context_length_exceeded … exceeding Engine max_context 262144`）。
   ⚠️ 原 180000 是凭空取值，非显存瓶颈，已修正。
3. **`--draft-tokens` 4 → 5**（引擎硬上限就是 5）。K 全扫描单峰：K1 80.6 / K2 107.6 / K3 138.1 /
   K4 150.8 / **K5 152.9 tok/s**。
4. **systemd unit 改为 `ninfer-serve.service`**（原 `ninfer-ctl.sh` 路径已弃用）：
   active + enabled，`Conflicts=swift-iq3-serve.service swift-iq4-serve.service` 防与 Strata 抢 8080。
   ⚠️ 改 `/etc/systemd/system/*.service` 需 `sudo -S`（`sed -i` 要建临时文件，普通用户 Permission denied）。
5. 新增 `~/ninfer/serve.sh`（切模型）、`~/ninfer/bench_http.py`（吞吐基准）、`~/ninfer/ab.sh`（A/B 对比）。
   两个坑见 §4.1（`pkill -f` 自杀、`pipefail`+SIGPIPE 静默退出），**勿改回**。
6. **修复了系统 dpkg 数据库**：`openjdk-21-jre-headless:amd64.md5sums` 被二进制垃圾覆写
   （内容是 ELF 字节），导致 dpkg 报 `missing value separator`、**所有 apt 操作全挂**。
   处置：清空该文件 + 补 `.list` 末尾换行 → dpkg 恢复。已装 ninja 1.11.1 / libavcodec 60.31 /
   libcurl 8.5.0 / libopenblas-dev（为编译实验底座准备）。
7. 远端新增编译底座 `~/src/up`（上游 0.2.2 源码，含 cutlass v4.4.2 缓存）与 `~/src/build-v100`
   （已编译的 ninfer-serve）。⚠️ **现役跑的是官方预编译包，未打任何补丁**；
   该底座仅供将来二次开发。构建要点：服务器直连 GitHub 不通 → 本机 clone 后 scp；
   CMake configure 阶段会 clone cutlass → 用 `-DFETCHCONTENT_FULLY_DISCONNECTED=ON` + 复用本地缓存。

### 2026-11-26（接手日）
1. `swift-iq3-serve.service` 的 `--config` 从 `~/.newvis-pretest/runtime-serve.json` 改回
   `Strata/strata-swift-iq3_xxs.json`；`swift-iq4-serve.service` 改指新固化的
   `Strata/strata-unsloth-ud-iq4_xs-1m.json`。两处均实测起服通过
   （IQ3：`swift-1.5-iq3_xxs` / n_ctx 8192；IQ4：`unsloth-ud-iq4_xs` / n_ctx 1048576）。
2. 新增 `Strata/strata-unsloth-ud-iq4_xs-1m.json`（1M 参数固化，源自当时的
   `runtime-serve.json`，不再依赖动态文件）。
3. 自启策略：`swift-iq3-serve` **enable**、`swift-iq4-serve` **disable**。
4. 移除两 unit 的 `KillSignal=SIGKILL`（改为 SIGTERM + 8s 超时），`stop` 后状态由 `failed` 变 `inactive`。
5. 改写 `bin/s23-1m-start.sh`、`bin/s23-iq4-start.sh`：不再改写 unit、不再依赖 `/tmp` 预置文件、
   去掉硬编码 sudo 密码（改读 `SUDO_PASS` 环境变量，未设则走交互）。
6. 新增 `bin/verify-serve.sh`（unit↔配置一致性自检，退出码 0/1）。
7. 磁盘回收 ~2.7G：删 `strata-engine-0.1.59-*.tar.gz`(906M)、
   `Strata-data/swift-iq3_xxs-pack.tar`(1.5G)、`Strata/engine-cuda12-bak-before-iq3-110/`(338M)；
   保留 `engine-cuda12.bak-pre-0.1.56-1794083675`(62M) 作为唯一版本回滚点。
8. 本文件替换掉误用的 V100-S08 版本（原件存 `~/v100-backup-20261126/AGENT-HANDOFF.md.orig`）。
9. 同日追加：`strata-swift-iq3_xxs.json` 加 **`--batch 4`**（原先完全串行）。改前版本存
   `~/v100-backup-20261126/strata-swift-iq3_xxs.json.before-batch`。实测与代价见 §3.3。
10. 同日追加：IQ4 上下文从 **1M 改成 512K**（业务要求）。新建
    `strata-unsloth-ud-iq4_xs-512k.json`（`max-context 524288` + `rope-scale 2`），
    unit 改指它，1M 配置保留为备选。首次切换时因停服只等 3s（显存实际需 ~12s 释放）
    导致引擎静默降级成单卡、速度 53→22 tok/s；重起后恢复双卡均衡
    （`layers 0-24 CUDA0 / 25-47 CUDA1`，31.5G+31.5G，700 tokens 13.21s / 53 tok/s）。
    `bin/s23-1m-start.sh` 已重写：配置从 unit 解析、内置显存归零等待。
11. 同日 13:48–14:20：**删除 IQ3 模型**（用户明确要求）。删：`models/Swift-IQ3_XXS/`(71G)、
    `Strata-data/packs/swift-iq3_xxs/`(1.5G)、`strata-swift-iq3_xxs.json`、
    `bin/swift-iq3-serve.sh`、unit `swift-iq3-serve.service`；
    测机目录 `models.catalog.json` 去掉 IQ3 条目、`last-ready.json` 改指 IQ4 512K。
    清单存 `~/v100-backup-20261126/deleted-iq3-manifest.txt`。磁盘 90% → **58%**。
    `verify-serve.sh` 改为「unit 不存在 = FAIL」（原版 SKIP 是假绿）。
12. 同日 14:00–14:20：**装入 ninfer v0.2.2 并实测通过**（QUASAR NVFP4 / Qwen3.8-27B，
    双卡 TP2）。模型 19.78G 走 hf-mirror 下载（HF 官方在境内不通），
    预编译包本地代理下载 + scp 直传（813MB / 7.5s）。SHA256 均已校验。
    实测：加载 13.7s、`verified direct NVLink P2P`、单路 93.7 tok/s、
    `--max-concurrency 2` 后 2 路并发 152.6 tok/s、85K prefill 1238 tok/s、
    needle 检索命中、稳态 16.9 GiB/卡。详见 `ninfer-测试报告.md`。
    新增 `bin/ninfer-ctl.sh`（start/stop/status/bench/install）。

**全部改动的原件备份**：`/home/ubuntu/v100-backup-20261126/`
（两个 unit、两个启动脚本、switch-serve.sh、runtime-serve.json、base-config.json、
原 HANDOFF、删除清单 `deleted-manifest.txt`）。

### 遗留（未处理，知悉即可）
- `bin/s23-kill.sh` 仍硬编码 sudo 密码（功能正常，未改动）。
- `AGENTS.md` 写 engine 0.1.56，实际 0.1.59。
