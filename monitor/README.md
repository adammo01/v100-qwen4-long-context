# V100-S23 实时监控（已部署在 V100 上）

| 访问方式 | 地址 | 实测延迟 |
| --- | --- | --- |
| **公网（推荐）** | **<https://v100.vidapi.de5.net>** | 首字节 1–5 秒（跨境链路） |
| 内网直连 | <http://192.168.1.53:8770> | 首字节 **3 毫秒** |

公网域名走 Cloudflare 隧道，**内网 IP 变了也不用改地址**。
两个入口指向同一个服务，互不影响。

---

## 部署形态

```
                    ┌── 内网浏览器 ──HTTP──> v100-s23:8770 (web.py) ──> agent.py 同机采集
                    │
公网浏览器 ──HTTPS──┴──> Cloudflare 边缘 ──> cloudflared ──> v100-s23:8780 (retry_proxy)
                                                                    └──> v100-s23:8770 (web.py)
```

采集和 Web 服务都在 V100 上，**不经过 SSH 中转**，所以：
- 你的电脑不需要一直开着
- SSH 断开不影响监控
- 刷新页面秒开

## 服务器上的文件

| 路径 | 说明 |
| --- | --- |
| `~/v100-monitor/agent.py` | 采集探针（只读，不写任何文件） |
| `~/v100-monitor/web.py` | Web 服务 + SSE 推送 |
| `~/v100-monitor/retry_proxy.py` | 重试代理（cloudflared → 代理 → web.py） |
| `~/v100-monitor/index.html` | 页面（无外部依赖） |
| `~/v100-monitor/monitor.log` | 监控服务日志 |
| `~/v100-monitor/retry-proxy.log` | 代理日志 |
| `~/.config/systemd/user/v100-monitor.service` | systemd user 单元（监控本体） |
| `~/.config/systemd/user/v100-retry-proxy.service` | systemd user 单元（重试代理） |
| `/usr/local/bin/cloudflared` | CF 隧道客户端 2026.11.2（apt 官方源安装） |
| `/etc/cloudflared/v100-monitor.json` | 隧道凭据（600 root:root） |
| `/etc/systemd/system/cloudflared-v100-monitor.service` | 隧道 systemd 单元 |
| `/var/log/cloudflared-v100.log` | 隧道日志 |

## Cloudflare 隧道

| 项 | 值 |
| --- | --- |
| 隧道名 | `v100-monitor` |
| Tunnel ID | `2cf0304f-c504-40a8-8672-b8c118ad3a29` |
| 账号 | 第 2 套凭据（`Wwv@chuangye.cf's Account` / `0a9acbf49aa20ad13c56f7110ec5c138`） |
| 域名 | `v100.vidapi.de5.net` → CNAME `<tunnel-id>.cfargotunnel.com`，proxied |
| ingress | `v100.vidapi.de5.net` → `http://127.0.0.1:8780`（重试代理）；`*` → 404 |
| 协议 | `--protocol http2 --edge-ip-version 4`（**不要改回 quic**，见下） |

### 为什么走 http2 而不是默认的 quic

跨境链路丢包实测 **25–33%**（到 CF Anycast 的 RTT 248ms vs 国内参照 37ms，边缘节点落在 lax）。
QUIC 在这种丢包下会出现**响应体被截断**（同一 URL 返回长度在 23875/13087/739/0 之间随机）。
换成 http2 后截断消失，只剩连接层失败（HTTP 000），浏览器会自动重试，实际可用。

### 已知限制：跨境链路质量

- 首字节延迟 **1–5 秒**，波动大。CF 在国内没有 PoP，流量绕美国，这是物理限制不是配置问题。
- `--region` 参数救不了：实测只有 `us` 这个 region 前缀存在（`_us-v2-origintunneld._tcp.argotunnel.com` 有 SRV 记录，
  `_apac-v2-...` 是 NXDOMAIN），无法指定就近边缘。
- 隧道本身稳定：4 条 http2 连接常驻，`Registered tunnel connection` 正常。
- **截断只发生在 CF 边缘 → 浏览器这一段**。证据：
  - 直连 V100（`http://192.168.1.53:8770/`）：10/10 完整 23875 字节
  - V100 内部经代理：5/5 完整
  - 经 CF 边缘：长度随机（23875 / 16150 / 6264 / 0）
  ⇒ **服务端加代理/重试对这一段无效**，重试代理只能修 V100 → 边缘那段。
