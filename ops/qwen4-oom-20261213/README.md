# 双 V100 推理服务故障修复与回滚

2026-12-13，上海时间。针对 1Cat-vLLM 1.6.1+cu128、Qwen4-35B-A3B-NVFP4、TP2、V2 runner 和 DFlash2。保留原版启动脚本、推理包、模型权重、思考和视觉配置。单请求上限 524,288 token，共享准入预算 589,824 token，最多 4 路。日志报告的 KV 容量 768,052 token 不能直接当作可用准入预算。

## 定位与改动

12:54:07 的 token-candidate-1797133589.log 显示已处理 258,048 token，调度尾部 2 token 时 KV 使用率约 39.1%。首个显存分配错误为 TurboMind tuner L2 flush allocation failed，出现在 DFlash2 的 FP16 投影路径。后续显存申请也失败。日志没有证明分词加速导致故障，也没有排除其他显存压力来源。

在每个 worker 正常预热后，q4_preheat.py 用实际投影权重覆盖 M 为 1 到 16、K 为 10240、N 为 1024 的情况，然后冻结当前设备和策略的调优，逐字节比较同一固定输入在冻结前后的投影结果。新形状复用现有策略。直接关闭调优的隔离试验曾观察到约 0.00098 的 FP16 差异，因此未采用。验证只覆盖受测投影和样例。

对应上游代码见 [调优策略](https://github.com/1CatAI/1Cat-vLLM/blob/2e4c06054278d186401ebf841c6216bf25ef8444/csrc/sm70_turbomind/ops/gemm_runtime.cpp#L448-L486) 与 [L2 清理缓冲区](https://github.com/1CatAI/1Cat-vLLM/blob/2e4c06054278d186401ebf841c6216bf25ef8444/csrc/sm70_turbomind/lmdeploy/src/turbomind/kernels/gemm/tuner/cache_utils.cu#L9-L35)。

## 验证范围

- passed.txt 记录两卡各 16 个执行方案、工具调用、单张与八张 2K 原图、超像素及超长拒绝。四路占用时第五路返回 429，超总预算返回 429，断连后新请求返回 200。
- tail.jsonl 记录三次合成文档检索，输入均为 258,050 token。首次 prefill 34.63 秒，之后每次命中 258,048 token，剩余 2 token，prefill 约 0.27 秒。三次答案均正确，API PID 保持 1469555。这是冷暖缓存对比，不能据此推断补丁加速倍数。
- 首次长输入时两卡驱动可用显存采样最低各 11 MiB，后续约 5.6 GiB。驱动可用量未包含框架可回收缓存。未压测满 512K 与多图并发的极限组合，仍有显存风险。
- rounds.jsonl 的算术、复制、工具调用各三题均开启思考且正确。stream-summary.json 记录两轮流式输出，均有 reasoning_content、正确正文与结束标记。
- test_watch.py 使用隔离进程与缩短的等待时间模拟故障，没有主动杀死生产服务。watch.py 只对已经健康、随后判为异常退出的引擎尝试恢复，30 分钟内最多两次，分别等待 15 秒和 60 秒，另需模型加载时间。主动停服、启动失败、主机重启和进程未退出但卡死均不自动恢复。中断请求不会重放。

## 操作

在此目录打开 PowerShell，默认只读检查。切换操作会等待空闲并短暂中断服务。首次切换至健康约 196 秒。以下命令按需单独执行。

| 操作 | 命令 |
| --- | --- |
| 查看状态 | `./v100-guard.ps1` |
| 恢复原启动方式并停用守护 | `./v100-guard.ps1 -Action rollback` |
| 从原启动方式再次启用 | `./v100-guard.ps1 -Action apply` |

服务器目录为 `/home/ubuntu/qwen4-oom-20261213`，原启动版本为 `v100-before-oom-20261213`，上线版本为 `v100-q4-guard-20261213`。保留相邻的 qwen4-fastpath-20261213、qwen4-token-fast-20261213 以及服务器 gpu-check.log。切换使用共享锁，SSH 断开后任务在 tmux 中继续，查看 control.log、watch.log 和最新 engine 日志确认结果。升级引擎或更换模型前应重新验证私有接口、投影维度和 KV 容量。
