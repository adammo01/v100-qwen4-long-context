# V100-S23 改造执行报告（2026-11-26）

> 对象：`v100-s23`（`192.168.1.53`）· 交接底稿演变为本篇执行记录
> 机内交接文档已替换为本机专属版：`/home/ubuntu/AGENT-HANDOFF.md`（与本目录同名文件逐字节一致，md5 `ee5f1f1f…`）

---

## 1. 执行摘要

| # | 待办 | 状态 | 关键证据 |
|---|------|------|----------|
| 1 | 修 unit 漂移 | ✅ 完成 | `systemctl start swift-iq3-serve` 起的进程 `--config strata-swift-iq3_xxs.json`，`/v1/models` = `swift-1.5-iq3_xxs` / n_ctx 8192 |
| 2 | 补开机自启策略 | ✅ 完成 | `swift-iq3-serve` enabled / `swift-iq4-serve` disabled |
| 3 | 写本机专属 HANDOVER | ✅ 完成 | 7,948 B，162 行，替换掉 S08 版；原件存 `~/v100-backup-20261126/AGENT-HANDOFF.md.orig` |
| 4 | 回收磁盘 | ✅ 完成 | 207G→204G used，23G→26G avail，回收 ≈2.7G，保留 0.1.56 引擎备份作回滚点 |
| 5 | 决定主用形态 | ✅ 定案 | 主用 **IQ3 8K**（开机自启），**IQ4 1M** 按需切换；两个 unit 各有静态配置，不再共用动态文件 |

额外发现并修掉的一项：两 unit 的 `KillSignal=SIGKILL` 导致每次 `stop` 都被记成 `failed`，
已改为默认 SIGTERM + `TimeoutStopSec=8`，`stop` 后状态回到 `inactive`。

---

## 2. 改了什么（逐项）

### 2.1 unit 与配置一一对应

| unit | 改前 `--config` | 改后 `--config` | 实际模型 |
|------|-----------------|-----------------|----------|
| `swift-iq3-serve.service` | `~/.newvis-pretest/runtime-serve.json`（内容为 IQ4 1M） | `Strata/strata-swift-iq3_xxs.json` | `swift-1.5-iq3_xxs` / 8192 |
| `swift-iq4-serve.service` | 同上（共用） | `Strata/strata-unsloth-ud-iq4_xs-1m.json` | `unsloth-ud-iq4_xs` / 1048576 |

根因：`bin/s23-1m-start.sh` 用 `re.sub(r"--config\s+\S+", "--config …runtime-serve.json")`
直接改写 iq3 unit，形成"名字 iq3、实际 IQ4"。**两个 unit 共用一份 `runtime-serve.json`**
是同源缺陷——任何一方被改写，另一方也跟着错。

新增 `Strata/strata-unsloth-ud-iq4_xs-1m.json`：把当时 `runtime-serve.json` 的 1M 参数
（`max-context 1048576` / `spec 2` / `kv-resident 16384` / `--kv-grow` / `rope-scaling yarn` /
`rope-scale 4` / `resident-budget-gib 40`）固化，不再依赖测机框架的动态产物。

### 2.2 启动脚本改写

- `bin/s23-1m-start.sh`：改为 `systemctl stop iq3 && systemctl start iq4`，不再碰 unit 文件，
  不再硬编码 sudo 密码（读 `SUDO_PASS`，未设走交互）。
- `bin/s23-iq4-start.sh`：改为直接启停 iq4 unit，去掉对 `/tmp/swift-iq4-serve.service`
  预置文件的依赖（重启后 `/tmp` 清空即失效），不再改 enable 状态。
- 新增 `bin/verify-serve.sh`：解析每个 unit 的 `--config`，读出 `model_name` 与 `max-context`，
  与 unit 名里的 iq3/iq4 比对；全一致退出 0，有错配退出 1。
- `switch-serve.sh`（出厂测机用）**未改**：它按"模型→unit"映射改写，逻辑本身正确；
  但它仍会覆盖 unit 的 `--config`，测机后需用 `verify-serve.sh` 复核并指回静态配置。

### 2.3 磁盘回收

| 删除项 | 大小 |
|---|---|
| `/home/ubuntu/strata-engine-0.1.59-linux-x86_64-cuda-cuda12.tar.gz` | 906M |
| `/home/ubuntu/Strata-data/swift-iq3_xxs-pack.tar` | 1.5G |
| `/home/ubuntu/Strata/engine-cuda12-bak-before-iq3-110/` | 338M |

保留 `/home/ubuntu/Strata/engine-cuda12.bak-pre-0.1.56-1794083675/`（62M）作唯一版本回滚点。
清单见 `/home/ubuntu/v100-backup-20261126/deleted-manifest.txt`。

> ⚠️ 首版清单写入失败（备份目录属 root，ubuntu 无写权限，`Permission denied`），
> 删除已生效后才补录。补录内容已注明"大小取自删除前实测"。

