# QSA 低余量首次启动失败的对照与启动预热

调查开始：2026-12-05，补丁验证：2026-12-06。

## 真实服务失败

未经本补丁的 512K / GMU 0.78 / batch 4096 已通过 519868-token 单路检索，以及空闲35秒后追加请求。但 `bench_mixed.py --seed 2026120599` 在长260K预填开始5秒后插入73-token短问题，于两请求进入同一调度步时失败。

堆栈落在 `qsa_select_paged_tokens → _qsa_select_by_request → qsa_mqa_paged → _qsa_mqa_paged_kernel`，报 `Triton Error [CUDA]: out of memory`；两个请求都返回 EngineDeadError，健康503后API进程退出。失败前驱动显存占用约32390/32768 MiB，KV使用约69%，并非KV池已经耗尽。原始结果：`evidence/mixed-baseline.jsonl`。

因此此前单条512K通过不能视为并发验收通过。cuBLAS的完整输出矩阵也不是该堆栈对应的失败分支。

## 独立小实验

服务退出且双卡显存释放后，在GPU0启动独立进程，构造小型合法MQA分页缓存，显式进入同一paged scorer。用进程内张量占住其余显存，仅给驱动留下约320 MiB。

| 实验 | 条件 | 结果 |
|---|---|---|
| 首次启动 | driver_free=334495744 bytes | 同样的 Triton CUDA out-of-memory |
| 先预热再加压力 | 预热后同样 driver_free=334495744 bytes | 内核运行成功；可见区域有限值，抽样评分对参考计算最大误差约1.86e-8 |

预热后 driver free 减少566231040 bytes，其中PyTorch reserved增加41943040 bytes，差额524288000 bytes，即约500 MiB非PyTorch增量。这里的预热步骤包含kernel及参考校验，不把全部增量武断归为某一个CUDA内部对象。

缓存cubin的 `cuobjdump --dump-resource-usage` 显示该kernel `STACK:4088`，而对照epilogue kernel为 `STACK:0`。这与CUDA启动时可能扩充运行时local/stack资源的机制相符，但本项目未对驱动内部每一笔分配进行追踪。

参考：[NVIDIA关于启动资源分配的说明](https://forums.developer.nvidia.com/t/memory-required-for-kernel-launch/39558)、[CUDA Driver API](https://docs.nvidia.com/cuda/archive/13.1.1/pdf/CUDA_Driver_API.pdf)、[PyTorch缓存分配器说明](https://docs.pytorch.org/docs/stable/notes/cuda.html#memory-management)。实验原始记录见 `probe-pressure.json` 和 `probe-prewarm-verified.json`。

## 补丁设计

`gpu_worker.py` 在 NCCL 初始化、初始 `MemorySnapshot` 和 requested_memory 计算之后，调用一次 `qsa_runtime_prewarm.py`。它在每个SM70/Qwen4工作进程中执行代表性的paged-QSA路径及小型参考校验，然后释放临时Torch张量。

关键位置是**初始快照之后、KV预算分析之前**：持久CUDA运行时开销会进入后续 `profile_result.non_torch_increase`，从可用KV预算中扣除。单独在另一个进程预热不会保留本进程的CUDA上下文资源，不能代替该hook。

- 仅在环境开关 `VLLM_QWEN4_QSA_RUNTIME_PREWARM=1` 时启用。
- 仅限定SM70、Qwen4、至少256K窗口及已检查的ratio=4分页布局。
- 使用固定张量，不调用随机数生成，不改模型权重、打分公式、top-k或分页kernel。
- 不在每层/每token调用empty_cache，也不捕获OOM后盲目重复GPU计算。
- 开启后两个真实worker均记录约502 MiB driver delta，抽样max_abs_error约5.07e-7。

另通过现成 `--long-prefill-token-threshold 2048` 控制混合负载：本版本scheduler仅在多个候选请求存在时使用该上限，单请求仍可用满4096预算。源码证明其意图，实际延迟和数值结果仍以端到端回归为准。

## 固定版本与回滚

原worker SHA256：`085d9d99a9cb1107ff87f0ad533b6accb2042a87408a30d284b80600be7dfbf4`。
应用脚本校验原文件hash、唯一anchor和helper不存在才修改；先备份原文件，保存manifest。已在离线原文件副本上执行应用与恢复，恢复hash与原始一致。当前真实manifest见 `evidence/runtime-patch-manifest.json`。

优先级较低的配置回退可保留补丁，仅将启动环境设为 `CTX=262144`，避免同时撤销运行时资源修复。完整撤销源码补丁会失去本轮修复。

必须先停vLLM再恢复包文件；脚本会拒绝在发现vLLM API进程时修改包文件，也会拒绝覆盖与manifest不一致的并行修改：

```bash
cd /home/ubuntu/qwen4-longctx-qualification-20261205
~/vllm-venv/bin/python apply_runtime_patch.py --state-dir runtime-patch --restore
```

该命令恢复worker并移除本helper，随后须重启引擎才生效。原脚本备份为 `serve.before.sh`；恢复256K已测配置时需显式设置上下文，不能依赖旧脚本的64K默认值：

```bash
env -u PYTORCH_CUDA_ALLOC_CONF -u PYTORCH_ALLOC_CONF \
  ALLOC_CONF= CTX=262144 SEQS=4 GMU=0.78 MAXBATCH=4096 \
  bash /home/ubuntu/qwen4-longctx-qualification-20261205/serve.before.sh
```

原版256K基线已测单路与双长请求，没有证明它免于全部混合负载问题；原版512K已知混合负载失败，不将其作为稳定回滚目标。服务日志、依赖清单与完整原worker保留在服务器任务目录；本轮没有替换显卡驱动。
