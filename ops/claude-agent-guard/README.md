# Claude Code + CC Switch + 本地 Qwen：循环保护与证据约束

部署日期：2026-12-07。作用于 Windows 客户端，不重启或修改 V100 推理引擎。

## 已确认的问题

用户提供的实际会话里，一条读取 CSV 状态的 Bash 命令重复 34 次，返回结果未变化。
模型说“停止轮询”后，同一次响应仍发出相同工具调用。请求均成功，有不同调用 ID。
约 14.5 万 token 是输入及缓存输入之和，不能把日志中的几十个未缓存 token 当成完整上下文。

因此该段日志证明存在模型工具循环；没有证明唯一根因是模型、量化、思考解析器或协议转换器。

## 先调研的现成方案

| 方案 | 已核对内容 | 本次取舍 |
|---|---|---|
| [claude-task-observer](https://github.com/mkarami313/claude-task-observer) | `skills/task-observer/scripts/loop_guard.py`，重复/失败检测、后台任务观察；PostToolUse 主要发提醒 | 提醒无法可靠停止本次已有的成功查询循环，未整套安装 |
| [grounded](https://github.com/Pinperepette/grounded) | README 中的循环检测、事实约束、读后再改等多种 Hook | 启发证据约束，但不全量安装跨项目写入限制 |
| [OpenClaw loop detection](https://docs.openclaw.ai/tools/loop-detection) | 运行时重复工具检测 | 可借鉴检测思路，不为此更换 Claude Code 工作流 |
| [Qwen Code issue #9450](https://github.com/QwenLM/qwen-code/issues/9450) | 按工具参数判断循环会误拦变化中的任务状态；讨论结果指纹 | 同时比较工具参数及实际结果，避免只按命令计数 |
| [vLLM issue #72149](https://github.com/vllm-project/vllm/issues/72149) | 2026-12-06 的 Qwen4 FP8 多轮工具循环用户报告 | 其引擎/量化/解析器与当前环境不同，不把报告当成本机根因或直接照搬 workaround |

上述属于调研，不是第三方软件的生产验收；实现为独立的 Python 标准库适配，没有执行下载的第三方代码。

## 部署行为

新增两类用户级 Hook，保留原来的 CC Switch 路由及鉴权配置：

- `UserPromptSubmit`：对当前识别为 Qwen 的会话注入短规则：实际证据优先、后台启动不等于完成、无证据不声称测试通过、无变化时停止轮询、遵守用户停止指令。
- `PreToolUse`：读取现有会话 JSONL。连续三次相同工具参数、相同结果后，拒绝第 4 次，并结束本轮；检测 A/B 等 2–4 步、重复三轮的相同参数和结果循环；连续 8 次工具错误后停止下一次工具活动。

输入比较去除 `description` 和 `timeout`，避免仅修改说明文字便绕过；不粗暴删除命令里的数字和空格，以免误认不同操作。
实际结果发生变化时放行。用户新一轮文字请求重置观察；成功的 Edit/Write 等文件修改重置观察，允许修改后复测。
工具调用和结果依 ID 配对，忽略不完整日志行。读取最多最后 16 MiB，观察最后 40 个已完成调用。
识别范围以最近响应模型为主，首次请求兼容 CC Switch 的 Qwen 显示名称映射。
不执行命令内容，不自动取消后台任务，不改当前会话文件。

保护一旦触发，会停止当前轮而非让模型继续换措辞重试。恢复需用户重新发出指令、审阅已有结果。
这适合防止无进展的重复活动；本来就要反复检查不变状态的工作也可能触发，应改用有截止时间的等待/完成通知。
Hook 异常时放行并记诊断，不替代正常的权限控制。

### 一个经过实测修正的细节

在本机 Claude Code 2.1.337 中，PreToolUse 只返回 `continue:false` 会结束本轮，**但当前工具仍可能执行**。
最终同时返回 `hookSpecificOutput.permissionDecision:deny` 和 `continue:false`。
真实验证中第 4 次调用返回工具拒绝，只有前三次执行，最终 `terminal_reason=hook_stopped`。
[官方 Hook 协议](https://code.claude.com/docs/en/hooks)说明了拒绝与停止字段。
没有安装会反复强迫模型继续的 Stop Hook。

## 验证与能力边界

- 17 项单元测试：重复与交替循环、变化结果放行、修改后复测、新用户轮次、其他模型、错误级联、部分日志、CC 别名及响应保留别名、安装幂等、选择性回滚。
- 真实历史回放：第一次候选拦截在北京时间 20:32:31；后续 28 个调用位置符合拦截条件。这是离线回放，**不是声称已经拦截了过去的请求**。
- 真实 Claude → CC Switch → V100：有意重复静态 printf，前三次成功，第 4 次被拒绝，当前轮结束。
- 正常工具调用成功返回 `GUARD_NORMAL_OK`。
- 虚构文件与测试结果探针：禁止使用工具时，模型明确表示无法确认文件存在或测试通过。首次规则加载的 CC 别名问题修正后再次验证。
- 本机历史日志的解析/检测实测约 28 ms；不是长时间性能基准。

证据规则是降低无依据断言的提示层措施；一次探针通过不能证明所有幻觉都消失。
结果指纹也不能证明工作已满足用户目标，无法阻止所有改写命令、变化输出或语义层循环。
不据此改变模型思考档位、采样或 GPU 配置，不声称提升模型本体的推理能力。

## 安装、日志与回滚

### 2026-12-08：时钟噪声导致漏检的修正

现场子任务日志中，同一条数据库统计查询每隔约 4–6 秒重复执行，业务输出不变，但末尾 `date +%H:%M:%S` 每次不同。旧版比较完整输出指纹，误把这类变化当作进展；主会话没有时钟后缀的重复查询则已有实际拒绝记录。

本次对结果指纹增加保守处理：仅在同一文本还有其他有效内容时忽略独立一行的 `HH:MM:SS`，不忽略业务字段中的时间、不删除记录数，也不处理纯时钟输出。支持字符串与 text 内容块。另在最近 8 次调用中检查同一操作最近三次结果，防止插入其他工具查询绕开检测；真实结果变化或成功文件修改后仍允许继续。

24 项单元测试通过。真实子任务日志末尾三次调用在归一化后结果相同；通过部署脚本的实际 stdin 入口回放，返回 `permissionDecision: deny` 与 `continue: false`。这属于离线回放验证，不代表此前已拦截全部历史循环，也没有启动新任务制造生产循环。

部署前保留脚本与完整 settings 备份（含凭据，仅用户目录内）：`~/.claude/agent-guard/settings-before-20261208-100532-171124.json` 和同时间戳 `agent_guard.before-*.py`。配置中已有 Hook 位置保持，只替换脚本逻辑；下一次调用原有 Hook 时即可使用。若当前客户端没有加载原有 Hook，需新开会话加载。

仅撤销这次算法更新可以从上述时间戳的 `agent_guard.before-*.py` 覆盖 `agent_guard.py`，不必恢复完整 settings，以免覆盖后来的路由和其他设置。不会终止已有后台任务，不修改 V100 模型、采样或显存配置。语义相近但命令完全改写的重复工作仍有漏检可能。

在当前仓库执行：

```powershell
python ops/claude-agent-guard/install.py
python -m unittest discover -s ops/claude-agent-guard -p 'test_*.py'
```

脚本部署到 `%USERPROFILE%/.claude/agent-guard/agent_guard.py`，配置为 `%USERPROFILE%/.claude/settings.json`。
每次安装前保存带时间戳的完整配置备份；备份含本地鉴权信息，留在用户目录，不提交仓库。
安装前检查配置是否被 CC Switch 同时修改，避免覆盖并发改动。新开 Claude 会话使用。
若未来 CC Switch 整体重写用户配置导致 Hook 消失，重新运行安装即可，不重复插入条目。

事件记录在 `%USERPROFILE%/.claude/agent-guard/events.jsonl`，仅含时间、会话哈希、工具名、规则注入/停止原因，不保存命令、提示词和工具结果。

```powershell
python ops/claude-agent-guard/install.py --rollback
```

回滚只删除此适配器的两个 Hook，保留其他 Hook 和后来修改的 CC 路由/模型设置。
不要直接用旧完整配置覆盖当前配置，否则可能覆盖用户后续切换的供应商。

原有的 V100 512K 上下文、准入保护、原图策略、每卡 220W 保持；本机 LiteLLM 4000 未恢复。
