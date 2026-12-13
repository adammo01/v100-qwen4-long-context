# 玄幻打斗 1 分钟 · 提示词与工作流资产

生成日期：2026-12-04
产物：`D:\28_DeepSeek_Harness\v100主机项目文件\V100_玄幻打斗1分钟_4步一采_2026-12-04.mp4`（60.36s / 832×480 / 24fps / 含音轨 / 45MB）

## 1. 提示词来源

原始 30 秒版并不在本地，而是**内嵌在服务器官方工作流里**：
`ubuntu@192.168.1.53:~/ComfyUI/user/default/workflows/h3_3stage_362f.json`

该文件里有两个 `BanzhangAITranslator` 节点，分别存着：

| 内容 | 长度 | 说明 |
|---|---|---|
| **AI 短剧导演 Skill** | 7,258 字符 | 23 节完整规范：导演原则、摄影、表演、剪辑、声音、连续性、180°轴线、Subject/Video/Audio 定义、5 大模块固定输出结构、20 条输出前自检、22 条禁忌 |
| **玄冰月潮神女 · 月夜沉没天宫** | 4,556 字符 | 逐秒动作编排 0—15 秒（第一幕 0-10s + 第二幕 10-15s），原设定全片 30 秒一镜到底，但文本只写到 T=14—15 秒第一次大招 |

原始副本已存 `.tmp/prompt_fight_full.txt` 与 `.tmp/h3_prompts_dump.txt`。

## 2. 本次扩写做了什么

把 15 秒版扩成 **60 秒 = 4 段 × 15 秒**，每段独立自洽（各段单独文本编码，无跨段上下文）：

| 段 | 时间 | 内容 | 小高潮 |
|---|---|---|---|
| seg1 | 0—15s | 踏潮冲阵 → 左右夹击 → 水下突袭 → 兽潮合围 → 骨矛封空 → 蛟尾震飞 → 绕柱反击 → 月刃扫阵 → 黑潮喷袭 → 骨将压制 → 祭坛脱围 → 万妖闭环 → 空海夹杀 → 六轮聚潮 → 第一次大招 | 月海六环·冰潮龙卷阵 |
| seg2 | 15—30s | 龙卷收割 → 落地喘息 → 骨戟将登场 → 戟刺 → 压制 → 月珠过载 → 反推 → 追击 → 空战三连 → 坠落 → 自爆 → 盘盾 → 盾破 → 站定 → 抬头 | 骨戟被双龙撕断 |
| seg3 | 30—45s | 龙皇破水 → 长啸 → 下蹲 → 兽潮压上 → 起旋 → 切入 → 尾扫 → 跃起 → 登背 → 甩身 → 缠桥 → 弹射 → 砸水 → 法阵全亮 → 同频 | 六层法阵全亮 |
| seg4 | 45—60s | 俯冲 → 张臂 → 双龙入体 → 推珠 → 贯穿 → 法阵内爆 → 冻结 → 膨胀 → 碎裂 → 推平 → 背影 → 归珠 → 散龙 → 侧头 → 拉远定格 | 月海归一 + 收尾 |

每段都复用同一块「通用设定」（画质/铁律/无血协议/角色/特效/敌人/场景/运镜），保证四段的美术、角色、特效语言一致。

提示词规模：seg1 3,835 字符、seg2 3,613、seg3 3,577、seg4 3,591；实测 token **2,993 / 2,853 / 2,811 / 2,800**。

## 3. 关键技术事实（V100 实测）

### 3.1 文本长度上限 = 不截断，但超长会直接报错
`comfy/text_encoders/minimax.py` 的 `MiniMaxH3Tokenizer.tokenize_with_weights()` 里：
```python
if len(token_batches) != 1:
    raise ValueError("MiniMax H3 text segment exceeds the supported prompt length.")
```
底层 `Qwen3VLSDTokenizer` 的 `max_length=99999999`，所以 3,000 token 不会分块、不会静默丢词。
冒烟实测（`smoke_encode.py`，只加载 CLIP+VAE、用 `PreviewAny` 收口）：
**2,993 token → 24 秒完成编码，显存 15,822 MiB，无报错**。

