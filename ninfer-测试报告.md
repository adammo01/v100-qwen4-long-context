# ninfer-v100xN 测试报告（V100-S23 实测）

- 被测项目：<https://github.com/tuxKOH/ninfer-v100xN> v0.2.2
- 测试机：`v100-s23`（192.168.1.53）· 双 Tesla V100-SXM2-**32GB**（合计 64G）· **有 NVLink** ·
  Ubuntu 24.04.5 · 驱动 580.178.04 · glibc 2.39
- 测试日期：2026-11-26 14:08–14:20
- 结论：**可运行、可交付，优于原 Strata 方案**。TP2 路径已验证，双卡 NVLink P2P 被正确识别。

---

## 1. 安装与运行（实际步骤）

```bash
# 1) 预编译包（SM70/CUDA12.8，免编译）
#    本地下载走代理更快，scp 直传 813MB 仅 7.5s（≈108 MB/s）
curl -x socks5h://127.0.0.1:10808 -O \
  https://github.com/tuxKOH/ninfer-v100xN/releases/download/v0.2.2/ninfer-0.2.2-linux-x86_64-sm70-cuda12.8.tar.gz
scp ninfer-0.2.2-linux-x86_64-sm70-cuda12.8.tar.gz ubuntu@192.168.1.53:/home/ubuntu/ninfer/dl/

# 2) 模型（19.78 GB，走 hf-mirror；HF 官方在境内不通）
curl -C - -o qwen3_8_27b_nvfp4.ninfer \
  https://hf-mirror.com/MirkoCovizzi/Qwen3.8-27B-QUASAR-NVFP4-NInfer/resolve/v3/qwen3_8_27b_nvfp4.ninfer
sha256sum --check SHA256SUMS      # → OK（1m07s）

# 3) 解压并启动
tar xzf ninfer-0.2.2-linux-x86_64-sm70-cuda12.8.tar.gz
cd ninfer-0.2.2-linux-x86_64-sm70-cuda12.8
./bin/ninfer-serve /home/ubuntu/ninfer/models/qwen3_8_27b_nvfp4.ninfer \
  --host 0.0.0.0 --port 8080 --tp 2 --devices 0,1 \
  --max-context 180000 --kv-capacity auto --kv-dtype int8 \
  --prefill-chunk 2560 \
  --spec mtp --draft-tokens 4 --lm-head-draft \
  --max-concurrency 2 --default-max-tokens 65536 --no-thinking \
  --log-stats-interval-ms 1000
```

**校验**：预编译包 SHA256 = `b563e8aafbb79a26d40f80454919f765fd27a6eb211b6bb4479664982afbc07d`
（与官方 `SHA256SUMS` 一致）；模型 SHA256 校验 **OK**；文件头魔数 `NINFER`。

**环境要求**：glibc ≥ 2.35（本机 2.39 ✅）、驱动 570+（本机 580.178.04 ✅）、
CUDA 12.8 运行时（包内自带，无需装 CUDA Toolkit）。

---

## 2. 启动实测

| 项 | 实测值 |
|---|---|
| 模型加载 | **13.7 s**（权重 17.32 GiB，10.2 s 读完） |
| **NVLink P2P** | ✅ 日志 `verified direct NVLink P2P across 2 ranks` |
| KV 容量（mc=1） | 180,032 tokens，runtime 4.48 GiB |
| KV 容量（mc=2） | **360,064 tokens**，runtime 7.73 GiB |
| 启动后剩余显存 | 每卡 15.18 GiB（总 32G/卡） |
| 稳态显存占用 | 每卡 **16,956 MiB**（占 51.7%） |
| 温度 / 功耗 | 53°C / 58–64 W（空载观测） |

> 项目文档的基线是「2×V100 **16GB**、PCIe P2P **无 NVLink**」。本机是 32GB×2 且**有 NVLink**，
> 硬件条件优于其公开测试环境。

---

## 3. API 支持面（逐端点实测）

| 端点 | 方法 | 结果 |
|---|---|---|
| `/health` | GET | 200 `{"status":"ok"}` |
| `/v1/models` | GET | 200，模型 id `qwen3.8-27b`，`owned_by: ninfer` |
| `/v1/chat/completions` | POST | 200，OpenAI 格式，支持 `stream:true`（SSE chunk） |
| `/v1/messages` | POST | 200，**Anthropic 格式**（返回 `content[].text`） |
| `/v1/responses` | POST | 存在，但**不接受 `max_tokens`**（报 `unknown_parameter`），需用 `max_output_tokens` |

**注意**：服务端日志写 `auth: disabled` —— **默认无鉴权**，局域网内任何设备可直连。
对外暴露前必须自行加一层鉴权或用隧道限制来源。

---

## 4. 性能实测

### 4.1 短请求（512 max_tokens，约 350 tokens 输出）

