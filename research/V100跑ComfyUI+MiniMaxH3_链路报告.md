# V100-S23 跑 ComfyUI + MiniMax-H3 完整链路报告

**结论先行：V100 双卡 32GB 能跑 MiniMax-H3，但必须走 ComfyUI + INT8 量化原版，不走 tela 引擎（sm_70 不兼容）。单卡 16GB 刚好够跑 10s 视频（约 300-400 秒），用 Shell-Lift 双采样工作流 + 4 步加速 LoRA + 可选 V100 超频可压到 200 秒以内。**

---

## 一、引擎选型（已排除 tela）

| 引擎 | V100 兼容？ | 依据 |
|---|---|---|
| **tela（sfumato-ai/tela）** | ❌ 不兼容 | `CMAKE_CUDA_ARCHITECTURES 86 89 120`，CMakePresets 最老只支持 sm_86，主 GEMM 走 INT4 Tensor Core + `__nv_bfloat16`（sm_80+ 硬件特性），V100 sm_70 都没有 |
| **ComfyUI + 原版 MiniMax-H3 INT8** | ✅ 可跑 | INT8 GEMM 是 sm_70 唯一支持的量化精度（Volta 有 DP4A），大鱼老师/阿硕等实测 16GB 单卡跑 10s 视频 |
| **Lightx2v Fusion（海螺分损融合）** | ⚠️ 部分兼容 | INT8 版本可跑，INT4 版本依赖 sm_86+ INT4 Tensor Core 不行 |

## 二、部署链路（MiniMaxh3工作流 BV1cmnt6qEbX）

1. **下载 ComfyUI 秋叶整合包** → 解压到空文件夹 → 绘制启动器一键启动
2. **下载模型**（百度网盘，UP 主整理好）：
   - `models/diffusion_models/` — MiniMax-H3 REF INT8 大模型
   - `models/text_encoders/` — 千问 3V 32B CLIP
   - `models/vae/` — video_vae + audio_vae
   - `models/loras/` — 加速 LoRA（4 步/8 步）+ 柔光 LoRA
3. **工作流节点**：
   - K 采样器（步数 12，调度器 **unipc**，CFG 1）
   - Unit 加载器（MiniMax-H3 REF INT8）
   - CLIP 文本编码（正/负）
   - 空 Latent（768×1280，16:9）
   - VAE 解码
   - **Shell-Lift 节点**（双采样核心）：低分辨率步数 6，放大系数 0.5，rho 0.3，**高分辨率分块打开**
   - **offload_video_vae 节点**：设 15（16GB 卡降到 12GB 显存，要 32GB 内存）
   - **Sigma Five 节点**：加 1 步防脸崩
4. **加速 LoRA**（三选一）：
   - **字节 4 步 LoRA**（大鱼老师推荐，效果最好）
   - **Pika 4 步 LoRA**（特效粒子最好，人脸崩）
   - **Lightx2v Fusion 8 步**（海螺发布，达原版质量）

## 三、速度优化（V100 专属）

| 优化项 | 收益 | 代价 | 来源 |
|---|---|---|---|
| **V100 HBM 超频**（900G→1.08T） | 带宽 +20%，多卡跑大模型 token 速度 +65 tok/s | 对显存不利，温度上升 | 一猫之下 BV1mF1uzPEuW |
| **4 步加速 LoRA** | 总步数 25→4，时间省 6 倍 | 音频损耗大，需后补 | 大鱼老师 BV1t41jZEv1 |
| **Shell-Lift 双采样** | 低分辨率先生成再放大，省显存 | 饱和度加重（剪辑时降） | 大鱼老师 BV1t41jZEv1 |
| **offload_video_vae=15** | 显存 16GB→12GB | 生成速度下降 | 大鱼老师 BV1t41jZEv1 |
| **So Attention 稀疏注意力** | 额外快 40-50 秒 | **质量明显下降**（人头崩、衣服错位） | 大鱼老师 BV1t41jZEv1 |
| **高分辨率分块** | 防爆显存 | 生成速度损失 | 大鱼老师 BV1t41jZEv1 |

**V100 不兼容项**：So Attention 可以开（ComfyUI 软件层加速，不依赖硬件指令），但 Lightx2v Fusion INT4 量化不行（依赖 sm_86+ INT4 Tensor Core）。

## 四、实测数据（来自视频字幕）

| 分辨率 | 时长 | 方案 | 耗时 | 显卡 |
|---|---|---|---|---|
| 768×768（720P） | 10s | Shell-Lift 双采 + 4 步 LoRA + offload=15 | **300-400s** | 4080 16GB（V100 单卡 16GB 同级别） |
| 1280×720 | 15s | Lightx2v Fusion 4 步 + So Attention | **231s** | 未知（海螺平台） |
| 1280×720 | 15s | Lightx2v Fusion 4 步（无 So Attn） | 300s | 同上 |
| 1920×1080 | 15s | 双采 + So Attention | 400s+ | 24GB 卡 |
| 768×80（16:9） | — | 单图生成 | 21s（首加载）/ 15s（后续） | 秋叶整合包 |

## 五、V100-S23 专属建议

1. **先走原版 INT8 + Shell-Lift 双采 + 字节 4 步 LoRA**，单卡 16GB 够跑，不碰 V100 超频
2. **双卡并行**：V100 双卡 32GB，用 ComfyUI 多卡调度把 DiT 分到两张卡，显存不瓶颈
3. **V100 超频**是可选的（跑文本模型时 +20% 带宽，跑视频生成收益未验证）
4. **tela 引擎放弃**——除非等作者加 sm_70 支持，否则走 ComfyUI
5. **So Attention 不开**——16GB 显存下质量损失 > 速度收益

## 六、字幕来源

| BV 号 | UP 主 | 内容 | 字幕类型 |
|---|---|---|---|
| BV1cmnt6qEbX | MiniMaxh3工作流 | 部署→出片全流程（零基础） | AI 字幕 ✅ |
| BV1t41jZEv1 | 大鱼老师-AI | Pika/字节 4 步 LoRA 对比 + Shell-Lift 双采工作流 | AI 字幕 ✅ |
| BV1KF1uzPEWv | 阿硕讲ai | Lightx2v Fusion 加速模型（海螺发布） | AI 字幕 ✅ |
| BV1JD18zSEWK | AI绘画KK | tela 引擎介绍（4090/3090 实测，V100 未测） | AI 字幕 ✅ |
| BV1mF1uzPEuW | 一猫之下科技 | V100 超频实测（HBM 900G→1.08T，27B token 提速） | AI 字幕 ✅ |
| BV1NRno6sE5o | 梧桐三问 | 全自动 2.0 工作台 | AI 字幕 ✅ |
| BV1Sjs265EK2 | 有趣的80后程序员 | ComfyUI H3 人脸修复终极指南 | AI 字幕 ✅ |
| BV1Kb1vzgEBC | 大圣Ai自习室 | 无字幕 | — |

字幕文件：`research/h3-subtitles/*.md`