---

## 3. 验证证据

| 验收点 | 命令 | 结果 |
|---|---|---|
| unit↔配置一致 | `/home/ubuntu/bin/verify-serve.sh` | iq3→`swift-1.5-iq3_xxs`/8192 OK；iq4→`unsloth-ud-iq4_xs`/1048576 OK；`exit=0` |
| IQ3 经 systemctl 起服 | `systemctl start swift-iq3-serve` | 进程 `--config …/strata-swift-iq3_xxs.json`；25s 后 `/v1/models` → `loaded` n_ctx 8192；显存 25830/28472 MiB |
| IQ4 1M 可加载 | `systemctl start swift-iq4-serve` | 102s 后 `/v1/models` → `unsloth-ud-iq4_xs` n_ctx 1048576；显存 31488/31480 MiB |
| stop 状态 | 改 KillSignal 前后各测一次 | 改前 `failed`；改后 `inactive`，8080 无监听、显存 0 MiB |
| 自启策略 | `systemctl is-enabled` | iq3 `enabled` / iq4 `disabled` |
| 磁盘 | `df -h /` | 204G used / 26G avail (90%) |
| 文档一致 | `md5sum` 双端 | `ee5f1f1f59e6e5623ee9650d4cfe9f13` 本地=机内 |

**收尾状态**：两 unit 均 inactive，8080 无监听，GPU 0 MiB —— 与开机后的默认状态一致
（iq3 已 enable，重启会自动起 IQ3 8K）。

---

## 4. 对抗式审查

| # | 反向假设 | 验证方式 | 结果 |
|---|---|---|---|
| 1 | 只改 unit 文本，进程实际仍走旧 config | `pgrep -af serve/server.py` 看真实命令行 | 修复后命令行含 `--config …strata-swift-iq3_xxs.json`，非 runtime-serve.json → 假设不成立 |
| 2 | `verify-serve.sh` 是宽口径假绿（正则匹配到注释也算） | 让它在修复前跑一次，必须报 MISMATCH | 修复前 iq3 unit 指向 runtime-serve.json（model_name=IQ4），脚本报 MISMATCH、退出 1；修复后 OK → 门有效 |
| 3 | IQ4 1M 配置只是文本合法，实际加载不起来 | 真起一次 | 102s ready，`n_ctx 1048576`，双卡各 31.5G → 假设不成立 |
| 4 | 去掉 `KillSignal=SIGKILL` 后进程赖着不走 | `stop` 后查 8080 与显存 | 3s 内 `inactive`，端口释放、显存 0 → 假设不成立 |
| 5 | 开机自启会让机器重启后卡在服务起不来 | 查 unit 是否 `Restart=no` + 起服实测 | `Restart=no`：即使失败也只停一次不循环；IQ3 起服本身已验证 → 风险可控 |

发现并处置 1 条阻断项：`KillSignal=SIGKILL`（第 4 条），已修并复验。

---

## 5. 回滚路径

全部原件在 `/home/ubuntu/v100-backup-20261126/`：

```bash
BK=/home/ubuntu/v100-backup-20261126
sudo cp -a $BK/swift-iq3-serve.service $BK/swift-iq4-serve.service /etc/systemd/system/
sudo cp -a $BK/s23-1m-start.sh $BK/s23-iq4-start.sh /home/ubuntu/bin/
sudo systemctl daemon-reload
# 恢复到改造前的自启状态（两者都 disabled）
sudo systemctl disable swift-iq3-serve swift-iq4-serve
```

引擎回滚点：`Strata/engine-cuda12.bak-pre-0.1.56-1794083675/`（62M，engine 0.1.56）。
磁盘回收**不可逆**（`rm` 不进回收站），清单与"重新获得方式"见 `deleted-manifest.txt`。

---

## 6. 遗留
- `bin/s23-kill.sh` 仍硬编码 sudo 密码（功能正常，未在本次范围内改动）。
- `Strata/AGENTS.md` 写 engine 0.1.56，实际 0.1.59，未改（属上游文档）。
- 出厂交付报告 §1/§6 与 `MACHINE_ID.md` 的 `remote_port=22023` 与实际的 **28023** 不符，
  报告在客户手里，本机未改；本机 `AGENT-HANDOFF.md` §7 已标注以 28023 为准。

---

## 7. 追加：并发（2026-11-26 下午）

用户指出「现在的配置好像是不能并发的」，实测确认属实，已修复并对比验证。

### 7.1 修复前实测（确认串行）
4 并发短请求完成时刻 **0.81 / 1.56 / 2.31 / 3.06s**，严格等差、相邻间隔恒为 0.75s；聚合吞吐 83.5 tok/s，
与单请求吞吐一致 ⇒ 请求按到达顺序排队，零并发收益。