| 场景 | 墙钟 | 聚合吞吐 | 最长/最短 | 判定 |
|---|---|---|---|---|
| 1 路 | 3.24 s | **93.7 tok/s** | — | 单路基线 |
| 2 路（`--max-concurrency 2`） | 4.26 s | **152.6 tok/s** | **1.10** | ✅ 真并行 |
| 4 路（超出槽位） | 8.98 s | 141.8 tok/s | 2.18 | 两槽并行 + 剩余排队 |
| 4 路（未开 mc，默认 mc=1） | 11.90 s | 106.2 tok/s | 4.58 | 串行排队 |

**结论**：`--max-concurrency 2` 把聚合吞吐从 93.7 拉到 152.6（**+63%**）。
服务端日志佐证：mc=1 时 `waiting=3 → waiting=0`、`avg_decode_batch=1.00`（纯排队）；
mc=2 时 KV 容量翻倍到 360,064，才真正并行解码。

### 4.2 长上下文（项目宣称的主场景）

| 场景 | prompt | 生成 | 墙钟 | prefill | decode | needle 检索 |
|---|---|---|---|---|---|---|
| 85K 冷启 | 83,729 | 13 | 36.27 s | **1,238 tok/s** | 134.7 tok/s | ✅ HIT |
| 85K 前缀命中 | 83,729 | 13 | **2.27 s** | 复用 | 102.3 tok/s | ✅ HIT |
| 85K 长生成 | 83,727 | 390 | 63.49 s | 1,445 tok/s | **94.8 tok/s** | — |
| 180K 长生成 | 177,245 | 400 | 169.66 s | **897.6 tok/s** | 60.5 tok/s | — |

- **needle 检索正确**：83K tokens 中距首尾各半的位置插入
  `SEVEN-THREE-NINE-ONE-FOUR`，模型准确原样答出。
- **prefill 2309 tok/s（客户端总速率口径）**，与其文档中 4 卡 TP4 的 2334 tok/s 同一量级。
- ⚠️ **180K 时 decode 掉到 60.5 tok/s**（85K 时 94.8），MTP 接受率从 40.7% 掉到 34.9%。
- ⚠️ **前缀缓存效果极强**：同一 prefix 第二次 2.27 s vs 首次 36.27 s（16×）。
  日志显示 `cache=83729 reuse=restore_prefix_checkpoint`。压测时务必区分冷/热，否则结论会失真。

### 4.3 与原 Strata 方案对比（同机、同双卡）

| 项 | Strata IQ4 512K | ninfer v0.2.2 |
|---|---|---|
| 模型 | Unsloth UD-IQ4_XS（Qwen3.8-Flash） | QUASAR NVFP4 v3（Qwen3.8-27B） |
| 上下文 | 524,288（yarn factor 2） | 180,000（native）；YaRN 可到 262,144 |
| 单路 decode | 53.0 tok/s | **93.7 tok/s** |
| 2 路并发 | 不支持（串行） | **152.6 tok/s** |
| 加载时间 | 60 s | **13.7 s** |
| 长上下文 prefill | 未测（KV 常驻 RAM） | 1,238–1,445 tok/s @85K |
| 显存 | 31.5 GiB/卡（占满） | **16.9 GiB/卡**（占 52%） |
| 鉴权 | 需 API key | **默认关闭**（需自行加） |

**ninfer 在解码速度、加载速度、显存占用上均占优**，且多出 Anthropic 格式与 needle 检索能力。

---

## 4A. 追加：换成 Coder390 微调版 + 上下文提到 262144（2026-11-26 19:00–19:33）

§4.1–4.3 是**官方 QUASAR** 的数据。同日换用 **Coder390 微调版**并把上下文提到
引擎原生上限后重新实测，结果如下（旧数据保留，未重测的部分明确标注）。

### 4A.1 权重与档位

| 项 | 值 |
|---|---|
| 权重 | `~/ninfer/models/coder390/coder390-w4a4-mtp.ninfer`，20496 MiB（21,490,955,393 B） |
| SHA256 | `c3247e9faebe561f88829a61e573aa4cd19b4320a8ed10fc3a33792f1a694ff2`（与官方 SHA256SUMS 一致） |
| 来源 | `hf-mirror.com`（本机直连 HF 不通），22 MB/s，约 25 分钟 |
| 档位 | NVFP4 **W4A4**（权重+激活 4-bit），自带 Q8 MTP 头 |
| 官方分 | GPQA **177** · MMLU **449** · LCB **89**（QUASAR 同档为 LCB 83） |

### 4A.2 上下文：180000 → **262144**

`--kv-capacity auto` 的算法是**按剩余显存尽可能多分配**
（`src/runtime/engine/kv_capacity.cpp`：`candidate = minimum + (budget - reservation)/stride`，
再 `min(candidate, maximum)`）。180000 档解析出 360,064 tokens **不是显存瓶颈**——
当时单卡还剩 13.7 GiB 空闲。

