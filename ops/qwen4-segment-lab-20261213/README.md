# Qwen4 分段复用离线实测

2026-12-13，双 V100 主机。使用现有 Qwen4 本地分词器、真实模板和合成对话。仅计 apply_chat_template(tokenize=True) 加会话作用域开销。未调用推理服务或使用 GPU。每档一次预热，随后交错交换先后，逐条比对完整 ID。普通历史每档 30 对，变体每档 12 对。耗时是配对样本各自的中位数，单位毫秒。

|历史|固定控制符单请求复用，原始→候选|限定会话复用，原始→候选|限定会话缓存占用 B|
|---|---:|---:|---:|
|12 轮 17343 tokens|13.01 → 7.69|12.96 → 1.53|98206|
|75 轮 113166|79.94 → 45.67|79.30 → 8.83|487088|
|200 轮 314391|217.40 → 126.29|215.10 → 23.42|1302102|
|315 轮 502071|342.15 → 200.35|340.41 → 36.71|2069116|
|75 次工具 114608|91.95 → 49.15|92.35 → 12.29|473280|
|单段大文件 111400|41.84 → 41.53|41.72 → 40.90|12386|

- 优先候选 [RequestControls](segment.py) 仅缓存本请求 14 种固定控制字符串，要求 allow_special 为真。请求结束清空，不需要会话标识。字典预算 16 KiB，工具变体实测 2448 B。不能复用用户正文或历史思考。
- [SegmentCache](segment.py) 按可信租户会话与 cache_salt 隔离，以进程随机密钥、完整 UTF-8 字节和 allow_special 标志计算 BLAKE2b 摘要。只留摘要和紧凑 uint32 ID，没有明文字符串。ID 可逆，仍应按敏感数据保护。ID 限 32768 个，片段限 65536 字符。special 复用 ≥128 字符的数据片段及短的模板片段。long 只缓存 ≥128 字符，31.4 万 token 时仅 214.43 → 110.34 毫秒，说明大量短模板片段值得优先消除。缓存每实例最多 4096 条、8 MiB，按 CPython sys.getsizeof 的容器与键值核算，300 秒一轮按访问清空。首次 long 实验条数上限 2048，实测最多 346 条。预算约束留存条目，不覆盖临时副本、模型、分配器与进程 RSS。
- 缺少可信会话 ID 时 SegmentCache 旁路。实际 1Cat 1.6.1 的 renderers/hf.py 通过 make_async/run_in_executor 执行模板。调用线程 ContextVar 不会自动传递，若试点，应在实际工作线程内包裹请求范围，在固定分词器实例上一次绑定回调。基准中切换绑定仅用于单线程对照。不能用客户端自报会话 ID 作为可信授权。模型或词表改变时应销毁旧实例。
- 通过高思考、工具 schema、工具参数、图片标记数量、文本修改、特殊词字面量、盐与跨会话隔离、返回列表修改、过期、两线程和强制驱逐测试。图片只测模板占位符，没有执行视觉编码。对话内容使用合成数据，未读取生产对话。结果不能解释为端到端加速。单段大文件超过上限，重算为预期行为。模型加载时 Transformers 对自定义 qwen4_moe 类型给出提示，所有断言通过。
- 原始计时见 [control.jsonl](control.jsonl)、[special.jsonl](special.jsonl)、[long.jsonl](long.jsonl)、[shapes.jsonl](shapes.jsonl)。时间数组第一个值是冷启动预热，不计入热中位数。

## 复现

在服务器实验目录执行。分词器源码 SHA256 前 12 位 e0c51e62841f，模板编码器 87779bb0f88d，词表 0962a705e31b。

```bash
cd /home/ubuntu/qwen4-segment-lab-20261213
env CUDA_VISIBLE_DEVICES= HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HOME=/home/ubuntu/qwen4-segment-lab-20261213/hf HF_MODULES_CACHE=/home/ubuntu/qwen4-segment-lab-20261213/hf/modules TMPDIR=/home/ubuntu/qwen4-segment-lab-20261213 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 NUMEXPR_NUM_THREADS=2 RAYON_NUM_THREADS=2 TOKENIZERS_PARALLELISM=false nice -n 15 taskset -c 29,30 /home/ubuntu/vllm-161-venv/bin/python -B bench.py --pairs 30 --policy control
env CUDA_VISIBLE_DEVICES= HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HOME=/home/ubuntu/qwen4-segment-lab-20261213/hf HF_MODULES_CACHE=/home/ubuntu/qwen4-segment-lab-20261213/hf/modules TMPDIR=/home/ubuntu/qwen4-segment-lab-20261213 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 NUMEXPR_NUM_THREADS=2 RAYON_NUM_THREADS=2 TOKENIZERS_PARALLELISM=false nice -n 15 taskset -c 29,30 /home/ubuntu/vllm-161-venv/bin/python -B bench.py --pairs 30 --policy special
env CUDA_VISIBLE_DEVICES= HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HOME=/home/ubuntu/qwen4-segment-lab-20261213/hf HF_MODULES_CACHE=/home/ubuntu/qwen4-segment-lab-20261213/hf/modules TMPDIR=/home/ubuntu/qwen4-segment-lab-20261213 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 NUMEXPR_NUM_THREADS=2 RAYON_NUM_THREADS=2 TOKENIZERS_PARALLELISM=false nice -n 15 taskset -c 29,30 /home/ubuntu/vllm-161-venv/bin/python -B bench.py --pairs 30 --policy long
env CUDA_VISIBLE_DEVICES= HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HOME=/home/ubuntu/qwen4-segment-lab-20261213/hf HF_MODULES_CACHE=/home/ubuntu/qwen4-segment-lab-20261213/hf/modules TMPDIR=/home/ubuntu/qwen4-segment-lab-20261213 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 NUMEXPR_NUM_THREADS=2 RAYON_NUM_THREADS=2 TOKENIZERS_PARALLELISM=false nice -n 15 taskset -c 29,30 /home/ubuntu/vllm-161-venv/bin/python -B shape.py --pairs 12
```
