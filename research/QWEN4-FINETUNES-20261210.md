# Qwen4 社区后训练／去拒答版：双 V100 + 1Cat-vLLM 筛选

检索日期：2026-12-10，Asia/Shanghai。目标是用户现有双 V100 + 1Cat-vLLM，不是单卡部署。范围为研究、下载、离线文件检查，以及用户随后授权的服务器文件暂存；未更换运行模型、启动候选推理或重启服务。

## 结论

优先下载并评估 `nokeepai/Qwen4-35B-A3B-Unbound-NVFP4` v1.2；低改动去拒答路线的备选是 `benthecarman/Qwen4-35B-A3B-uncensored-NVFP4`。没有找到足以证明其中某个在编程、工具使用、长上下文和视觉上综合最强的独立统一评测。

“去拒答权重编辑”与“SFT／LoRA／RL 后训练”不同。很多 Abliterated / Heretic 模型只是闭式权重编辑，不能把它们统称为经过能力训练的增强版。

## 实际环境与兼容标准

- 本次只读查看启动文件：`1Cat-vLLM 1.6.1`，TP2，524288 上下文，四个准入槽，DFlash2-7；不是上一份审计时的 1.6.0 + MTP4。
- 当前主模型：`/home/ubuntu/models/Qwen4-35B-A3B-NVFP4`。
- 生产模型配置为 `Qwen4MoeForConditionalGeneration` / `qwen4_moe`，量化方法 `modelopt`。
- 当前检查范围：标准 HF safetensors + 相同架构 + 现有 SM70 NVFP4 路径能解释的布局。Blackwell 原生 W4A4 的宣传不能作为 V100 兼容证据；V100 依赖 1Cat 的专用实现。
- 完整下载后离线检查：Unbound 的 124267 个张量名称、dtype 和 shape 与生产模型完全相同，无缺失或新增；规范化 schema 的 SHA256 同为 `91c1db21993b641faac2ee6afab4e2ba6d6b92e0672a544e842f0ba0fc5134d8`。`config.json` 逐字节相同。
- tokenizer 存在行为差异：生产版本遇到未知 `apply_chat_template` 参数时抛出 `TypeError`，候选改成记录 warning 后忽略；另有 logging 和注释变化。差异保存到 `ops/model-research-20261210/evidence/tokenizer-diff.patch`。试载前须审核兼容性，不盲目替换已有参数校验行为。
- 文件布局兼容只证明值得试载，不证明模型已在本机通过加载、512K、视觉或 DFlash2 验收。社区页面的“vLLM 支持”不能代替本机验收。
- 首次检查服务器磁盘 `/` 可用约 26GiB，不足容纳新候选；本机 D 盘可用约 489GiB，因此先下载到 D 盘独立目录。用户随后清理服务器，复查可用 57054912512 字节（约 53.1GiB）。

## 候选

