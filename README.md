# v100主机项目文件

## 最新（2026-12-13）：两轮调优上线，一轮未通过

- **09:40 上线 · 长历史请求准备优化**（[记录](ops/qwen4-fastpath-20261213/README.md)）：历史助手回复复用 BLAKE2b 前缀状态；聊天路径改走 ASGI 进程内回调，跳过嵌套 `/tokenize`。314,229 token / 200 轮准备耗时 2707→270 ms（10.02×）。只影响预填准备阶段，不改变 GPU 生成。
- **11:49 上线 · 对话分词加速**（[记录](ops/qwen4-token-fast-20261213/README.md)）：仅替换 `tokenization_qwen4.py`，15 个固定模板串预编码查表，普通文本仍走 `encode_ordinary`。240 轮热历史首段 358.74→325.30 ms。词表、权重、思考设置、图像处理、准入与算子均未变。
- **未通过 · 推理对照实验**（[记录](ops/qwen4-verifier-lab-20261213/README.md)）：以「同批完整任务耗时增幅 ≤20%」为标准未达标，保留原服务。
- **监控口径修正**（[记录](ops/monitor-kv-20261213/README.md)）：KV 池不再用全局 `num_gpu_blocks × block_size`（会报 406,528），改为解析引擎启动日志自报值 **768,052**（混合缓存布局共 7 组、各组 block size 与滑窗不同）。准入预算 589824、单请求 524288 未变。

## 当前运行态（2026-12-10）

已升级到 **1Cat-vLLM 1.6.1+cu128 + 原 Qwen4-35B-A3B-NVFP4 + DFlash2-7**，双卡 TP2，API 8084，512K 窗口、high 思考、原图与超额拒绝保持。相同短合成提示实测 high 单路约 183.54 tok/s（原 155.67），两路聚合约 248.41 tok/s（原 230.03）。新版 MTP4 两路更快（262.81），作为替代配置保留。

已通过约 519K 冷/热检索、长历史 high 思考持续生成 512 tokens、两条独立约 256K 并发、长短混合、2K 原图并发、工具和思考流式链路验收。原 1.6.0 环境与回滚脚本保留，其他模型未删除。完整证据、取舍和回滚见 [1.6.1 升级记录](ops/upgrade-1cat-161/README.md)。

## 2026-12-06 验收记录

主用已切到 **1Cat-vLLM 1.6.0+cu128 + Qwen4-35B-A3B-NVFP4**，双卡TP2，端口 **8084**，**524288上下文 / MTP4 / 4调度槽**。启动入口 `~/serve_vllm_tp2.sh`，已加入QSA运行时资源预热与长prefill调度限制。

当前还启用 [请求准入保护](ops/qwen4-long-context/ADMISSION.md)：超长400，超并发或token预算429；按完整长度保守计费，共享前缀不打折。图片改为[保留原分辨率](ops/qwen4-long-context/NATIVE-VISION.md)，最多32张历史、每张约420万像素、全对话约3355万像素，2条带图请求可并发，超预算拒绝。此前四路共享512K属于引擎能力验收，新准入策略会提前拒绝超预算组合。

已实测双路独立256K、四路共享前缀512K、每路持续生成512 token及混合长短请求；完整数据、使用边界、备份和回滚见 [本轮结果](ops/qwen4-long-context/RESULTS-20261206.md)。四槽的独立满长容量由KV预算决定，具体并发组合见结果表。

下面2026-11月的ninfer/Strata运行态说明保留为历史资料。切换其他GPU服务前先检查当前vLLM进程与请求队列。

V100-S23 双卡推理机的接手与运维资料。机器在局域网 `192.168.1.53`（DHCP），
机队编号 `V100-S23`，交付日期 2026-11-24，接手改造 2026-11-26。

## 目录