- **curl 比浏览器脆弱**：curl 走 HTTP/1.1 时约 5/6 完整；浏览器走 HTTP/2 连续 6 次加载
  **全部正常渲染**（body 长度稳定 21500，GPU 读数正常）。真实使用没问题。
- **SSE 长连接比短轮询稳**（实测 SSE 8 帧全收，短轮询 6 次里 3 次 HTTP 000），所以保留 SSE。
- 如果要彻底消除延迟与失败率，**只能加国内中转节点**（腾讯云/九九云等）——目前**未做**。

### 已做的三层自愈

| 层 | 做法 | 覆盖的问题 |
| --- | --- | --- |
| 传输 | `--protocol http2 --edge-ip-version 4` | QUIC 导致的响应体截断 |
| 服务端 | gzip 压缩（>1KB 时）+ `Connection: close` | 减少传输量、避免连接复用异常 |
| 前端 | 指数退避重连 SSE + 首屏完整性自检自动重载（最多 5 次） | 偶发断流、首屏 HTML 被截断 |

### 运维命令（隧道）

```bash
# 状态
sudo systemctl status cloudflared-v100-monitor.service
sudo tail -f /var/log/cloudflared-v100.log

# 重启
sudo systemctl restart cloudflared-v100-monitor.service

# 确认连上了几个边缘
sudo grep -c "Registered tunnel connection" /var/log/cloudflared-v100.log
sudo grep "Registered tunnel connection" /var/log/cloudflared-v100.log | tail -4
```

## 运维命令

```bash
# 状态
systemctl --user status v100-monitor.service

# 重启 / 停止
systemctl --user restart v100-monitor.service
systemctl --user stop v100-monitor.service

# 看日志
tail -f ~/v100-monitor/monitor.log
journalctl --user -u v100-monitor.service -f

# 健康检查
curl -s http://127.0.0.1:8770/api/health
```

### 开机自启是怎么保证的

用了 `loginctl enable-linger ubuntu`，这样即使没有 SSH 登录，
`user@1000.service` 也会常驻，`default.target` 下的 unit 就会自动拉起。
（linger 已开：`systemctl --user is-enabled` → `enabled`）

已实测：`kill -9 <MainPID>` 后 8 秒内 systemd 自动拉起新进程（PID 132441 → 134925）。

## 接口

| 路径 | 说明 |
| --- | --- |
| `/` | 仪表盘页面 |
| `/api/stream` | SSE 数据流，每帧一条 `data: {json}` |
| `/api/snapshot` | 最近一帧的 JSON 快照 |
| `/api/health` | 连接状态、帧龄、模式、订阅数 |

## 页面读数说明

| 现象 | 含义 |
| --- | --- |
| 顶部红色警告条「推理服务未运行」 | 探针既没找到 llama-server（8090）也没找到 ninfer（8080），两个端口都不响应 |
| 大数字变暗 + 右侧「空闲 · 无活跃请求」 | 当前没有请求在生成，速度已归零（不是残留值） |
| 右侧显示「prefill N tok/s」 | 请求刚开始、还在预填 prompt，此时 decode 为 0 是正常的 |
| 标题右侧 `llama.cpp :8090 · <模型>` | 当前监控的引擎与端口，模型名取自 `/props` |
| 折线图在空闲时归零 | 不会把残留值画成平线，Y 轴按历史峰值自适应 |
| 32 根小柱是深灰贴底 | 对应核心空闲。跑 ninfer 时通常只有一根接近满格（主线程 tokenize/调度），这是正常的 |
| 功耗条绿→黄→红 | 相对 300 W 上限：<60% / <87% / 以上 |
| 顶部「编译」标签 | 有 cmake/ninja/nvcc 在跑时会显示「进行中」 |

## 实时 token 速度怎么算（llama-server）

llama.cpp 的 `/slots` 不提供 tok/s，探针用两个计数做差分：

```
已生成 = n_prompt_tokens − n_prompt_tokens_processed
decode tok/s = Σ(本帧已生成 − 上帧已生成) ÷ 实际帧间隔
```

