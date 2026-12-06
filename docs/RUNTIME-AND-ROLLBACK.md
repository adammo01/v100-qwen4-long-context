# QSA 预热与回滚

## 为什么需要预热

长上下文 QSA kernel 第一次运行会产生 PyTorch allocator 之外的持久运行时资源消耗。如果 KV profiling 没有覆盖这部分资源，长 prefill 可能在 PyTorch 账面仍有空间时出现 Triton/CUDA OOM。

对照探针在保留约 320 MiB 空闲驱动显存时：未预热版本启动 kernel 失败；预热后同样压力下通过，输出有限，与参考结果最大误差约 1.86e-8。探针中驱动空闲变化扣除 Torch reserved 变化后约 500 MiB；实际 worker 日志约 502 MiB/卡。这支持额外运行时资源的解释，并不单独证明每一字节的底层分配来源。

补丁将确定性预热放在初始显存快照之后、KV profiling 之前。它运行相关 fallback kernel 并校验参考结果，释放临时 tensor，只在启动阶段调用一次 empty_cache。后续 profiling 会把持久部分计入非 KV 资源。它不改变模型权重、attention 数学、top-k 或生成参数。

## 文件与校验

`runtime/qsa_runtime_prewarm.py` 是 helper；`runtime/apply_runtime_patch.py` 在唯一锚点添加 hook。安装器验证原始文件 SHA、锚点唯一性、已有 helper/备份和已安装状态。`local/patch-state` 保存原 worker 文件及 manifest，需要在服务器本地保留，不能提交到公开仓库。

| 文件 | SHA256 |
|---|---|
| 原始 gpu_worker.py | `085d9d99a9cb1107ff87f0ad533b6accb2042a87408a30d284b80600be7dfbf4` |
| 已部署 patched gpu_worker.py | `de7f60b22cc8984088334b0e6b877091de278c50acdc3484d4b2647d17741788` |
| helper | `fb37e69d02fea358867085168754f36cb618db22aa648202fea655c3a5e43669` |

## 恢复步骤

1. 停止接入新请求，排空已有请求，停止当前 vLLM 服务。
2. 使用安装时相同的 Python 环境、仓库版本和 state-dir：

```bash
python runtime/apply_runtime_patch.py --state-dir "$PWD/local/patch-state" --restore
```

3. 安装器验证当前 worker、helper 与备份哈希，再恢复原 worker 并删除本次安装的 helper。若文件被其他更新改动，会拒绝覆盖；先检查差异。
4. 使用已备份的原启动配置重启。此仓库的 `serve.sh` 默认要求预热 hook，恢复后不能直接沿用默认启动。撤销补丁也撤销了相应容量修复，不能假定原长上下文配置仍安全。
5. 检查 `/health`、短请求、错误日志，再按恢复后的预算验证长请求。

Git 负责恢复发布代码；本地 patch-state 负责恢复被修改的运行时。两者都不能恢复 GPU 硬件 hang，硬件异常需按运维恢复流程处理。本仓库的正常部署不写 GPU 寄存器或更换驱动。

## 准入计算

预留量为 input + max_tokens，向上补齐至 1024，再加 8192。视觉额外加 131072。缺省输出上限为 4096。总预留不得超过 589824；同一请求输入与输出不得超过 524288。这里故意不扣除共享 prefix。

400 表示请求不符合范围；429 表示当前容量/并发不足，带 Retry-After。取消和异常路径归还预留。图片还受文件、请求体、图数、补齐像素和边长限制。运行测试可验证这些路径，但外部驱动错误和未覆盖 workload 仍可能失败。

RAM-PLE 与磁盘分层不是同一件事。本次配置使用 RAM-PLE，磁盘 tier 为 0；文件映射模型内容也不等于 KV cache 磁盘卸载。不要将“512K 可运行”解释成已启用 KV 磁盘层。