### 3.2 3000 token 对采样速度几乎没影响
`SolAttn` 报告 `S=45929 blocks=718`（latent token 数没变），文本走独立 cross-attn。
seg1 采样 **4 步 231 秒 = 57.92 s/it**，比之前短提示词的 15 秒档还略快（模型已热）。

### 3.3 first_frame 的 OOM 边界（重要）
- **seg2 首次尝试失败**：`CUDA out of memory. Tried to allocate 500.00 MiB. 499.00 MiB free.`
  原因是 seg1 跑完后 **32B 文本编码器仍驻留 16.4G**，再加 UNET(21G) + first_frame 的 vision token 编码 → 超 32G。
- **从 728 MiB 干净显存起步时 first_frame 完全可行**：seg4 带 first_frame 跑满 390 秒，显存稳定 25.9G，无 OOM。
- 结论：**每段前后必须 `/free {"unload_models": true, "free_memory": true}`**；`run_plain.py` 已内置。

### 3.4 四段实测耗时

| 段 | 方式 | 耗时 | 说明 |
|---|---|---|---|
| seg1 | 纯文本 | 353 s (5.9 min) | — |
| seg2 | 带 first_frame（补跑） | 390 s (6.5 min) | 首次因残留显存 OOM |
| seg3 | 纯文本 | 380 s (6.3 min) | seg2 失败导致链路断，未注入首帧 |
| seg4 | 带 first_frame | 390 s (6.5 min) | 干净显存起步，稳定 |
| **合计** | | **1,513 s ≈ 25.2 min** | 含 OOM 重试的一次浪费 |

### 3.5 连续性结论
- seg1→seg2（first_frame）：**平滑**，同一构图/色调/主体位置，仅镜头略微拉远。
- seg2→seg3（无 first_frame）：**唯一明显跳变**——视线从俯拍大阵跳成平视全景，场景与主体仍一致。
- seg3→seg4（first_frame）：**平滑**，主角居中、水墙延续。
- 若追求全链平滑，重跑 seg3 时注入 seg2 末帧即可（约 +6.3 分钟）。

## 4. 文件清单

| 文件 | 用途 |
|---|---|
| `gen_prompts.py` | 生成 4 段提示词 + 4 个 wf JSON（改提示词后重跑即可） |
| `prompt_seg1..4.txt` | 四段提示词全文 |
| `wf_fight60_seg1..4.json` | 可直接提交 ComfyUI 的 API 格式工作流 |
| `smoke_encode.py` | 只跑文本编码的冒烟脚本（验证 token 长度/显存） |
| `run_fight60.py` | 带 first_frame 链的串行执行器（`python run_fight60.py 1 4`） |
| `run_plain.py` | 纯文本续接版，每段前后强制 /free（`python run_plain.py 1 4 前缀名`） |

## 5. 复现命令

```bash
# 1) 生成本地提示词与工作流
python gen_prompts.py

# 2) 上传
scp prompt_seg*.txt wf_fight60_seg*.json ubuntu@192.168.1.53:/tmp/f60/

# 3) 冒烟（可选，验证长度）
ssh ubuntu@192.168.1.53 'cd /tmp/f60 && ~/comfy-venv/bin/python smoke_encode.py 1'

# 4) 串行出片（带 first_frame）
ssh ubuntu@192.168.1.53 'cd /tmp/f60 && nohup ~/comfy-venv/bin/python run_fight60.py 1 4 > run.log 2>&1 &'

# 5) 拼成 1 分钟（服务器无 ffmpeg，拉回本地拼）
ffmpeg -f concat -safe 0 -i concat.txt -c copy -movflags +faststart fight60_full.mp4
```

## 6. 已知可改进点

1. **seg3 与相邻段有跳变** → 重跑时注入 seg2 末帧。
2. 一采 832×480 是为速度取舍；要更清晰的出片走二采（latent upscaler + 低步数精修），单段约 +2–3 分钟。
3. 原 30 秒版只写到第一次大招（T=14—15），第二幕之后的内容是本次新写的，未经原作者校对。
4. 模型对「一镜到底」的坚持在分段后减弱——每段内部仍是一镜，段与段之间实际是硬切。