| 文件 | 用途 |
|---|---|
| `AGENT-HANDOFF.md` | **机内交接文档**。与 `/home/ubuntu/AGENT-HANDOFF.md` 逐字节一致，改这里后要同步上传。机队新人/新 agent 只读这一份就够 |
| `HANDOVER-STATUS.md` | 改造执行报告：改了什么、证据、对抗式审查、回滚路径、遗留 |
| `ninfer-测试报告.md` | **ninfer-v100xN v0.2.2 实测报告**（2026-11-26）：安装、性能、API 支持面、与 Strata 对比 |
| `scripts/` | 远端脚本的本地副本（便于审阅与灾难重建） |

## ⚠️ 当前主用形态（2026-11-27 15:00：coder390 编码主力 / orca 长上下文备用）

**主用已切到 Strata + orca-iq4_xs**（8080）。ninfer 保留但 **disabled**（重启不会抢端口）。

| 项 | 值 |
|---|---|
| 模型 | `orca-qwen3.8-flash-next-uncensored-iq4_xs`（Qwen3.8-Flash-Next-Uncensored，MoE） |
| 权重 | `~/models/orca-iq4_xs/Qwen3.8-Flash-Next-Uncensored.IQ4_XS.gguf`（**92 GB**） |
| 引擎 | `~/Strata/engine-cuda12/strata` + `~/Strata/.venv`（Python 服务层） |
| 配置 | `~/Strata/strata-orca-iq4_xs.json` （`--kv int8 --max-context 1048576 --kv-resident 20480 --rope-scaling yarn --rope-scale 4 --yarn-orig-ctx 262144 --spec 3 --suffix-draft 3 --spec-min-p 0.5 --vram-reserve-mib 1024 --remote-expert-opt --layer-split auto`） |
| 启动 | `tmux new -d -s strata "~/bin/start-strata.sh > ~/logs/strata-$(date +%H%M%S).log 2>&1"` |
| 启动耗时 | **~80 s**（61.82 GiB experts 入 RAM @2.02 GiB/s + 填 GPU expert cache 26.47 GiB） |
| 上下文 | **1,048,576 tokens**（4× YaRN，rope-scale 4）。原生 262144。实测 420,987 tokens 请求通过，3/3 needle 命中 |
| 吞吐 | 短请求端到端 **43–54 tok/s**（引擎自报 58–66）；420K prompt 的 prefill ≈ **1,600 tok/s**；expert cache 命中 **98–99.7%** |
| 显存 | **31.5 GiB/卡**（32 GiB 卡，仅剩 ~0.95 GiB） · 内存 RSS **103.9 GiB**（KV 49.5 KiB/token，lazy 分配） |
| 鉴权 | ⚠️ **必须带 API key**（`api_key: true`），无 key 返回 **401**。key 在配置文件里，不外打印 |
| ⚠️ 系统前提 | **`vm.overcommit_memory=1`**（已持久化 `/etc/sysctl.d/99-strata-overcommit.conf`）。不设则 768K/1M **都起不来**：CommitLimit 70.8 GiB < Committed_AS 76.5 GiB，`__vm_enough_memory` 直接拒绝分配 |
| 开机自启 | ❌ **没有 systemd unit**（tmux 手工起）→ 重启机器后 8080 是空的 |

⚠️ 这条产线带 **uncensored** 标签，对外提供 API 前自行评估合规。

### 当前在跑（2026-11-27 15:00）

**coder390（ninfer）—— 编码主力**，比 orca 快 4–6 倍且不思考（详见 `ninfer-测试报告.md`）：
```
~/bin/switch-model.sh status      # 当前 8080 + 两引擎状态 + 显存
~/bin/switch-model.sh coder390    # 切 coder390（~20s）
~/bin/switch-model.sh orca        # 切 orca / 1M 上下文（~90s）
```
⚠️ 两者都占满双卡，**不能同时跑**；`ninfer` 目前是 `disabled`（重启不自启）。

**四任务实测对比**（同一组题，`stop` 为准）：

| 任务 | orca 无budget | orca budget384 | **coder390** |
|---|---:|---:|---:|
| 多步算术 | 11.8s | 9.7s | **2.3s** |
| 代码审查 | 4.1s | 3.1s | **0.9s** |
| SQL | 4.6s | 3.9s | **1.0s** |
| 写代码 | 13.0s | 3.8s | **1.3s** |
| **合计** | 33.5s | 20.5s | **5.4s** |