> 自审记录：首版检测脚本用「墙钟 < 各请求耗时之和 × 0.7」判并行，把等差排队**误判成并行**（假阳性）。
> 改为「最长耗时 / 最短耗时 ≈ 并发数 ⇒ 串行」+ 打印完成间隔后重测，才得出正确结论。

### 7.2 修复
`Strata/strata-swift-iq3_xxs.json` 的 args 增加 `--batch 4`（插在 `--kv` 之前）。
改前版本存 `~/v100-backup-20261126/strata-swift-iq3_xxs.json.before-batch`。

### 7.3 长输出对比（4 路 × 700 tokens，两组均为实测，非推算）

| 指标 | 不开 `--batch` | `--batch 4` | 变化 |
|---|---|---|---|
| 墙钟总耗时 | 30.41s | **14.53s** | −52% |
| 聚合吞吐 | 92.1 tok/s | **192.7 tok/s** | +109% |
| 单路延迟 | 8.18 / 15.57 / 22.99 / 30.41s（等差） | 14.48–14.53s（同时完成） | 首路变慢、末路变快 |

### 7.4 槽位与上下文
- 2 路并发各 6066 tokens（合计 12132 > 8192）全部成功 ⇒ **每槽独立 8192 上下文，不是平分**。
- 显存代价 +496 MiB/卡（4 槽）；8K ctx + int8 KV 下约 0.14 GiB/槽。
- 8 并发分两批（4+4），实测墙钟 3.34s、聚合 153.4 tok/s、完成间隔中段出现 1.47s 的批切换。

### 7.5 未采用
`--batch-mtp`：上游 `docs/BATCHING.md` 在 layer split 上实测聚合吞吐 −21.9%，只在专家未全驻显存时划算；
本机专家已驻（29.0G / 32.8G），不加。

### 7.6 代价与回滚
4 路满载时单路延迟约翻倍（7.7s → 14.5s）——追求交互延迟就调小或去掉 `--batch`。
回滚：删掉 args 里 `--batch` 两个元素 → `sudo systemctl restart swift-iq3-serve`。

---

## 8. 追加：IQ4 上下文改 512K（2026-11-26 下午）

### 8.1 改动
- 新建 `Strata/strata-unsloth-ud-iq4_xs-512k.json`：`--max-context 524288`、**`--rope-scale 2`**。
  rope 因子不是可选项：模型原生 ctx = **262,144**（依据 `docs/DETAILS.md:631`），
  `rope-scale = 目标 ctx ÷ 262144`，512K 对应 2，1M 对应 4。只改 max-context 会得到错配的位置编码，
  服务不报错但长文质量下降。
- `swift-iq4-serve.service` 的 `--config` 改指 512k 文件；原 `-1m.json` 保留为备选。
- `bin/s23-1m-start.sh` 重写：不再硬编码配置路径（从 unit 的 ExecStart 解析），
  并内置「等显存归零」等待。

### 8.2 一次操作失误与根因（已修）
首次切换只 `sleep 3` 就起新进程，IQ4 显存实际需 **约 12 s** 才释放。结果 `--layer-split auto`
看到「CUDA1 仅剩 0.64 GiB」，判定放不下任何一层，**静默降级成单卡**：

```
short of GPU memory: CUDA1 has only 0.64 GiB free ...
short of GPU memory: no other card has room, so the model runs on CUDA0 alone ...
--layer-split auto: one GPU visible, so no split
```

表现：服务正常响应、`/v1/models` 正常 loaded、GPU1 只占 638 MiB、速度 **22 tok/s**。
停服 → 轮询显存归零（实测 12 s）→ 重起后恢复：
`layers 0-24 (CUDA0), 25-47 (CUDA1)`、31,482 / 31,472 MiB、700 tokens **13.21 s / 53.0 tok/s**。

### 8.3 512K 与 1M 的差异（实测）
| 项 | 1M | 512K |
|---|---|---|
| `/v1/models` n_ctx | 1048576 | **524288** |
| 双卡显存 | 31,488 / 31,480 | 31,482 / 31,472（几乎相同） |
| 启动耗时 | 102 s | **60–72 s** |
| KV 在 pinned RAM | ~12.4 GiB（按 1M 推算） | **6.19 GiB**（日志实测） |
| 单路 700 tokens | 未测 | 13.21 s / 53.0 tok/s |
| 并发 | 无 `--batch`（串行） | 无 `--batch`（串行，4 路 43.42 s / 64.5 tok/s 聚合） |

**省的是 RAM 不是 VRAM**：显存几乎不变，因为 VRAM 主要被专家缓存占用（85% experts resident）。
这也意味着 512K 下没有余量给 `--batch`（每卡剩 1.2 GiB）。

### 8.4 注意
`bin/s23-1m-start.sh` 名字里的 "1m" 已名不副实——它现在启动的是 unit 指向的任意 IQ4 配置。
改名会破坏既有习惯与售后文档，故保留文件名，脚本内部从 unit 解析。
