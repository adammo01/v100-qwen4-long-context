# Dual V100 · Qwen4 长上下文推理方案

Dual V100 serving recipes for Qwen4 on 1Cat-vLLM: 512K total context, conservative admission, native-resolution vision, and a reversible QSA runtime prewarm patch.

这套方案来自双 V100-SXM2-32GB 的实际调优，目标是让长上下文、短请求和多图请求在资源预算内运行。核心是先计入 QSA 的运行时资源，再分配 KV cache；请求超出已验证预算时返回 400/429。

它不是 nvdriver 部署方案，也没有“推理直接提速 26%”的承诺。使用 NVIDIA 官方驱动。现有机器 HBM 1053 MHz 是实测环境条件，本仓库不包含显存超频或寄存器写入工具。

## 已验证环境与能力

| 项目 | 配置 / 范围 |
|---|---|
| GPU | 2 × V100-SXM2-32GB，NVLink，TP=2 |
| 运行时 | [1Cat-vLLM 1.6.0](https://github.com/1CatAI/1Cat-vLLM/releases/tag/v1.6.0)，CUDA 12.8 wheel |
| 模型 | Qwen4-35B-A3B-NVFP4，本地权重，自行取得 |
| 上下文 | 输入 + 输出合计最多 524288 tokens；不是额外 512K 输出 |
| 调度 | max-num-seqs=4，batch=4096，长 prefill threshold=2048，MTP=4 |
| 显存 | GMU=0.78；QSA 启动预热后才做 KV 预算 |
| 准入 | 单 API 进程，4 个请求槽，总预留预算 589824 tokens |
| 原图视觉 | 不缩小图像；RGB PNG 重编码，右/下白边补齐至 32px 网格 |
| 多图 | 含历史最多 32 张；每张补齐后 ≤4194304 像素，总计 ≤33554432 像素 |
| 并发视觉 | 最多 2 个视觉请求，encoder batch=1；第 3 个返回 429 |
| 功耗 | 最近视觉与 512K 回归时每卡 220 W；部分历史吞吐测试为 185 W |

**4 个请求槽不代表 4 路满 512K。** 当前预算支持两路约 256K 文本，或一条接近 512K 的文本搭配预算内的小请求。共享 prefix 仍按完整输入计入准入；缓存命中不减少预留。视觉请求额外预留 131072 tokens，所以满 512K 文本再带图通常会被拒绝。

## 部署

需要 Linux、Bash、已配置的双卡驱动、匹配版本的 1Cat-vLLM 环境和模型权重。请先停止现有推理进程，并保存原启动脚本、环境清单和本地修改；安装器也会检查常见的活动 `vllm serve` 进程。发行版更新后需要重新审查，不能跳过哈希检查。

```bash
git clone https://github.com/adammo01/v100-qwen4-long-context.git
cd v100-qwen4-long-context
source /path/to/reviewed-venv/bin/activate
python -m pip install -r requirements.txt

# 仅针对下面这个已审查的 gpu_worker.py 原文件。
python runtime/apply_runtime_patch.py \
  --state-dir "$PWD/local/patch-state" \
  --expected-sha 085d9d99a9cb1107ff87f0ad533b6accb2042a87408a30d284b80600be7dfbf4

export MODEL_PATH=/path/to/Qwen4-35B-A3B-NVFP4
export VLLM_BIN=/path/to/reviewed-venv/bin/vllm
bash serve.sh --check
bash serve.sh
```

已审查的 1.6.0+cu128 wheel SHA256 为 `6af70acb14a57367aa555f87ae22efcc6f6732420f50eed4b7690c1a954363be`。仓库不提供 wheel 或模型，也不自动替换驱动。

默认监听 `127.0.0.1:8084`。需要内网访问时自行设置 `HOST`，并通过已有的鉴权网关接入。中间件会读取 HTTP(S) 图片 URL，因此仅应给可信客户端使用；公开服务应在网关限制来源地址和图片出口。在线验证工具按无鉴权的本地接口编写。

`CTX/SEQS/GMU` 和准入预算绑定在当前已验证组合上。修改这些值会被启动检查拒绝；`ADMISSION_GUARD=0` 只适用于明确隔离的重新验证环境。多 API 进程/多个副本不能共享这里的内存计数器，不能直接横向复制当作全局准入。

## 验证

离线测试不加载模型：

```bash
python -m unittest discover -s tests -v
```

在线脚本会产生真实 GPU 负载。请在维护窗口运行，并将本地结果放在被 Git 忽略的 `local/`：

```bash
mkdir -p local
python benchmarks/qualify.py --targets 260000 --concurrency 2 --out local/256k.jsonl
python benchmarks/qualify.py --targets 520000 --concurrency 1 --out local/512k.jsonl
python benchmarks/bench_mixed.py --out local/mixed.jsonl
python benchmarks/bench_decode.py --out local/decode.jsonl
python benchmarks/check_admission_live.py
python benchmarks/check_native_vision.py
```

两个 `check_*` 脚本的接口可以通过 `VLLM_BASE_URL` 设置；其他脚本使用 `--base`。视觉验证需要 DejaVu Sans Mono 字体，默认使用 Linux 的标准字体路径，也可设置 `VISION_TEST_FONT`。

## 结果与回滚

- [实测结果和适用边界](docs/RESULTS.md)：519885-token 冷输入回归、2K 小字、多图历史、拒绝与取消恢复；历史吞吐单独标注。
- [补丁机制和回滚](docs/RUNTIME-AND-ROLLBACK.md)：原文件备份、SHA 校验、恢复命令及版本边界。
- [脱敏后的机器可读结果](results/qualification-summary.json)：保留合成任务输出、计时和 token 数，移除私有路径、设备标识和请求 ID。

这些用例通过不等于任意输入永远不会 OOM，也不等于 24 小时稳定性或所有业务正确性认证。跨硬件、版本、模型或预算参数时需要重新跑容量与恢复测试。

公开仓库不包含模型权重、第三方运行时源码或其再许可。第三方组件遵循各自许可证；本仓库暂未指定额外的开源许可证。
