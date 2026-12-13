# -*- coding: utf-8 -*-
"""把 moss-image-design 技能的方法搬到 V100：四段式 prompt + 一采 28步/cfg3 + 二采 2x/3步/denoise0.15/cfg1.1。

两张卡各跑一张（8188=GPU0, 8189=GPU1），同时验证：
  1) 技能里「中文逐字正确」的结论在 V100 上是否成立
  2) 二采（ImageScaleBy 2x + VAEEncode + 低 denoise 重采样）能否照搬
  3) 双卡并发生图的吞吐
"""
import json, os

OUT = os.path.dirname(os.path.abspath(__file__))

NEG = ("低分辨率，低画质，肢体畸形，手指畸形，画面过饱和，蜡像感，人脸无细节，过度光滑，"
       "画面具有AI感。构图混乱。文字模糊，扭曲")

# ---------------------------------------------------------------- 设计稿 A（技能自带已验证 prompt）
UI_A = """专业桌面软件界面设计稿，深色科技风格，正面平视，完整窗口，无透视变形。软件名「抖音漫剧批量去重剪辑 v1.1」。

顶部标题栏：左侧一个胶片图标，旁边白色粗体标题「抖音漫剧批量去重剪辑 v1.1」，最右侧只有三个圆形窗口按钮。

整体深空灰黑背景，卡片为深灰玻璃质感，一像素细描边，圆角十二像素，强调色为青色到紫色的渐变。

左栏占百分之四十五，从上到下四张卡片叠放。
第一张是墨绿色底的自动模式卡片，青色发光边框，左侧一个勾选框，文字「自动模式：勾上后自动开始，只剪没剪过的新剧」。
第二张是「目录」卡片，两行输入框，标签「输入文件夹」和「输出文件夹」，每行右侧一个「浏览...」小按钮。
第三张是「输出设置」卡片，三个小输入框，标签「集数后缀」「水印文字」「试片秒数」，下方三个复选框「递归扫描子目录」「覆盖已存在」「完成后测 pHash」，右侧一个下拉框「GPU NVENC」。
第四张是「剪辑方案（可多选，默认全选）」卡片，内部是两列四行、一共八个方案方格，每个方格内只有一个方形勾选框和一个方案名称，方案名称依次为「自动适配（推荐）」「横屏 + 变速」「竖屏 + 变速」「横屏原样」「横屏轻扰」「竖屏轻扰」「强扰动」「L3 插帧」。方格内不要任何说明文字。

右栏占百分之五十五。上方是表格卡片，标题「识别到的剧集（第一集）」，表头为「剧名」「集数」「第一集文件」「备注」「源」，一行数据「萌宝抢爸，祖中隐藏大佬、26、001_萌宝抢爸，祖中隐藏大佬-第1集、26集」。
下方是日志卡片，标题「执行结果」，纯黑底，等宽字体青绿色文字三行：「自动模式已开启，正在自动扫描...」「扫描完成：共识别 1 部剧集」「没有需要处理的新剧 —— 全部已剪过」。

底部状态栏：左侧一条细长青色渐变进度条，中间灰色小字「无需处理（全部已剪过）」，右侧只有四个圆角按钮，从左到右依次是「停止」「扫描」「开始剪辑」「一键自动」，最后一个为青绿色实心主按钮带柔和光晕。不要再增加其他按钮。

排版整齐对齐，留白克制，层次分明，专业商业级 UI 设计稿，高清细节，中文文字清晰锐利、笔画完整。"""

