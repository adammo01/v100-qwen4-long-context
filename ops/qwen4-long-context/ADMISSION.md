# 8084 请求准入（2026-12-06）

> 最新视觉策略见 [NATIVE-VISION.md](NATIVE-VISION.md)，优先于下文早期验收：取消缩图、最多32张/每图4194304像素/全对话33554432像素、2条带图并发，全局预算589824，每条带图额外预留131072。以下655360预算及4图缩图策略属于早期部署记录。

在原生 ASGI middleware 中，使用同一服务 `/tokenize` 的分词和聊天模板计数，送入引擎前检查：

- 输入 + 请求的最大输出不得超过 524288；超限返回 HTTP 400。
- 最多接收 4 条请求（包括正在分词的请求）；第 5 条返回 HTTP 429。
- 所有已接收请求的预留总量不超过 655360 tokens；每条按输入 + 最大输出向上取整到 1024，再增加 8192 余量。容量不足返回 HTTP 429、`Retry-After: 5`，不进入引擎队列。
- 未提供输出上限时显式设置为 4096。短输入但申请几十万输出的请求也会消耗相应预算。
- SSE 流结束、错误或取消后在 finally 释放预留；分词失败不放行。使用单 API 进程，不能直接横向增加 API worker。

这是保守的 token 预算，并非实时显存测量。文本准入版实测 KV 容量约755766；限制图片处理规模后的视觉版启动预估为844796 tokens（每卡9.76GiB KV）。准入预算仍固定655360，并保留此前QSA预热修复。它防止已知的长度和并发超量，不保证消除所有kernel、驱动或其他进程导致的OOM。

**不扣除共享前缀或缓存命中**，因此当前策略可接收双路 256K 或单路 512K 加短请求；四路独立短请求也可接收。此前实测四路共享 512K 的引擎能力仍在，但新准入策略会保守拒绝第二条 512K，即便它们共享前缀。不能将此前四路共享测试视为新策略仍会放行。

当前支持 `/v1/chat/completions` 文本和图片、单个字符串 `/v1/completions`，n=1。音视频、best_of/beam 扩展和 Responses 等未计费生成入口拒绝，避免绕过预算。工具定义、模板参数参与分词。工具调用行为本轮未新增业务验收。

图片保护：一条请求最多4张（包含历史消息），同时最多1条带图请求；其他带图请求429，文本仍能并发。支持HTTP(S)地址和base64 data URL，每张下载最多8MiB、原始最多40MP、长宽比不超过16:1。服务器自动保持比例缩小到最多262144像素、最长边1024，并转成同一份PNG供分词和推理使用。处理器的size固定为max262144/min65536，客户端不能提高上限。实际视觉token通过同一多模态处理器计数，带图请求额外预留32768 token容量余量。图片编码batch=1。细小文字可能因缩图损失，应裁剪关注区域后再传。

部署文件：任务目录 `admission_guard.py`，启动参数 `--api-server-count 1 --middleware admission_guard.AdmissionGuard`，由启动脚本设置 PYTHONPATH。无需修改 vLLM 包或模型。只在已验证的 512K/4槽/GMU0.78/655360预算配置启用；其他配置启动前明确报错，避免沿用失效预算。

测试：`python -m unittest test_admission_guard -v` 验证 token 预算竞争、长度拒绝、取消释放、槽位和认证失败不放行。`check_admission_live.py` 验证真实 HTTP 400/429、取消后可接收请求及健康状态。

已部署并完成真实 HTTP 验收，证据在 `evidence/admission-live-results.json`：35输入+524287输出返回400；已预留408576时，另需309248返回429；四个流占位时第5条返回429；关闭占位流后普通请求200、健康200。结束时running=0、waiting=0，双卡volatile ECC均0。新引擎PID599617，仍为每卡8.72GiB KV / 755766 tokens。验收没有生成几十万输出，使用流取消来检验预留和释放；长输入检索能力沿用此前已完成的引擎验收。

文本准入部署前启动脚本SHA256：`d2939ade847590cdd530223768cd20142621b5fabababf4b5ab1353f285e6f5d`，已核对与备份一致；文本准入版：`388a8e5bc70dd4e93c0ed4fc579b07b724317b7bf7fe217342575f36bd1a99ee`。文本验收日志：任务目录 `engine-admission.log`。后续视觉版日志 `engine-vision.log`，验收脚本 `check_vision_live.py`，证据 `evidence/vision-live-results.json`。

仅回滚视觉改动：正常停止当前模型，恢复 `~/serve_vllm_tp2.sh.bak-before-vision-20261206`，同时把任务目录 `admission_guard.before-vision.py` 恢复为 `admission_guard.py`，再启动。这样回到已验收的文本准入版；需要同时恢复这两个文件。

视觉版已于2026-12-06部署并验收，当前API进程PID610244，端口仍8084。单图（原始2048×2048）自动缩图后识别红圆正确，端到端0.93s；四图按顺序识别红圆、蓝方、绿三角、黄圆正确，端到端1.66s，实际prompt_tokens=1075。带图流运行期间纯文本17×23返回391（0.32s）。5图400、第二条带图429、取消后再次看图200、health200。文本超长400、token预算429、第5路429及取消释放回归也全部通过。单元测试3项通过。结束时running/waiting均0，双卡volatile ECC均0，日志未发现OOM/EngineDead/Traceback。证据为`vision-live-results.json`及`admission-after-vision.json`。本次为合成图形识别及保护回归，没有新增512K长文混合图片或复杂OCR验收。

视觉版启动脚本SHA256：`78eceed549640c38c1e93faf7622bd06c8061f09a073abec5ece6290e86f3b9e`，middleware SHA256：`15a062177bcb8c2a3965918d09e84c2017799c5a063b68a63380227cb24b41bb`。

回滚：先确认请求结束，正常停止 tmux 中模型，恢复 `~/serve_vllm_tp2.sh.bak-before-admission-20261206` 到 `~/serve_vllm_tp2.sh`，再按原 tmux 方式启动。也可使用 `ADMISSION_GUARD=0 ~/serve_vllm_tp2.sh` 明确关闭准入。两种方式都需要重启引擎，保留原 QSA 预热修复；原文件未被覆盖删除。
