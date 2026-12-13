# 双 V100 长历史请求准备优化

## 2026-12-13 上线记录

09:40（上海时间）切换完成，1Cat-vLLM 1.6.1 通过验收。原服务正常退出，重载约 5 分 43 秒，期间暂停切换脚本的超时计时，健康检查恢复后继续。冷编译耗时 130.52 秒。后续脚本把等待上限从 5 分钟调到约 8 分钟，保留进程退出检测和失败回滚。8770 与启动日志均报共享池等效容量 768052，单请求 524288，聚合准入预算 589824。双卡各限 220 W。

- 实机高思考、自动工具、2K 原图 OCR、8 张原图、像素和上下文超限、总预算和第五路拒绝、断连释放通过。[两轮 SSE 测试](stream_live.py) 两次均只有 reasoning_content 一个思考字段、正文正确且收到结束标志。第二轮未回传思考，独立计数 70，实际输入 141。
- 使用 qualify.py 的 --targets 519000 --seed 2026121001 --warm，对照 12 月 10 日同输入的 candidate-long.jsonl。冷、热请求各一条，文档三处随机值均检索正确。该检索测试逐请求关闭思考，无多轮助手历史，不能测出多轮前缀哈希加速。两次运行的并发和输出长度有差异，耗时仅作观察。

|输入|12 月 10 日首字|此次首字|此次总耗时|
|---|---:|---:|---:|
|518869，冷|89.948 s|88.341 s|88.705 s|
|518887，热|2.445 s|2.273 s|2.605 s|

热请求缓存命中 518144 个 token。冷请求期间插入短高思考请求，1.811 秒答对，观测到两路并发，零抢占，未记录 OOM 或引擎错误。服务器工作目录内保留 switch.log、live-long.jsonl、mixed-result.json、stream-summary.json、admission-live-results.json 和 acceptance.json。

适用于 2026-12-13 备份的 1Cat-vLLM 1.6.1 和原有单 API 进程准入中间件。补丁由 [prepare.py](prepare.py) 在独立目录生成，校验原始文件 SHA-256。只改两份 Python 文件，沿用 512K 单请求、589824 聚合预留预算、4 槽、原图像素限制、DFlash2-7 和既有推理配置。

- 恢复历史助手回复时复用 BLAKE2b 前缀状态。每次编辑最多影响当前哈希范围以后的 token，若下个位置回退则从零重算。只在请求内修改私有列表，保留历史思考、盐、工具参数、边界和图片范围检查。
- 聊天路径跳过中间件之前嵌套的 /tokenize 请求。通过 ASGI scope 传递进程内回调，在完成历史恢复、模板、图片处理和 token 替换后，采样和引擎调度前同步预留。计算时仍计入请求的输出上限、向上取整和余量。原有 finally 负责释放。独立 /tokenize 不变，普通文本补全以及缺少配套聊天钩子的版本沿用原预检。图片先预留像素和视觉槽，再计入最终 token 预算。
- 旧预检可能低估恢复后的长度。314229 token 样本原计数 312939，预算从 322560 调整为 323584。接近上限的请求可能更早返回 400 或 429。没有提高物理 KV 容量或更改 GPU 算子。

## 验证边界

[check.py](check.py) 比较修改前后每个 token 和图片位置，并验证并发、取消和预算回收。[integration.py](integration.py) 调用真实聊天处理函数，用模拟渲染结果和历史补齐验证调度前 200、400、429 分支。[check_switch.py](check_switch.py) 在临时文件上核验替换、恢复和检测漂移。

[paired.py](paired.py) 使用本机 Qwen4 分词器、高思考模板、真实准入中间件和历史恢复代码，模拟内部 HTTP 分词响应与引擎入口。预填全部历史助手缓存，交错更换先后顺序，每档预热一对，计时 30 对。逐次比对最终 ID 和释放情况。合成代码任务不包含网络、代理、实际路由解析、图片处理、排队或 GPU 生成。缓存不命中时收益会变小。真实首 token 和任务完成时间须上线后另测。

[原始配对数据](paired30.jsonl) 的耗时单位为毫秒，P95 取有序的第 29 个样本。

|轮次|最终 tokens|原始 P50 / P95|候选 P50 / P95|中位数比|
|---:|---:|---:|---:|---:|
|12|17181|45.95 / 47.0|21.60 / 22.6|2.13×|
|75|113004|503.25 / 505.0|103.35 / 104.2|4.87×|
|200|314229|2707.15 / 2815.8|270.10 / 295.4|10.02×|

## 切换和回滚

服务器工作目录为 `/home/ubuntu/qwen4-fastpath-20261213`。原始文件位于 `before/`，不提交到 Git。重建时从 [prepare.py](prepare.py) 的 LIVE 路径复制原始三份文件并保留权限。将 [准入测试](../qwen4-long-context/check_admission_live.py) 和 [功能测试](../upgrade-1cat-161/acceptance.py) 复制到工作目录，把功能测试的 STATE 改为 `Path(__file__).resolve().parent`。该目录已备好这些文件。

```bash
cd /home/ubuntu/qwen4-fastpath-20261213
PY=/home/ubuntu/vllm-161-venv/bin/python
python3 prepare.py
python3 check_switch.py
python3 switch.py check
HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES= "$PY" integration.py
HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES= "$PY" check.py
HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES= "$PY" paired.py --repeats 30
```

维护窗口内暂停外部请求后执行以下切换。脚本核对旧进程、文件、空闲指标和完成计数。10 秒空闲检查不能阻止新流量。重载会清空进程内思考缓存和 GPU 热缓存，第一批长请求可能较慢。启动或验收异常会尝试恢复原 1.6.1，外部强杀和机器断电不在自动恢复范围内。

```bash
tmux new-session -d -s qwen-rollout 'python3 -u switch.py apply > switch.log 2>&1'
```

检查 switch.log 中的 ACCEPTED、8084 健康、8770 引擎容量与吞吐、错误计数和推理日志。验收包含工具、高思考、2K 原图、8 张历史、像素和上下文拒绝、并发与断连。另测流式思考和正文、长短混跑与 512K 检索。手动回滚同样需要空闲窗口，执行 `python3 switch.py rollback`。脚本仅替换指纹匹配的两份文件。