| 档 | KV 解析 | 显存/卡 | 余量 | 稳态吞吐 |
|---|---:|---:|---:|---:|
| 180000 | 360,064 | 18,798 MiB | 13.7 GiB | 145–153 tok/s |
| **262144** | **524,288** | 22,040 MiB | 10.4 GiB | **155.5–166.7 tok/s** |

**长上下文实测有效**：110,973 tokens 的 prompt → 答案 `2857` **完全正确**（期望 2857），85.6 s。
越界正确拒绝：339,533 tokens → `context_length_exceeded … exceeding Engine max_context 262144`
（证明 262144 是真实生效的硬上限，不是摆设参数）。

### 4A.3 调参全扫描（结论：K=5 是最优点，参数救不回速度）

| 参数 | 结果 |
|---|---|
| `--draft-tokens` | 硬上限 **5**（引擎报 `requires --draft-tokens in [1,5]`）。K1=80.6 / K2=107.6 / K3=138.1 / K4=150.8 / **K5=152.9** tok/s（单峰） |
| `--prefill-chunk` | 8192 **比 2560 慢 19%**（1419 vs 1803 prefill），反直觉，别调大 |
| `--max-concurrency` | 1 与 2 在噪声带内（153.2 vs 145–153） |
| `--prefill-decode-rounds` | 1/4/8 → 155.6 / 148.8 / 152.7，全在噪声带，无收益 |
| `--volta-fast-decode` | **只支持 QUASAR**，Coder390 被拒：`requires QUASAR SM70 TP1/TP2/TP4` |
| `--volta-long-attention` | 可加载；短上下文输出逐字一致，长上下文 decode 有提升但波动大，未设为默认 |
| 单卡 vs 双卡 | 单卡仅 **89.3 tok/s**，双卡 TP2 **149–153** → 双卡明显更优 |

**根因**：Coder390 权重比 QUASAR 大 21%（20.92 vs 17.32 GiB），每 token 显存带宽成本更高。
MTP 接受率虽更高（88% vs 82%），但抵不过。**这台机器上 Coder390 不可能又快又强**：
要 ~200 tok/s 回 QUASAR（LCB 83），要 LCB 89 接受 155 tok/s。

### 4A.4 两条被排除的路径（实测，非推算）

- **Coder390 的 DFlash2 包不可用**（2026-11-26 23:55 复核并修正）：
  - `…-MTP-DFlash2.ninfer`（22.14 GiB）：HF/ModelScope 元数据列出但**实际 404**，作者未真正上传
  - `…-MTP-DFlash2-NInferV2-NOT-FOR-V3.ninfer`（21.87 GiB）：**曾可下载**（本机一度有此文件，
    字节数 23477696516 与 ModelScope 记录完全一致），但
    - 它是 **v2 容器格式**（顶层仅 `identity` + `objects`，无 `components`/`bindings`/`uses`），
      而 **DFlash2 配置的载体是 `components.dflash2`**（`reader.cpp` 的 `add_dflash2()` 只在 v3 路径）
    - v2 读取路径**只有 `dflash/`（DFlash1），没有 dflash2 分支**
    - 且缺 `frontend/preprocessor_config.json` + `frontend/video_preprocessor_config.json`
      （v2/v3 两条路径都**无条件要求**这 6 个 frontend 资源）
    - 实测：0.2.2 报 `invalid speculative backend: dflash2` / `missing: frontend/preprocessor_config.json`；
      iglxpopk fork 报同样 missing
  - 上游 `tuxKOH/ninfer-v100xN` HEAD = `d0a1212`（与 0.2.2 同一 commit）→ **无公开引擎支持"v2 + DFlash2"**
  - ⚠️ 另注：`NVFP4/{W4A4,W4A16,W4A4-W8A8}/DFlash2-FP8/model.safetensors`（2.24 GiB，**200 可下载**，
    下午新增）manifest 写明 `"engine": "SGLang"`、`draft_tokens: 8`、`target_kv_cache_dtype: bfloat16`
    → **给 SGLang 用的原始权重，不能直接喂 ninfer**
  - **本机那个 21.87 GiB 的 v2 包已于 2026-11-26 23:52 删除**（无法加载，占 22G）；
    容器清单已留档 `~/ninfer/models/coder390-dflash2-v2-manifest.json`（865 对象，
    sha256 `e93f3b83f7589fdb…3d22`）
- **iglxpopk/ninfer-v100 分支**：单卡实现（源码无 `tp_size`/`world_size`，CLI 无 `--tp`），
  单卡 108–115 tok/s 仍被双卡甩开 30%；其 "219 tok/s" 来自接受率 99.2% 的**合成续写语料**，
  真实文本甜点是 K=3。**上游把 MTP 卡在 5 是正确设计，不是保守**：
  fork 自己的扫描显示 K=6 比 K=5 慢 10.6%、K=7 慢 9.5%。

