# 1Cat-vLLM 1.6.1 双 V100 升级与验收（2026-12-10）

## 来源与选择

- 正式版：[v1.6.1](https://github.com/1CatAI/1Cat-vLLM/releases/tag/v1.6.1)，tag commit `2e4c06054278d186401ebf841c6216bf25ef8444`。
- CUDA 12.8 / CPython 3.12 wheel SHA256：`ce17a40c620246912aabbce92dd018ce70fb99dbfb408ac8c7f8acc3260bac5e`，下载后校验相同。
- 原环境 `/home/ubuntu/vllm-venv` 保留；候选环境 `/home/ubuntu/vllm-161-venv`。两个环境沿用原有 `.pth` 引入的 Comfy Torch 等基础依赖；没有升级共享 Torch、CUDA、驱动或系统包。
- `pip check` 的缺失可选依赖与升级前一致，未通过全量依赖安装替换已工作的 CUDA 环境。推理入口与实际功能另行在线验收。
- 原模型 `/home/ubuntu/models/Qwen4-35B-A3B-NVFP4` 未修改。官方 FP8 checkpoint 的 index metadata 报告总大小 60,156,564,986 bytes；官方高速结果主要为 TP4，不能视为 TP2 换 FP8 的收益承诺。优先保留 NVFP4 的显存空间用于长上下文与原图。
- DFlash2 候选使用 `RadixArk/Qwen4-35B-A3B-Dflash2` 的固定 revision `162f0a55c9d0649a91eaf7d4514df15f6c5c95c8`。草稿 safetensors 790,326,352 bytes，SHA256 `50dd263ecee4e8e8ec26c1a7c3d3b9630450305483c35cad2f4b60cb7ad3dc9d`，与 Hugging Face LFS metadata 相同。服务器不能直连 HF，实操通过本地下载、校验、SCP 传输并在服务器再次校验。

## 保留的运行约束

TP2；524288 单请求输入加输出窗口；四调度槽；589824 完整 token 准入预算；GMU 0.78；batch 4096；long prefill threshold 2048；原图与既有图片数量、像素及并发限制；high 思考和工具调用；220W/卡、HBM 1053MHz。

迁移 QSA 预热补丁和 SSE 单 reasoning 别名补丁。预热在 KV sizing 前保留约 502MiB/卡，数值误差检查约 `5.07e-7`；避免把旧版长上下文保护随 wheel 升级一起丢掉。

## 已通过的 MTP4 对照

相同固定短提示、temperature=0、seed=42、512 输出 tokens；每种模式顺序运行三次取中位数；C2 单轮测聚合吞吐。非思考仅为独立性能探针，没有关闭生产供应商的 high 思考。

| 指标 | 1.6.0 MTP4 | 1.6.1 MTP4 |
|---|---:|---:|
| high 单路 decode tok/s | 155.67 | 160.62 |
| high 单路首 token 秒 | 0.275 | 0.251 |
| high 两路聚合端到端 tok/s | 230.03 | 262.81 |
| 非思考单路 decode tok/s | 157.25 | 167.94 |

第一轮新版 benchmark 与 CC Switch 功能探针重叠，因此单独保留为 `candidate-with-client-probes.json`，不作为性能结论；全部功能探针结束后重新执行的独立 benchmark 用于上表。数字仅代表这组短合成提示，不外推到全部业务或原文输出一致性。

MTP4 功能验收：思考加最终答案、自动工具参数、本地 CC Switch 思考 SSE 和工具回填、2K 原图 OCR、八张不同 2K 历史图片、两路图片并发、第三路图片 429、图片期间文本可完成、像素/单图/数量 400、token 超额 429、第五请求 429、取消后恢复均通过。

| MTP4 长上下文检索 | 首 token 秒 | 结果 |
|---|---:|---|
| 259791 tokens 冷请求 | 34.83 | 三处随机标记正确 |
| 相同历史追加查询 | 1.74 | 三处标记正确 |
| 518869 tokens 冷请求 | 89.94 | 三处随机标记正确 |
| 相同历史追加查询 | 2.67 | 三处标记正确 |
| 约 260K 冷请求与短请求混合 | 长 36.91 / 短 2.51 | 两者正确；短请求先完成 |

## DFlash2-7 对照与选择

**最终采用：1.6.1 + 原 NVFP4 主模型 + DFlash2-7。默认 `/home/ubuntu/serve_vllm_tp2.sh` 已指向独立新环境，API 健康 200；原环境和新版 MTP4 配置均保留。没有删除其他模型。**

相同短合成提示和固定 512 输出，三次顺序单路测试、一次两路并发；没有与 CC Switch 功能探针重叠。

| 指标 | 原 1.6.0 MTP4 | 新 1.6.1 MTP4 | 新 1.6.1 DFlash2-7 |
|---|---:|---:|---:|
| high 单路 decode tok/s | 155.67 | 160.62 | 183.54 |
| high 单路首 token 秒 | 0.275 | 0.251 | 0.140 |
| high 两路聚合端到端 tok/s | 230.03 | 262.81 | 248.41 |
| 非思考单路 decode tok/s | 157.25 | 167.94 | 203.40 |

DFlash 的 high 单路比原版约快 17.9%，首 token 延迟约降 49.1%；两路吞吐比原版约高 8.0%，但比新 MTP4 约低 5.5%。按当前交互使用优先单路和首字表现，同时保留 `serve.mtp.sh` 及其完整验收档案，持续多用户并发可重新选 MTP4。不得把官方 TP4 的 800 tok/s 宣传数字作为本站 TP2 的实测结果。

DFlash GPU KV 报告容量约 768052 tokens（MTP4 862602）；现有准入预算仍为 589824，未因新增草稿放大准入。KV dtype 仍为 float16，没有启用 FP8/INT8 KV，也没有换目标模型精度。

同一长文的 DFlash 检索：259791 tokens 冷首字 34.87 秒、热追加 1.39 秒；518869 tokens 冷首字 89.95 秒、热追加 2.45 秒，所有指定随机标记正确。与本轮新 MTP 的冷首字相近；旧版本历史 512K 测试不是本轮配对基线，不据此声称固定百分比的冷预填提升。

扩展高思考长请求：518868 输入 tokens、持续输出 512 tokens，其中 usage 报告 250 thinking tokens，SSE 同时收到思考和正文；本次冷首字 91.53 秒，decode 203.36 tok/s，结束正常。它是单个长合成提示的生成性能与稳定性检查，不是全长语义质量或所有请求永不 OOM 的证明。

扩展两路独立长请求：259809 / 259798 输入 tokens，首字 64.70 / 66.14 秒，两个请求各自的三处随机标记全部正确。长短混合、四槽/预算拒绝、八张不同 2K 图片、两路图片并发与取消恢复也通过；最后重新执行本地 CC Switch 测试，SSE 有 thinking 与 text，工具回填正常结束。两卡不可纠正 volatile ECC 均为 0，候选日志未发现 OOM、NaN、ERROR 或 Traceback。

首页将原先写死的“MTP 接受”改为通用“投机接受”，避免将 DFlash 计数误标为 MTP；只改显示文字，原页面备份在现场升级目录。完整聚合数据见 [summary.json](evidence/summary.json)，旧版与新版 MTP 对照见 [mtp-summary.json](evidence/mtp-summary.json)，客户端验证见 [cc-thinking.json](evidence/cc-thinking.json)，代码和制品指纹见 [candidate-manifest.json](evidence/candidate-manifest.json)。

## 备份与回滚

现场目录 `/home/ubuntu/upgrade-1cat-20261210` 保留 wheel、原 launcher、原准入文件、依赖清单、补丁哈希、完整合成测试证据与 MTP 对照归档。原 1.6.0 包环境未覆盖。

回到原 1.6.0：

```bash
python3 /home/ubuntu/upgrade-1cat-20261210/switch.py --rollback
```

脚本只处理明确匹配两个 vLLM 环境入口的 API 主进程，等待正常退出后启动原 launcher；若默认 launcher 被此次操作之外的内容改变，拒绝覆盖。回滚需要重新加载模型和计算图，不承诺秒级恢复。

切换阶段有独立 30 分钟验收期限 watchdog；最终验收标记 `ACCEPTED` 后退出。它只覆盖本轮切换过程，不是常驻健康管理服务。
