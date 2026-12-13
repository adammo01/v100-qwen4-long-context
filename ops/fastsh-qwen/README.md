# Qwen4 本机批量读取

2026-12-13 在 Windows 上部署。Claude Code、WorkBuddy、Qwen Code、OpenCode、DSH desktop 和 DSH web 的用户配置增加一个 fastsh stdio 服务。工具会在这些客户端中提供给支持工具调用的模型。直接访问 8084 的 API 请求不经过它。没有修改权重、推理服务、CC Switch、权限白名单和原有防循环脚本。

## 功能和限制

- 只公开 read_batch。一次查询 1 到 8 个当前项目的文本片段，首行、末行、按字面量查找可以混合。使用相对路径。默认 30 行，每项最多 100 行，文件最大 32 MiB，整批输出预算 8192 字节。需要完整文件、读大文件、写操作和启动后台服务时使用原生工具。
- 服务以 MCP 进程启动目录为根。客户端没有以项目目录启动服务时，用原生工具。拒绝上级路径、隐藏目录、盘符、网络路径及单引号等输入。上游 --root 只作文件操作限制。仍按客户端权限使用，仅用于可信工作区。
- 复用 fastsh 1.4.3，启动前校验 SHA256。没有为其他客户端安装全局钩子。正常的内置命令结果只移除 fastsh 自身的计时和重复标题，保留业务数据及命令状态。解析不了的格式原样返回。Claude Code 原有防循环脚本复用稳定结果。其他客户端不自动获得 Claude 的防循环脚本。
- 适配器只记录时间、耗时、查询数、输出长度和错误标志，文件在 %LOCALAPPDATA%\qwen-fastsh\v1\usage.jsonl。fastsh 本身另有本机指标。结果包含启动后的自检。

示例输入

```json
{"queries":[{"file":"README.md","lines":3},{"file":"reader.py","find":"def command"},{"file":"bench.py","tail":true,"lines":4}]}
```

## 验证

- bench.json 使用临时文件比较 4 项查询，七轮结果一致，常驻批量中位 37.084 ms，单进程 Git Bash 合并 438.862 ms，四次启动 750.358 ms。包括适配器、MCP 握手与第一次查询的冷启动 846.434 ms。中文路径、更新后重读、无匹配、8 个拒绝用例、防循环回放均通过。
- choice.jsonl 为 Claude Code 2.1.346 通过本机路由交替测试，任务是读取两个临时文件的随机首行。baseline 只提供 Read，choice 同时提供 Read 和 read_batch，提示语相同且未指定工具。每组三次均正确。choice 两次选用批量工具，一次选择两次 Read。耗时中位 7.303 秒降至 6.550 秒，客户端报告的总输出 token 从 423 降至 305。结果包含启动和模型开销。样本很小，无法推断所有任务的收益。
- trials.jsonl 为指定工具的独立实验。live 使用用户配置，其余使用隔离配置。记录中的 thinking 表示 Claude CLI 最终 assistant 事件是否暴露思考块，不能代表服务是否计算思考。独立检查 CC Switch，流式及非流式均返回非空思考。
- OpenCode 和 Qwen Code 的 MCP 列表均显示已连接。check-dsh.mjs 用本机安装的 DSH 插件及两个配置进行注册和真实读取测试。WorkBuddy 只验证了配置和端点，未重启正在工作的客户端。必要时重新加载 MCP 或重开客户端。宿主的工具权限和信任提示保持原样。

## 运维

在当前目录的 PowerShell 运行下列命令。检查会按配置启动独立的 MCP 测试进程，并统计最近 24 小时末尾最多 1000 条工具调用，含检查自身。这个检查无法判断已打开的客户端是否重载。

| 操作 | 命令 |
|---|---|
| 全部检查 | `./fastsh-control.ps1` |
| 单独检查 | `./fastsh-control.ps1 -Client claude` |
| 单独撤回 | `./fastsh-control.ps1 -Action rollback -Client workbuddy` |
| 全部撤回 | `./fastsh-control.ps1 -Action rollback` |
| 重新接入 | `./fastsh-control.ps1 -Action apply` |

初始备份在 %LOCALAPPDATA%\qwen-fastsh\backup-20261213-163829-247155，仅本机保存。回滚按客户端删掉本次添加且未被修改的条目，保留其他配置、程序及备份。客户端生效时间依赖 MCP 重载。运行程序位于 %LOCALAPPDATA%\qwen-fastsh\v1。若需重新准备，使用 `python -B deploy.py stage <fastsh.exe路径>`，只接受匹配版本。
