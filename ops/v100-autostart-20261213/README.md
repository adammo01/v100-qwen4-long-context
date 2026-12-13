# 已上线优化的自启核对

2026-12-13。对应现有双 V100、1Cat-vLLM 1.6.1、Qwen4、DFlash2-7、512K 单请求、589824 token 共享准入预算、4 路并发、视觉和思考配置。引擎初始化仍会执行已有 QSA 预热和新增 FP16 预热冻结。模型源文件和长上下文准入中间件使用已部署的持久化版本。

## 开机路径

系统级 nvidia-after-network.service 在网络就绪后加载驱动并调用现有 v100-power-limit.py --restore，从 /etc/v100-power-limit-watts 恢复页面保存值，目前 220 W。用户 ubuntu 已启用 linger，无需登录即可运行用户级服务。

v100-hbm-unlock.service 已启用，新增 drop-in 在执行原有 HBM 1053 MHz 恢复前确认两张 GPU 及保存的功耗上限就绪，最多等待 180 秒。保留原来的 45 秒等待和 HBM 操作。本次没有重新执行 HBM 寄存器写入。

新增 v100-qwen4.service 依赖 HBM 恢复完成。boot.py 使用已有切换锁和版本校验，复用 rollout.stage / spawn，启动 tmux 中的 watch.py，等待两卡预热记录和 /health 成功。有健康的当前版本时只确认进程，不重新启动。发现端口被占用或已有异常守护时拒绝重复加载。

本服务为开机入口，active (exited) 表示启动检查成功。后续故障恢复由 watch.py 管理，30 分钟最多恢复两次。停止此开机入口不等于停止推理进程。推理启停仍使用 qwen4-oom-20261213 的已有命令。临时停服后不自动拉起，下一次主机重启会按已启用的开机配置启动。

v100-monitor、v100-retry-proxy、v100-api-gateway、风扇与 cloudflared 的既有自启均已确认 enabled。旧 ninfer-serve.service 原来 enabled 且循环失败，已停用并保留配置，避免与 Qwen4 争用 GPU。没有调整 GPU 核心锁频。

Windows 的 fastsh MCP、Claude 防循环钩子和 CC Switch 思考配置已经写入各客户端的持久配置。开机后打开相应客户端即可按其 MCP 加载策略启动，不需要手动启动单独 fastsh 窗口。现有客户端需要重载才会采用新配置。没有设置电脑开机后同时打开所有客户端。

## 验证和回滚

- systemd-analyze --user verify 已验证服务及依赖，无报错。
- 首次 enable --now 只接管已有 API PID 1469555 的健康检查，服务没有重载。HTTP 200。
- wait_gpu.py 已确认两张 GPU 及保存的 220 W 功耗值。
- check_boot.py 模拟无进程启动和拒绝重复启动，复用真实版本检查，未停止生产进程。
- 未重启整台生产主机。实际冷启动耗时与断电恢复尚未实测。

服务器目录 /home/ubuntu/v100-autostart-20261213，before 中保存旧服务和启用状态，本地保留源文件。执行 `bash /home/ubuntu/v100-autostart-20261213/rollback.sh` 可撤回本次开机入口和新增 HBM 等待。当前推理保持运行。旧 ninfer 不自动恢复启动，切换回它需要先退出 Qwen4 并重新确认模型及启动参数。

检查命令

```bash
systemctl --user status v100-qwen4.service --no-pager
systemctl --user is-enabled v100-qwen4 v100-hbm-unlock v100-monitor v100-api-gateway v100-retry-proxy
journalctl --user -u v100-qwen4.service -b --no-pager
curl -fsS http://127.0.0.1:8084/health
```

## 2026-12-13 19:20 依赖固化（生产依赖不再指向实验目录）

**原问题**：`boot.py` 直接 `sys.path.insert(0, "/home/ubuntu/qwen4-oom-20261213")` 再 `import rollout`，而该目录名字像一次性实验。清理实验残留时会连带删掉开机自启的必需依赖，故障表现为 `ModuleNotFoundError`，且只在真冷启动或需要自愈时才暴露。

**完整依赖链**（逐层追 import 得出，不是猜的）：

```
v100-qwen4.service → v100-autostart-20261213/boot.py
  → sys.path.insert + import rollout          # qwen4-oom-20261213
    → import watch（同目录，ROOT 由 __file__ 推导）
       → LAUNCH = ROOT.parent/serve_vllm_tp2.sh（哈希钉 00fa8476…）
    → PREV = ROOT.parent/qwen4-token-fast-20261213，import release
       → release.PREV = ROOT.parent/qwen4-fastpath-20261213，import switch as service
          → switch/prepare 的 LIVE 全部是绝对线上路径（venv/serving.py、admission_guard.py、serve_vllm_tp2.sh）
```

即 **3 个目录 + 1 个启动脚本**，且每一环都有 SHA256 钉死。

**处置**：把整条链逐字节复制到 `~/v100-prod/`（保持三目录同父的兄弟关系，所以 `ROOT.parent` 推导全部自洽），`boot.py` 只改一处 sys.path 指向 `~/v100-prod/qwen4-oom-20261213`。原始目录保持原样，此后可安全清理。

**验证（全部只读，未重启线上引擎）**：

| 检查 | 结果 |
|---|---|
| 拷贝侧 `q.verify()` | OK（import 闭包 + 全部哈希钉通过） |
| 拷贝侧 `q.stage()` | OK（guarded.sh 与 before.sh 一致，TESTS 自洽） |
| 拷贝侧运行时路径 | ROOT/PREV/LAUNCH/svc 全部落在 `~/v100-prod` 内 |
| 改写后跑 `boot.py` | 通过 verify 后停在 “An unmanaged engine already exists” 守卫（exit 1），**正确拒绝重复启动，线上未受影响** |
| 启动脚本哈希 | 拷贝后仍为 `00fa847679f8…170e` |
| cwd 依赖 | `guarded.sh` 无相对路径，只用 `$(dirname "$VLLM_BIN")` |

**过渡期注意**：当前运行的引擎（pid 1469555）及其 `watch.py` 监护进程仍来自**原路径**，`pane()` 按 `ROOT/watch.py` 比对因此认不出它（返回 None），这是预期。完整切换发生在**下一次重启**——届时 boot.py 从 `v100-prod` 拉起并监护。**在重启验证通过之前，不要删原来那三个目录。**

**自检命令（只读）**：

```bash
cd ~/v100-prod && python3 -c "import sys; sys.path.insert(0,'qwen4-oom-20261213'); import rollout as q; q.verify(); print('OK')"
```

服务器仓库已提交：`b295337 Point boot import at frozen v100-prod chain`。