| 模型 | 变更性质与已有证据 | 筛选判断 |
|---|---|---|
| [Unbound v1.2 NVFP4](https://huggingface.co/nokeepai/Qwen4-35B-A3B-Unbound-NVFP4) | 作者说明有后训练及可复现 LoRA 工件；标准 ModelOpt NVFP4，保留视觉、PLE、1207 MTP；提供代码、工具和多语评测 | 首选下载候选；作者自测，待本机运行验收 |
| [benthecarman uncensored NVFP4](https://huggingface.co/benthecarman/Qwen4-35B-A3B-uncensored-NVFP4) | 作者称只合入 100 个 attention 张量编辑，其他张量保持量化上游；工具和代码有对照评测 | 低改动备选；不是能力训练增强，待本机运行验收 |
| [Heabsy uncensored NVFP4](https://huggingface.co/heabsy/Qwen4-35B-A3B-Uncensored-NVFP4) | 自家比较报告强调低 KL 漂移，提供工具、GSM8K、MMLU-Pro；作者明确未做 agentic coding／长上下文能力评测 | 保守去拒答候选，不足宣布最聪明；需核对完整文件布局 |
| [yanauto Heretic NVFP4](https://huggingface.co/yanauto/Qwen4-35B-A3B-Heretic-NVFP4) | 英中定向编辑 attention 和部分专家；提供中文测评；NVFP4 页较多结果实测于 Dense8 + Infernix | 中文方向备选，不能把另一导出格式的结果算作本机成绩 |
| [ressl uncensored NVFP4](https://huggingface.co/ressl/Qwen4-35B-A3B-uncensored-NVFP4) | 提供量化版本自身的能力／拒答测量；也报告 MMLU-Pro 相对 base 下降 | 有证据但存在能力取舍，不优先下载 |

表中下载体量大致均为 47GB 档。不同作者的 HumanEval、MMLU 或 BFCL 数字，因 thinking、采样、子集、格式、模型精度、grader 不同，不能直接排成统一名次。

Unbound 作者报告 v1.2 BF16 HumanEval 为 159/164、BFCL 子集 95/100；这些是父模型自测，不是本次下载的 NVFP4 在 V100 上的成绩。长上下文 SWE-bench 数据明确对应 v1.0，且是固定小样本及多次运行汇总，不是 v1.2 的完整官方 500 题榜单成绩。

## 找到的榜单及可信范围

1. [unboundBench 排行榜](https://nokeep.ai/labs/bench/leaderboard/) 与[方法说明](https://nokeep.ai/labs/bench/method/)：侧重敏感请求交付、拒答、说教和误拒。作者也发布 Unbound，页面披露利益冲突；不是独立的 Qwen4 编程模型排行榜。榜单与模型卡快照可能更新不同步，比较时必须固定版本。
2. [Heabsy 比较表](https://huggingface.co/heabsy/Qwen4-35B-A3B-Uncensored)：同一作者对多个 BF16 及 NVFP4 去拒答模型做同口径对比，侧重拒答及分布漂移。作者与参评模型有利益关系；低 KL 不是高能力评分。
3. [Caliper Bench 的 orcarouter thinking 条目](https://caliperbench.com/m/qwen4-35b-a3b-abliterated-orcarouter-thinking/)：独立社区的创作／角色扮演测评，可作为对应能力旁证，不能代表 coding、工具调用和 512K 能力，且该条目关联 GGUF 工件。
4. [truthcoder/abliterated-llm-benchmarks](https://huggingface.co/datasets/truthcoder/abliterated-llm-benchmarks)：个人实测记录，可筛选候选；作者明确不是 leaderboard-grade benchmark，硬件、运行器、重试和上下文配置混杂，不能据此宣布综合冠军。

本轮未找到同时覆盖这些 Qwen4 微调权重、使用一致评测设置、并验证双 V100 + 1Cat-vLLM 的独立通用榜单。

## 不纳入直接部署推荐的项目

- [LeanQwen GGUF](https://huggingface.co/headroomlabs/LeanQwen-35B-A3B-GGUF)：方向很契合减少 Agent 空转；作者说明成绩来自 BF16 + 未合并 LoRA 的 vLLM 服务，而发布的 GGUF 只做过 llama.cpp smoke test。当前没有证据证明其公开工件可直接在我们已安装的 1Cat 1.6.1 路径完整运行，因此不列为满足条件的候选。
- [AjelixAI NVFP4](https://huggingface.co/AjelixAI/Qwen4-35B-A3B-NVFP4)：主要是后训练量化，不是软件工程能力微调；还将 attention 改为 MXFP8、采用 `modelopt_mixed`，文档要求 Blackwell。不能仅凭“NVFP4”名称当作当前 SM70 路径兼容。
- 仅提供 MLX、Basalt、Strata 特制包或自定义执行架构的发布，不作为当前 vLLM 可直接使用的权重推荐；未来另行移植不算已支持。

## 下载工件与回滚

- 仓库：`nokeepai/Qwen4-35B-A3B-Unbound-NVFP4`。
- 固定提交：`d1d4a69ad6098e41ed89793d7543860f09dcd5be`，模型卡标示 v1.2。
- API 文件总大小：46920534776 字节，约 46.92GB / 43.70GiB。
- 11 个 safetensors 分片大小合计 46877915804 字节，其余为 tokenizer、处理器、配置、许可证和说明。
- 本机目录：`D:/AI-Models/Qwen4-35B-A3B-Unbound-NVFP4-d1d4a69a`。
- 可复现下载脚本：`ops/model-research-20261210/download_candidate.py`。下载所有仓库文件，不执行模型 Python 代码。每个文件按 Hub LFS SHA256 或 Git blob SHA1 验证，结果写入目录内 `DOWNLOAD-VERIFICATION.json`。
- 本机下载已完成，35 个发布文件全部哈希匹配，状态 `complete_verified`；项目内保存了校验记录 `ops/model-research-20261210/download-verification.json`。
- 未覆盖原模型、未改软链接、未更改服务参数，无生产切换需要回滚。后续验收也应使用独立模型目录，保留原始启动配置。

### 用户授权的服务器暂存

- 目标目录：`/home/ubuntu/models/Qwen4-35B-A3B-Unbound-NVFP4-d1d4a69a`。
- 为避免完整复制后仅剩约 9.4GiB 空间，先对生产模型 5 个 PLE 分片计算 SHA256：与候选发布哈希全部一致，记录在 `ops/model-research-20261210/production-ple-hashes.json`。
- 仅这些已确认相同、按不可变权重使用的分片采用硬链接复用，约 20.48GB / 19.07GiB；其他文件传入新目录，预计实际新增约 26.44GB / 24.62GiB。不会写入或覆盖原模型文件；后续维护也应通过临时文件加 rename 更新，避免原地修改共享 inode。
- `stage_on_v100.py --wait` 等待本机全部文件哈希校验完成、离线布局检查通过，再进行 SFTP 断点传输；传输使用 `.part` 临时文件，完成后在服务器再次逐文件校验，状态写入 `STAGING-SOURCE.json`。
- 传输前检查并保留至少 15GiB 磁盘余量；本机完整副本保留。服务器暂存不启动推理，不自动切换生产服务。
- 最终已完成：服务器 35 个发布文件全部哈希匹配，`STAGING-SOURCE.json` 状态为 `complete_verified`；复用 5 个 PLE 分片，磁盘剩余 30614208512 字节（约 28.5GiB）。证据保存到 `ops/model-research-20261210/server-staging-verification.json`。没有遗留传输 `.part` 文件；现有 8084 `/health` 返回 HTTP 200。候选尚未运行验收。
- 普通大文件下载发生读超时后，可由 `resume_missing_ranges.py` 使用有限长度的 HTTPS Range 请求继续未完成的顺序下载，并校验分片 SHA256；不混用 Xet 随机写入的残片。原 Xet 残片已改名保留，不参与恢复。

## 后续运行验收条件（本次没有执行）

1. 在可中断的维护窗口试载，保持现有量化后端和已验证的显存余量；不能照搬作者的 Blackwell 启动参数。
2. 开启 high thinking，验证 reasoning 流式字段、工具调用格式、历史思考恢复和 tokenizer 兼容性；保留已修复的客户端兼容行为。
3. 对照原模型，用固定任务和统一输出预算比较代码单测、工具参数、重复调用次数、任务成功率、首字延迟及 decode 速度。
4. 验证 256K／512K 和长短并发、准入拒绝、原图像素预算、视觉 OCR；模型原生 1M 上限不等于本机已可运行 1M。
5. DFlash2 的草稿模型不是为该微调权重专门训练的；即使张量兼容，也需要测接受率、吞吐、长时稳定性及验证采样语义。
6. 若这些检查不通过，就不能把候选列为满足用户条件的生产版本。