orca 的「思考太冗长」根因：**配置里没有 `reasoning_budget_tokens`**，默认 `max_tokens 32768`
→ 思考吃光预算、极端情况 `content=null`。加 `reasoning_budget_tokens: 384` 后思考砍 69%、耗时降到 1/3，
**答案长度几乎不变**（372→372）。

### 备用引擎（当前 disabled）

**ninfer v0.2.2 + Coder390 NVFP4 W4A4**（TP2，带 `--vision`，155–177 tok/s，22–24 GiB/卡）。
切回：`systemctl enable --now ninfer-serve`（**必须先停 Strata**，两者共用 8080 且都占满显存）。
详见 `ninfer-测试报告.md`。

## 一页速查

```bash
# 登录（已装公钥免密；root 不能直连，用 sudo）
ssh -i ~/.ssh/id_ed25519 ubuntu@192.168.1.53

# ===== ninfer（当前主用，8080，systemd 托管） =====
systemctl status ninfer-serve            # 状态
systemctl restart ninfer-serve           # 重启（改完 unit 后要 daemon-reload）
sudo systemctl stop ninfer-serve         # 停止（务必等显存归零再起服）
curl -s http://192.168.1.53:8080/health  # 就绪探测

# 切模型（手动切换用；会停旧进程、等显存归零、tmux 起新、等 health）
~/ninfer/serve.sh ~/ninfer/models/coder390/coder390-w4a4-mtp.ninfer   # 当前这档
~/ninfer/serve.sh ~/ninfer/models/qwen3_8_27b_nvfp4.ninfer           # 官方 QUASAR（更快，能力低）

# ===== Strata（备用，IQ4 512K，8080，与 ninfer 互斥） =====
/home/ubuntu/bin/s23-1m-start.sh          # 切 IQ4 512K（自动停 IQ3，脚本内含等显存归零的 12s）
/home/ubuntu/bin/s23-kill.sh              # 强杀并等显存释放
/home/ubuntu/bin/verify-serve.sh          # unit 名 ↔ 实际模型 一致性自检（退出码 0 才算过）
```

| 项 | 值 |
|---|---|
| 端口 | `8080`（ninfer 与 Strata **共用，互斥**） |
| 主用引擎 | **ninfer v0.2.2**（`/home/ubuntu/ninfer/ninfer-0.2.2-linux-x86_64-sm70-cuda12.8/`） |
| 主用模型 | **Coder390 NVFP4 W4A4**（Qwen3.8-27B-Coder390-EfficientThink，20.92 GiB） |
| ninfer 启动参数 | TP2 `--devices 0,1` · `--max-context 262144` · `--kv-capacity auto` · `--kv-dtype int8` · `--spec mtp --draft-tokens 5 --lm-head-draft` · `--prefill-chunk 2560` · `--max-concurrency 2` · `--no-thinking` · **`--vision --vision-device gpu`**（2026-11-27 00:18 开启） |
| ⚠️ 不要加 penalty | **实测 `--presence-penalty 0.5 --frequency-penalty 0.2` 是有害的**：同一 LRU 任务输出 **77 行/1944 字符**，去掉后 **49 行/1405 字符**且快 62%。模型为“避免重复用词”而绕弯写冗余代码。Qwen 官方推荐两项均为 0 |
| 思考（default off） | 默认 `--no-thinking`。**实测开启是负收益**：算法题思考 2640 字符后 `content` **为空**；关闭时答案 3309 字符且快 6s。若需「按需思考」：服务端不传 `--no-thinking`，客户端简单请求传 **`enable_thinking: false`**（`thinking:false` / `reasoning:false` 实测均无效） |
| 视觉能力 | ✅ 支持。包内含 `vision/layers/*` 324 个 + patch_embedding + merger + preprocessor_config；引擎有 **Volta 专用 flash attention**（`vision_attention_volta_flash.cu`）。实测识别准确率 4/4，224×224 约 0.3–0.5s/图。⚠️ 必须用 `--vision-device gpu`（cpu 慢 20 倍） |
| ninfer 鉴权 | ⚠️ **默认关闭**（日志 `auth: disabled`），对外暴露前须自行加固 |
| 备用引擎 | Strata 0.1.59 + UD-IQ4_XS 94G（512K ctx，rope-scale 2，串行） |
| ninfer 实测 | 短请求 **155–177 tok/s** · 110K prompt 答案正确（85.6s） · KV 524,288 tokens · **24.0 GiB/卡**（开 vision 后，余 8.4 GiB） |
| 售后隧道 | `enable-pretest.sh` → 远端端口 **28023**（`28000+机号`） |
| 磁盘 | 110G used / 120G avail（48%，2026-11-26 19:30） |
| 改动备份 | 机内 `/home/ubuntu/v100-backup-20261126/` |