---

## 5. 限制（来自项目文档 `docs/serving.md`，与本机直接相关）

1. **并发槽位受显存硬限**：32 GiB 卡上每序列占 17.69 GiB（MTP3）。
   180K ctx 时每卡只够 **1 个槽位**；要 2 槽必须把 `--max-context` 降到约 90K。
   当前实测 `mc=2` 配 180K ctx 是**每卡塞了半个模型 + 两份 KV**，余量已不多
   （启动后剩 15.18 GiB）。
2. **1M 上下文只有单槽**：满配时 `--max-concurrency` 必须为 1（`serving.md:166-170`）。
3. **`--tp 2` 需要显式 `--devices A,B`**，每 rank 一张不同卡。
4. **Vision（图像/视频）与 DFlash 在 TP2 下行为不同**，TP4 不支持 Vision/DFlash。
5. 实验性开关 `--volta-long-attention` / `--volta-fast-decode` 会改变浮点结果，
   本次测试**未启用**。

---

## 6. 本次测试未覆盖（明确边界）

- 未测 `--tp 4`（本机只有 2 卡）。
- 未测 Vision（图像/视频输入）与 DFlash7 草稿后端。
- 未跑 `ninfer_bench`（需要包内 `bench/fixtures/bench_corpus.ids` token-id 语料，
  预编译包不含该文件）。
- 未做长时间稳定性与显存碎片观察（仅约 12 分钟）。
- 未测 1M 上下文（需 `--rope yarn --yarn-factor 4`，与 512K 方案对比后再定）。
- 未测鉴权加固后的行为（当前 `auth: disabled`）。

---

## 7. 待决事项

| # | 事项 | 状态 / 建议 |
|---|---|---|
| 1 | **鉴权缺失** | ⏳ 仍未做。局域网服务默认无 key，若要长期常驻须先加鉴权（`--api-key` 或前置反代） |
| 2 | 上下文长度 | ✅ **已定 262144**（引擎原生上限）。KV auto → 524,288 tokens，吞吐不降反升（155–167 tok/s），110K prompt 实测正确。**不要退回 180000** |
| 3 | 是否保留 Strata | ninfer 全面更优；Strata 的 IQ4 512K 配置与模型仍在盘上，可并存对比 |
| 4 | 开机自启 | ✅ 已做：`ninfer-serve.service`（systemd，active + enabled），`Conflicts=swift-iq3-serve.service swift-iq4-serve.service` 防与 Strata 抢 8080 |
| 5 | 端口冲突 | ninfer 与 Strata 都用 8080，同时只能起一个 |
| 6 | **能力 vs 速度** | ⏳ Coder390（LCB 89，155 tok/s）还是 QUASAR（LCB 83，~200 tok/s）——**取决于用途**，两者差 27% 吞吐换 6 点 LCB。切回 QUASAR：`~/ninfer/serve.sh ~/ninfer/models/qwen3_8_27b_nvfp4.ninfer` |
| 7 | **合规** | ⚠️ Coder390 产线带 uncensored / heretic 标签，对外提供 API 前自行评估 |
| 8 | W4A4-W8A8 档 | ⏳ 未下载（20.02 GiB，官方分 LCB 92）。⚠️ 名为 `EfficientThink` 的 DFlash2 `.ninfer` 包实测**不可用**（404 或 v2 格式不被引擎支持，详见 §4A.4）——下载后务必先校验 SHA256 与能否加载 |

---

## 8. 现场状态（2026-11-26 19:33 更新）

- ninfer-serve 运行中：`http://192.168.1.53:8080`，模型 `qwen3.8-27b`，**鉴权关闭**
- **Coder390 NVFP4 W4A4**（`~/ninfer/models/coder390/coder390-w4a4-mtp.ninfer`）
- 引擎：**官方预编译包，未打任何补丁**（实验用的编译底座在 `~/src/up`、`~/src/build-v100`）
- systemd `ninfer-serve.service` active + enabled，参数 `--max-context 262144 --kv-capacity auto
  --kv-dtype int8 --spec mtp --draft-tokens 5 --lm-head-draft --prefill-chunk 2560 --max-concurrency 2 --no-thinking`
- 每卡显存 22,040 MiB / 32,768 MiB；KV 524,288 tokens
- Strata 的 IQ4 已停，磁盘 48%（110G used / 120G avail）
- 远端文件：`/home/ubuntu/ninfer/`（models/ + ninfer-0.2.2-linux-x86_64-sm70-cuda12.8/ + logs/）
  · 远端脚本：`~/ninfer/serve.sh`（切模型）· `~/ninfer/bench_http.py`（吞吐）· `~/ninfer/ab.sh`（A/B）
