# 聚合输出速度与单路参考

部署时间：2026-12-11 23:58，Asia/Shanghai；记录于 12 月 12 日完成。

原页面的大数字优先采用最近完成请求的 `request_generation_tokens_sum` 增量除以 `request_decode_time_seconds_sum` 增量，并最长保留 120 秒。并发时分母是各请求的解码耗时之和，因此是按解码时长加权的单路参考，不是单卡速度，也不是整机聚合吞吐。原逻辑还会在没有近期比值时回退到另一个口径，现在已分开。

实测当前 1Cat-vLLM 的 `generation_tokens_total` 会在生成过程中持续增长：一个请求尚未完成时，依次为 1408283、1408423、1408582；完成请求 token 计数在此期间保持 1397498，随后才更新。因此不必改动推理引擎，即可计算进行中的聚合输出。

## 修改

- 大数字和速度曲线：`decode_aggregate`，全部请求的生成 token 增量除以真实采样间隔，使用最近 5 秒内的样本滑动平滑。双卡 TP2 共同运行一个模型实例，不按卡重复计数，不乘当前活跃请求数。
- 旁边“近完成单路”：`decode_request`，保留原完成请求的加权解码速度参考，最长 120 秒；无参考样本显示破折号。
- 首帧没有间隔，聚合速度显示破折号；停止产出后，最近窗口自然归零。引擎计数下降或时钟倒退会清除旧基线，避免跨重启计算。
- API 额外提供 `decode_aggregate_window_s` 表示实际采样跨度。原 `decode` 字段保留供其他消费者使用，不将单路值混作聚合值。
- 页面解释了两个口径。聚合速度含全部生成 token，不能理解为单张 V100 的独立吞吐。

## 工件与部署

本目录的 `agent.py` 以部署前线上完整探针为基础，保留其当前 KV、缓存命中、完成请求等功能。工作区旧 `monitor/agent.py` 与未跟踪的旧部署探针未被覆盖。

HTML 源码：`deploy/v100-monitor-vllm/index.html`。

仅原子替换线上 `agent.py`、`index.html` 并重启监控用户单元；未更改推理模型、采样参数、GPU 时钟或推理服务。部署前代码与 SQLite 一致性备份在：

`/home/ubuntu/v100-monitor/backup-speed-20261211-235833/`

回滚使用其中的 `agent.py` 和 `index.html`，重启 `systemctl --user restart v100-monitor.service`。正常代码回滚不应覆盖当前用量数据库。

## 验证

- `python ops/monitor-speed-20261211/test_speed.py`：两路并发聚合 400 vs 单路 200；没有新完成请求而继续产出时，聚合更新为 450、单路参考保持 200；空闲归零、引擎重启后重新建立基线。
- HTML ID 无重复，所有内联 JavaScript 通过 `node --check`。
- 线上 HTML 包含新字段与显示元素；`/api/snapshot` 实测返回 `decode_aggregate=99.1`、窗口 4.61 秒、`decode_request=153.3`，说明两个口径已分离。该采样发生在一个请求刚完成后，聚合窗口包含此前输出，瞬时 active=0 并不要求回溯窗口立即为 0。
- 推理 `/health` 返回 HTTP 200。
- 浏览器创建／绑定 tab 的观察调用超时，未完成截图和布局验收；没有把 HTML 接口验证表述为浏览器渲染验证。