## API（2026-11-26 逐端点实测）

基址 `http://192.168.1.53:8080`，鉴权 `Authorization: Bearer strata-v100-local`。

| 端点 | 方法 | 鉴权 | 实测 |
|---|---|---|---|
| `/v1/chat/completions` | POST | 需 | 200，OpenAI 方言，支持 `stream:true`（SSE + keep-alive） |
| `/v1/responses` | POST | 需 | 200，OpenAI Responses 方言 |
| `/v1/messages` | POST | 需 | 200，Anthropic 方言（返回含 `thinking` 块） |
| `/v1/messages/count_tokens` | POST | 需 | 200，`{"input_tokens": N}` |
| `/v1/models` | GET | 需 | 200，返回 `id` / `status.loaded` / `meta.n_ctx` |
| `/v1/status` | GET | 需 | 200，含 structured_output 能力等 |
| `/health` | GET | **免** | 200，`{status, max_context, model, images, loaded}` |
| `/v1/load` · `/v1/unload` · `/v1/vram` | POST | 需 | 加载/卸载/显存调度（未实测业务语义） |
| `/v1/images/generations` | POST | 需 | 404 `images_not_set_up`（IQ3 纯文本，需 `--images qwen-image`） |
| `/` | GET | 免 | 200 text/html（Web 聊天界面） |

> 上表是 **Strata** 的端点面。**ninfer** 的端点面不同（见 `ninfer-测试报告.md` §3）：
> 支持 `/v1/chat/completions`、`/v1/messages`（Anthropic）、`/v1/responses`、
> `/v1/models`、`/health`，但**默认无鉴权**。

```bash
# 最小可用
curl -s http://192.168.1.53:8080/v1/chat/completions \
  -H 'Authorization: Bearer strata-v100-local' -H 'Content-Type: application/json' \
  -d '{"model":"swift-1.5-iq3_xxs","messages":[{"role":"user","content":"你好"}],"max_tokens":128}'
```

客户端接法：OpenAI SDK 把 `base_url` 设为 `http://192.168.1.53:8080/v1`；
Claude Code / Anthropic SDK 把 `ANTHROPIC_BASE_URL` 设为 `http://192.168.1.53:8080`。
模型名：ninfer = `qwen3.8-27b`；Strata IQ4 = `unsloth-ud-iq4_xs`（切过去后才生效）。

## 两条必须记住的规则

**① unit 名必须与 `--config` 指向配置里的 `model_name` 一致。**
历史上 `s23-1m-start.sh` 把 iq3 unit 改指 IQ4 配置，导致 `systemctl start swift-iq3-serve`
起的是 IQ4。脚本已改写、配置已拆开，但 `switch-serve.sh`（出厂测机）仍会覆盖 unit 指向——
测机后跑 `verify-serve.sh` 复核。

**② 停服后必须等显存真正归零再起服（约 12 秒）。**
等不够会让 `--layer-split auto` 判定「另一张卡没空间」，**静默降级成单卡**——
服务照常响应、速度掉到 22 tok/s。判据：两卡显存都要有量 + 日志有
`layers 0-24 (CUDA0), 25-47 (CUDA1)`。`s23-1m-start.sh` 与 `ninfer-ctl.sh stop` 已内置该等待。