# ---------------------------------------------------------------- 设计稿 B（新写，验证方法泛化）
UI_B = """专业桌面软件界面设计稿，深色科技风格，正面平视，完整窗口，无透视变形。软件名「AI 视频批量生成工作台 v2.0」。

顶部标题栏：左侧一个播放三角图标，旁边白色粗体标题「AI 视频批量生成工作台 v2.0」，最右侧只有三个圆形窗口按钮。

整体深空灰黑背景，卡片为深灰玻璃质感，一像素细描边，圆角十二像素，强调色为橙红到洋红的渐变。

左栏占百分之四十，从上到下三张卡片叠放。
第一张是「模型」卡片，一个下拉框文字「MiniMax-H3 混合版」。
第二张是「生成参数」卡片，四个小输入框，标签「宽度」「高度」「帧数」「步数」，下面一行复选框「四步加速」「一采」「二采放大」。
第三张是「素材队列」卡片，三行文件条目，文件名依次为「fight60_seg1.mp4」「fight60_seg2.mp4」「fight60_seg3.mp4」，每条右侧一个绿色对勾。

右栏占百分之六十。上方是预览区，深黑底，中央一张玄幻风格的缩略图，右下角小字「832x480 · 15.1s · 24fps」。
下方是进度卡片，标题「生成进度」，一条橙色渐变进度条走到百分之六十，进度条右侧文字「2/4」。
进度条下方三行日志：「已提交第 2 段」「采样中 3/4 步」「预计剩余 4 分 12 秒」。

底部状态栏：左侧灰色小字「GPU0 使用率 98%」，中间「显存 25.9G / 32G」，右侧只有三个圆角按钮，从左到右依次是「暂停」「重试」「开始生成」，最后一个为橙红色实心主按钮带柔和光晕。不要再增加其他按钮。

排版整齐对齐，留白克制，层次分明，专业商业级 UI 设计稿，高清细节，中文文字清晰锐利、笔画完整。"""


def build(prompt, seed, w, h, prefix, steps=28, cfg=3.0,
          up_scale=2.0, steps2=3, cfg2=1.1, denoise2=0.15):
    """MOSS 一采 + 二采放大 工作流（API 格式）。"""
    return {"prompt": {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": "MOSS-Image/moss_image_sft_int8_convrot.safetensors",
                         "weight_dtype": "default"}},
        "4": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": "MOSS-Image/qwen3.5_9b_w4a8_gptq.safetensors",
                         "type": "moss_image", "device": "default"}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": prompt}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": NEG}},
        "7": {"class_type": "EmptySD3LatentImage",
              "inputs": {"width": w, "height": h, "batch_size": 1}},
        "8": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "seed": seed, "steps": steps, "cfg": cfg,
                         "sampler_name": "euler", "scheduler": "simple",
                         "positive": ["5", 0], "negative": ["6", 0],
                         "latent_image": ["7", 0], "denoise": 1.0}},
        "9": {"class_type": "VAELoader", "inputs": {"vae_name": "flux2-vae.safetensors"}},
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["9", 0]}},
        # ---- 二采 ----
        "11": {"class_type": "ImageScaleBy",
               "inputs": {"image": ["10", 0], "upscale_method": "lanczos", "scale_by": up_scale}},
        "12": {"class_type": "VAEEncode", "inputs": {"pixels": ["11", 0], "vae": ["9", 0]}},
        "13": {"class_type": "KSampler",
               "inputs": {"model": ["1", 0], "seed": seed + 1, "steps": steps2, "cfg": cfg2,
                          "sampler_name": "euler", "scheduler": "simple",
                          "positive": ["5", 0], "negative": ["6", 0],
                          "latent_image": ["12", 0], "denoise": denoise2}},
        "14": {"class_type": "VAEDecode", "inputs": {"samples": ["13", 0], "vae": ["9", 0]}},
        "15": {"class_type": "SaveImage",
               "inputs": {"images": ["14", 0], "filename_prefix": prefix}},
    }}


def main():
    jobs = [
        ("uiA_8188", UI_A, 20261204, 1152, 816, "mossui_A"),
        ("uiB_8189", UI_B, 20261205, 1152, 816, "mossui_B"),
    ]
    for tag, text, seed, w, h, prefix in jobs:
        wf = build(text, seed, w, h, prefix)
        p = os.path.join(OUT, f"wf_{tag}.json")
        json.dump(wf, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"{tag}: prompt {len(text)} chars, {w}x{h} -> {os.path.basename(p)}")


if __name__ == "__main__":
    main()