- 只在同一 `id_task` 内差分；槽位释放或换任务就丢弃基准，避免请求收尾时算出负值、或把别人的 token 记到新请求上。
- `n_prompt_tokens_processed` 还在增长时算 prefill，这段增量不计入 decode，否则预填速度会污染输出曲线。
- 空闲时没有槽位在处理，速度自然归 0。
- 引擎带 `--api-key` 时 `/slots` 会 401：探针从本机 `/proc/<pid>/cmdline` 读该参数，**只在内存里用于请求头，不进上报帧、不写日志、不回显**。
- 探测顺序 llama-server（8090/8081/8082）→ ninfer（8080）；可用环境变量 `V100_LLAMA_PORTS` / `V100_NINFER_PORT` 覆盖。

## 采集内容

| 分类 | 指标 | 来源 |
| --- | --- | --- |
| GPU | 功耗 / 上限 / 温度 / 利用率 / 显存 / SM 频率 / 显存带宽占用 | `nvidia-smi --query-gpu` |
| CPU | 总使用率、32 核逐核使用率、封装温度、平均主频、load 1/5/15m | `/proc/stat`、`coretemp`、`/proc/cpuinfo` |
| 内存 | 已用 / 总量 / 百分比 | `/proc/meminfo` |
| 磁盘 | 根分区可用 / 占比 | `statvfs("/")` |
| 服务 | `ninfer-serve.service` 状态与 PID | `systemctl` |
| **推理速度（ninfer）** | decode tok/s、prefill tok/s、运行/排队数、batch、最近请求的 ttft / 生成数 / 投机命中率 / 耗时 | 解析 `~/ninfer/logs/systemd-ninfer.log` |
| **实时 token 速度（llama-server）** | decode/prefill tok/s、活跃槽位/总槽位、单槽上下文、模型名 | 轮询 `127.0.0.1:8090/slots` 做差分（见上节） |
| 其他 | 系统 uptime、主机名、IP、是否在编译 | `/proc/uptime`、`pgrep` |

采样 1 Hz，单帧采集耗时约 **100 ms**（最慢的一步是 `tail` 日志 30 KB + `systemctl` 调用）。

## 本地副本

`D:\28_DeepSeek_Harness\v100主机项目文件\monitor\` 里是同一套代码的本地副本：

| 文件 | 说明 |
| --- | --- |
| `agent.py` | 与 V100 上完全一致 |
| `web.py` | 与 V100 上完全一致 |
| `index.html` | 与 V100 上完全一致 |
| `retry_proxy.py` | 与 V100 上完全一致 |
| `server.py` | **旧版**，走 SSH 采集。保留作为本地开发/远程通道方案 |
| `remote_agent.py` | 旧版 SSH 模式探针（供 `server.py` 用） |
| `start.bat` | 启动本地版 |

**改代码后同步到 V100**：

```bash
cd "D:/28_DeepSeek_Harness/v100主机项目文件/monitor"
scp -i ~/.ssh/id_ed25519 agent.py web.py index.html retry_proxy.py ubuntu@192.168.1.53:~/v100-monitor/
ssh -i ~/.ssh/id_ed25519 ubuntu@192.168.1.53 'systemctl --user restart v100-monitor.service v100-retry-proxy.service'
```

## 已知边界

- **整机功耗拿不到**：这台机没有 BMC/IPMI，RAPL 只有 CPU package 域。页面显示的是 GPU 实测 + CPU 封装，整机瓦数只能按组件推算。
- **速度是差分量**：llama 侧取 `/slots` 两帧的 token 增量 ÷ 实际间隔，1 Hz 采样，瞬时值有 ±15% 抖动属正常；请求结束即归零。数值口径与引擎日志的 `eval time ... tokens per second` 同量级（实测 16.3 vs 页面 19.0，波动范围内）。
- **网络**：这台机当前只有 `192.168.1.53`（`enp5s0`）。`~/.bash_history` 里有配过 `192.168.31.83` 的记录，但**实际未生效**（网卡上不存在该地址）。内网地址若真变了，**公网域名不受影响**。
- **防火墙**：`ufw` 状态为 `inactive`，不拦内网。若日后启用 ufw，需要放行 8770。
- **公网访问是明文 HTTP 经 CF 到边缘、边缘到隧道用 HTTPS**：CF 边缘会终止 TLS 再转发到隧道口（CF Tunnel 本身在边缘到 origin 之间是加密的）。公网看监控数据可以接受，但**不要把任何管理端口挂到公网域名上**。
