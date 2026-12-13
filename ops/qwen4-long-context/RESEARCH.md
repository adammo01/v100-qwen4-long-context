# Qwen4 长上下文方案与权重格式核查

日期：2026-12-05。机器：双 V100-SXM2-32GB，模型 Qwen4-35B-A3B-NVFP4，1Cat-vLLM 1.6.0。

## 现成方案

[1Cat-vLLM 1.6.0 发布说明](https://github.com/1CatAI/1Cat-vLLM/releases/tag/v1.6.0) 提供 Qwen4、RAM-PLE、原生 MTP4 和 DFlash2 的 SM70 路线。完整参数示例主要是 TP4，不能把其 8192 分块、显存预算或吞吐数据直接用于本机 TP2。

模型配置 `text_config.max_position_embeddings=1048576`，与 [Qwen 官方配置](https://huggingface.co/Qwen/Qwen4-35B-A3B/blob/main/config.json) 相符。256K/512K 属于模型声明的原生范围，不需要为此额外添加 YaRN。但模型声明的长度不能替代引擎正确性、显存与性能验证。

本机路线保留 TP2、FP16 计算、RAM-PLE、QSA cuBLAS、前缀缓存及 MTP4，以 0.78 的显存预算和显式 prefill 分块建立基线，再验证 512K。没有更换 GPU 驱动、超频、修改模型权重或静默减少注意力 top-k。

## 对旧 QSA OOM 归因的修正

安装文件：`/home/ubuntu/vllm-venv/lib/python3.12/site-packages/vllm/models/qwen4_exp/nvidia/ops/qsa.py`。
SHA256：`acf6280c328dec3d30f981f59116adc50f8328eb82e3b77fd800689330aa842d`。

内部 `_qsa_mqa_cublas` 确实分配 `rows × columns` 的 FP32 输出，但调用方 `qsa_select_paged_tokens`：

1. 根据有效序列长度和压缩比限制 `score_columns`；本机模型 `indexer_compress_ratio=4`。
2. 使用 `logits_bytes = min(128 MiB, 2 * score_tile_mib)` 计算 `rows_per_chunk`。
3. 对 `q[row_slice]` 分次调用 cuBLAS。

因此旧报告直接用整个调度 batch 乘原始 token 长度，推导十几 GB 无上限打分输出，并宣称 512K 与快路径互斥，证据不成立。这不是对历史 OOM 的新根因判定；完整显存峰值还包括分数临时张量、缓存、激活、图及其他工作区。需要用实际请求验证，而不是仅凭这一函数认定安全。

[上游 QSA 源码](https://github.com/1CatAI/1Cat-vLLM/blob/v1.6.0/vllm/models/qwen4_exp/nvidia/ops/qsa.py)。本机原文件已备份，本次未打 QSA 内核补丁。

另有 [Qwen3.8 长检索随分块边界改变的历史报告](https://github.com/1CatAI/1Cat-vLLM/issues/1003)。它不是本机 Qwen4 已发生的故障，但说明只测吞吐不足以验收长上下文。本项目的验收包含不同位置的精确随机值检索，并保存原始答案。

## 去限制版是否有适合 vLLM 的格式

已通过 Hugging Face API 固定修订，并下载 config 与 Safetensors 索引进行比较，没有下载或替换权重。详见 `evidence/model-metadata-20261205.json`。

| 候选 | 修订 | 结构核查 | 公开运行验证与限制 |
|---|---|---|---|
| [Kitani NVFP4](https://huggingface.co/kitaniai/Qwen4-35B-A3B-Uncensored-NVFP4) | `1f035c5491ca519bee0a4d1df515883cd082c9bc` | 配置与本机完全一致；124267 个张量名称一致；保留 31 个 MTP 和 138 个 PLE/ngram 条目；约 46.86 GB | 模型卡报告 H100 TP2 + SGLang 测试，Apache-2.0；本机 V100/1Cat 加载与质量未验证 |
| [DealignAI NVFP4](https://huggingface.co/dealignai/Qwen4-35B-A3B-UNCENSORED-NVFP4) | `d5c7e9e04dd78be803bea6836f82159aa1dc822e` | 张量名称集合一致；配置只在 transformers_version 上不同；ModelOpt MIXED_PRECISION、NVFP4 + FP8 | 模型卡声明 Blackwell 上支持 SGLang/vLLM；自定义社区许可证；本机未验证 |
| [OpenUncensored BF16](https://huggingface.co/blog/OpenUncensored/qwen4-35b-a3b-uncensored) | 未固定权重修订 | 发布方提供官方 vLLM 启动方式 | 不是当前部署的 NVFP4 包装，不能把 BF16 权重显存需求视作相同 |
| [Shockem Basalt](https://huggingface.co/Shockem/Qwen4-35B-A3B-Uncensored-NVFP4-Basalt) | 未下载 | 单个 `.basalt` 包，不是本次 Safetensors 加载路线 | 文件名带 NVFP4 不意味着可交给 vLLM；本轮排除 |

结论：有适合进一步验证的去限制版 Safetensors NVFP4，Kitani 的元数据兼容基础最直接。但张量名称/config 相同不等于内容、形状、量化尺度、模型能力和 SM70 运行都已通过验证。模型卡中的拒答比例也不是本项目实测；“Uncensored”不是行为保证。

本轮保留原版模型，以免同时改变模型和运行参数导致性能/正确性结果无法归因。系统盘现有空间约 33 GiB，小于完整候选权重体积，也不直接下载重复的 43.6 GiB 检查点覆盖生产盘。

## 可复现工具

- `qualify.py`：服务器分词计数、三位置随机检索、冷请求、缓存追加、空闲后追加及并发请求；保存 SSE 完整性、usage、健康状态、遥测和答案。
- `bench_decode.py`：固定 512 输出 token 的 1/2/4 路短输入基准，分开记录端到端聚合吞吐与客户端估算 decode 速度。
- `inspect_models.py`：仅抓公开元数据，固定模型修订，不下载权重。
- `launch.sh`：独立参数入口，清除继承的 PyTorch allocator 配置，保持原有功能及 `MTP=0` 的兼容开关。
- `snapshot.py`：留存启动参数、模型 API、健康、显存/ECC和脚本哈希，排除环境变量与 API key。

检索是合成负载，不能证明全部业务能力不退化；固定长度生成的速度也不等于实际编码任务的正确性。最终选择与实测数据另见结果记录。
