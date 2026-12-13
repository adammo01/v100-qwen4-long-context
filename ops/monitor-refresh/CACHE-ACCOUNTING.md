# 2026-12-08 缓存统计修正与紧凑首页

本次说明优先于 README 中第一版布局的说明。

## 观察与根因

北京时间 00:36 采样：今日账本缓存率 73.40%，前一天账本 83.24%；本次引擎启动的 prefix-cache 累计约 98.2%。CC 的当小时 Qwen 代理请求子集约 99.13%，它不覆盖服务器全部客户端，不能直接当作服务器全天值。

已确认账本有采集错误：`VllmCollector.tick()` 每次抓取后立即更新 prev，如果完成数增量为 0 就返回。因此在请求开始时增加的 `prompt_tokens_cached_total`，会在请求完成之前被丢弃；等完成请求 prompt 计数增长时，该请求可能被记成 cached=0。请求耗时、轮询边界变化会使低估程度变化。这个错误足以解释页面命中率显著偏低，不据此断言所有请求的实际命中从来没有变化。

安装中的 vLLM 源码 `vllm/v1/metrics/loggers.py` 在 `finished_requests` 循环中同步记录：

```
request_prefill_kv_computed_tokens = num_prompt_tokens - max(num_cached_tokens, 0)
request_prompt_tokens = num_prompt_tokens
```

新账本以两个**完成请求**累计计数器的差分计算 cached = prompt - computed，避免跨生命周期指标错配；并发下也不会把尚未完成请求的缓存记到已完成请求上。两组完成计数不齐时等下一次采样；缺少必要指标不伪造 0；引擎重置时重新建基线；数据库成功提交后才推进完成请求基线。TTFT 按本窗口真实首字样本数计算，无样本记 NULL，不伪造 0ms。

新行标记 `reuse=completed-metrics-v2`。旧历史不重写，全天/近小时混有旧数据时提示“含旧口径”；首页额外展示修正后单独汇总，并通过 tooltip 给出开始时间/请求数。引擎累计与按时间窗口账本的含义分别标明。

## 验收

- 5 项回归：缓存早于完成、并发前置缓存、计数重置、抓取瞬间计数未齐、旧记录单独标识。
- 线上两次相同输入探针：各 2283 prompt tokens；第一次 cached=0，第二次 cached=2048，均返回 OK。
- 部署后新记录首个约 20 请求窗口：1,598,965 prompt / 1,582,912 cached，约 99.0%；随后首页约 99.3%。这些是实时样本，不是承诺全天固定数值。
- 当前运行模型 PID 930958，8084 健康 200；只重启了 8770 监控以加载采集修正，没有重启模型。

## 首页布局

- 容器取消 1480px 限制，左右仅留 16px；大屏使用完整宽度。
- 静态标语与大型装饰移除；模型/单请求上限/KV 变为约 80px 高的状态条。
- 实时吞吐、GPU 功耗、首字延迟、引擎累计/今日账本/修正后缓存率置前。
- 四张趋势图移动到硬件卡片之前，桌面同排；不再让功耗设置和账本挡住图表。
- 基础设施卡片、功耗设置、账本、事件继续保留。吞吐标注为“最近采样窗口”，活跃数是瞬时数，避免短请求在窗口结束时已完成但有吞吐被误解。
- 1265px 浏览器验证：内容宽度=视口宽度；顶部状态条 80px；四图 top 值相同，均为 509px，确认为同一排。
- 1920px 宽屏验证：四图 top 均为 490px，无横向溢出；390px 窄屏也无横向溢出。浏览器错误日志为空。上线截图保存于 `.tmp_inspect/monitor-dense/dense-wide.png`。

## 备份与回滚

修改前已通过 SQLite backup API 在线备份数据库，不直接复制活动 WAL 主文件：

- `~/v100-monitor/usage.db.bak-cache-accounting-20261208`
- `~/v100-monitor/usage_db.py.bak-dense-20261208`
- `~/v100-monitor/index.html.bak-dense-20261208`

只回滚代码、保留后来产生的账本记录：

```bash
cp -p ~/v100-monitor/usage_db.py.bak-dense-20261208 ~/v100-monitor/usage_db.py.restore-tmp
mv ~/v100-monitor/usage_db.py.restore-tmp ~/v100-monitor/usage_db.py
cp -p ~/v100-monitor/index.html.bak-dense-20261208 ~/v100-monitor/index.html.restore-tmp
mv ~/v100-monitor/index.html.restore-tmp ~/v100-monitor/index.html
systemctl --user restart v100-monitor.service
```

通常不要恢复旧数据库，否则会丢弃备份之后的真实记录。新代码没有改表结构，新增标记使用已有 reuse 字段。服务器运行的是标准库 Python，不增加服务或新依赖。

采集器变更前的 Git 基线：`9bf511f`。
