# V100 Observatory 页面更新 · 2026-12-08

线上地址：http://192.168.1.53:8770/

本次仅更新 `~/v100-monitor/index.html`，没有修改后端、推理参数、权限或 GPU 功耗；没有重启监控/模型服务。后端每次请求读取 HTML，上传临时文件后同目录原子替换即可生效。

## 变更

- 顶部单独显示服务报告的单请求上限（当前 524,288 tokens / 512K），明确是输入加输出；KV 缓存池使用完整 token 数字及环形占比，不再混淆请求上限。
- 深色蓝青配色、分层卡片、GPU 双色标记、手机窄屏布局、键盘焦点和减少动画偏好支持。
- 功耗、输出吞吐、KV、温度四张趋势图，2/5/15 分钟切换、悬停读数、曲线暂停；暂停不停止采样或实时指标。
- 专注模式、全屏、复制 OpenAI API 地址、JSON 监控快照导出。
- 本页观察的阶段/连接/排队/温度/磁盘事件，最多 20 条；不是后端持久日志。
- 两卡功耗合计、本页 GPU 能耗积分、健康阈值提示。能耗不含 CPU/整机，刷新页面重置，断线超过 5 秒不补算。
- 功耗预设 185/220/250W 仅填入输入框，点击应用才发 POST；原 Host/Origin/token/局域网权限检查保持。
- 移除旧的 ninfer 恢复命令提示，避免在当前 vLLM 页面给出错误操作指导。

## 验收

- JavaScript `node --check` 通过，HTML ID 无重复，原功耗 token/请求路径保留。
- 实际浏览器读取实时采样；512K、524,288、874,496 三者独立显示；GPU/内存/用量数据持续更新。
- 浏览器完整桌面截图已检查，控制台错误列表为空。
- 专注模式隐藏管理/硬件区域，并可恢复；15 分钟范围选中状态、暂停/恢复均验收。
- 窄屏 390px 目标下，实际内容宽度与 scrollWidth 均 375px，无横向溢出；测试后恢复桌面尺寸。
- 功耗预设填 250W 时实际仍显示两卡 220W；输入已恢复 220W，没有点击应用或更改硬件功耗。
- 8084 健康检查 200，模型 PID 930958 保持。
- 导出按钮已通过实际点击并显示“监控快照已导出”；下载事件的自动化捕获遇到内置浏览器超时，未将下载文件落盘宣称为已通过。导出逻辑只序列化最新监控采样，不包含功耗授权 token。全屏/悬停/复制的设备差异仍以实际浏览器为准。

截图证据：工作区 `.tmp_inspect/monitor-redesign/observatory-desktop.png`，不提交运行中的监控样本。

## 源码与重建

部署 HTML 是可直接运行的单文件，没有 CDN 或新增网络依赖。`refresh.css`、`refresh.js` 是新增样式与交互源；`build.py` 将它们注入已核对的更新前 HTML，漂移时断言失败而不覆盖。

```powershell
python ops/monitor-refresh/build.py --source .tmp_inspect/monitor-redesign/live-before.html
```

本地输入副本来自更新前在线版本，与原仓库文件按换行归一后一致。构建器不应对已更新 HTML 重复执行；需要重新构建时可从服务器备份取回原输入。

## 回滚

服务器更新前备份：

`/home/ubuntu/v100-monitor/index.html.bak-observatory-20261208`

其 SHA-256：`0934958d31bfb551c7cb94d234d4ff7a47e7239ef8c6a077264aad458b75562d`。

```bash
cp -p /home/ubuntu/v100-monitor/index.html.bak-observatory-20261208 /home/ubuntu/v100-monitor/index.html.restore-tmp
mv /home/ubuntu/v100-monitor/index.html.restore-tmp /home/ubuntu/v100-monitor/index.html
```

无需重启，刷新浏览器即可回到旧界面。不要回滚后端或推理服务，它们不属于本次改动。
