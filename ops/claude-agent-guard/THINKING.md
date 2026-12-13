# Qwen 思考模式修复（2026-12-08）

## 实测与修改

防循环提交 `5f9cf8c` 没有修改模型或思考设置。但检查发现，仅设置 Claude 客户端 effort 不足以保证这条 OpenAI Chat 转换路径实际启用 Qwen 思考。

同一道合成短题，修改前通过 CC Switch 发送 `thinking: enabled` 只返回 text；8084 直接请求未指定模板参数也只返回正文；显式传 `chat_template_kwargs.enable_thinking=true`、`reasoning_effort=high` 则返回非空 reasoning。这些只是探针表现，不将“没有思考输出”推论成所有历史请求都没有内部思考。

已在当前 Claude 本地 Qwen 供应商的 `meta.localProxyRequestOverrides.body` 中设定：

```json
{
  "chat_template_kwargs": {"enable_thinking": true, "reasoning_effort": "high"},
  "reasoning_effort": "high",
  "include_reasoning": true
}
```

客户端 `~/.claude/settings.json` 添加 `alwaysThinkingEnabled: true`。不删除现有 Hook、路由、鉴权或其他模型设置。该供应商即使收到客户端关闭请求，也覆盖为开启；仅作用于经过该供应商的请求，不改变绕过 CC Switch 直连 8084 的其他客户端默认值。

使用 CC Switch 自带请求覆盖，不新增代理。上游实现参考 [ProviderMeta](https://github.com/farion1231/cc-switch/blob/main/src-tauri/src/provider.rs) 和 [请求转发](https://github.com/farion1231/cc-switch/blob/main/src-tauri/src/proxy/forwarder.rs)，覆盖发生在协议转换后。

## 验证

`python ops/claude-agent-guard/verify_thinking.py` 使用合成题和虚拟工具返回，不执行工具、不记录思考原文或凭据。

- CC Switch 非流式：客户端 enabled / disabled 两种输入均返回非空 thinking，最终正确答案 391。
- 工具回合：返回 thinking + tool_use；回填虚拟工具结果后正文包含相应标记，正常 end_turn。
- 真实 Claude Code `-p` 单轮探针退出码 0、结果 success、答案正确；流式客户端只显示 text，未将其宣称为 thinking 显示验证通过。
- 首次部署时流式正文正常结束，但未显示 thinking。直接 8084 SSE 同时带 reasoning 和 reasoning_content；CC Switch 上游 Rust Delta 使用 serde alias 对应同一字段，双字段会发生重复字段解析冲突。计算开启与客户端是否显示是两回事，不能将非流式通过声称为流式显示也通过。

## 经用户批准的流式修正

用户随后明确允许短暂中断。`patch_stream_alias.py` 只修改部署环境 `vllm/entrypoints/openai/engine/protocol.py` 的 `DeltaMessage` SSE 序列化：内部仍同步接受两个别名，线上输出仅保留 `reasoning_content`，不改变模型计算，也不改变非流式 ChatMessage。`verify_stream_alias.py` 在实际 vLLM 环境检查两种输入别名、同时输入别名、正文和工具增量序列化。

修改前备份为 `/home/ubuntu/vllm-venv/lib/python3.12/site-packages/vllm/entrypoints/openai/engine/protocol.py.bak-single-reasoning-20261208-163805`。若回滚，恢复此文件后需要再次重启推理服务。包升级可能覆盖补丁，应重新运行验证再决定是否需要重打；补丁拒绝未知源码结构。

只在观察到运行中和排队请求均为 0 时，对旧主进程 930958 发 SIGINT；等待旧进程退出后通过原 `serve_vllm_tp2.sh` 启动。512K、TP2、MTP4、batch4096、显存比例0.78、单卡220W保持。启动重新建立 GPU 前缀缓存，因此这次维护后的冷缓存下降属预期。

重启后 PID 1859765，健康接口 200。新进程经历权重加载、计算图编译和 CUDA graph/MTP 预热，启动约 8 分钟，未将其误报为几秒可用。

最终在线验收全部通过：

- `verify_thinking.py`：非流式两个开关输入均收到 thinking；SSE 收到 thinking + text（本次分别 44 和 61 字符）；虚拟工具回填正常 end_turn。探针现在强制断言 SSE thinking 非空，防止将只收到正文误认为修复成功。
- `verify_claude_stream_client.py`：真实 Claude Code CLI 退出 0，收到 1 个 thinking、1 个 tool_use、1 个 text；唯一 Bash 工具仅执行合成 printf，最终回报实际标记，结果 success。
- 合成九张原图分别在 34,004,992 与 37,748,736 像素返回 200，超过新单请求上限返回 400；原图测试详见相邻 `ops/qwen4-long-context/IMAGE-BUDGET-20261208.md`。
- 启动日志未发现 ERROR / OutOfMemory / NaN；两卡不可纠正 volatile ECC 均为 0。有限探针不代表所有请求永不失败。

## 备份与回滚

部署前备份在本机 `~/.cc-switch/backups/thinking-20261208-162503/`，包括 SQLite 在线备份、原 provider meta 和 Claude settings；完整备份可能含凭据，不提交仓库。

回滚应从该目录 `provider-meta.json` 恢复当前供应商 body 中本次三个字段的旧值，并从 `claude-settings.json` 恢复 `alwaysThinkingEnabled` 的旧值（原来缺失则删除此键）。保留其他后来修改的键。不要直接覆盖整库或整个 settings。模型、上下文上限、功耗及准入预算均未更改。
