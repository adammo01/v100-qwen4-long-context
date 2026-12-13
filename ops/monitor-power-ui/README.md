# 8770 功耗设置（2026-12-06）

已部署到 http://192.168.1.53:8770/ 的GPU卡片下方。每卡150–300W整数输入，统一应用两卡，默认勾选“重启后保持”。显示两卡当前上限和开机值，15秒刷新状态；编辑中的输入不会被轮询覆盖。临时设置不改开机值，应用无需重启模型。

实现：`deploy/v100-monitor-vllm/{web.py,index.html,power_control.py}`；HTTP GET/POST `/api/power`。仅允许192.168.1.0/24或loopback直连，并检查Host、Origin和进程随机token；Cloudflare/转发访问只读。token不放URL或测试记录。未改变既有监控、采集、压测与用量账本接口。

root辅助脚本源`power_limit_root.py`部署为`/usr/local/sbin/v100-power-limit.py`，root:root/0755。只接受整数功耗，检查实际显卡范围，设置后核对全部GPU，部分失败时按UUID恢复原值；使用文件锁避免同时设置。借用机器现有sudo_do机制，不添加sudoers权限或在源码保存密码。开机值写入root拥有的`/etc/v100-power-limit-watts`，现有已启用`nvidia-after-network.service`调用的脚本改为执行辅助脚本`--restore`。当前运行与开机值均220W；没有重启主机验证开机流程。

验收：Linux服务器4项单元测试通过（越界、来源/token拒绝、回读错误、两卡部分失败回滚）；真实HTTP从220W临时调215W，确认开机仍220W，再恢复220W并持久化；越界400、缺token403、模拟隧道写入403、隧道GET不返回token。浏览器看到输入、勾选项、两卡220W，点击按钮后成功提示正确，截图`power-ui.png`。页面JS语法检查通过。结束时监控active、8084健康200；模型未重启。

远端修改前备份：

- `~/v100-monitor/web.py.bak-before-power-ui-20261206`
- `~/v100-monitor/index.html.bak-before-power-ui-20261206`
- `/usr/local/sbin/nvidia-after-network.sh.bak-before-power-ui-20261206`

web/index旧版基线Git提交`9db348a`，来自部署前实时文件。部署前本地旧副本另保存在`.tmp/monitor-power-20261206/local-*.before.*`，没有覆盖丢弃。未修改agent.py、usage_db.py或usage.db。

回滚界面：恢复上述web.py和index.html备份，再`systemctl --user restart v100-monitor.service`。回滚开机读取方式：通过`sudo_do.py`恢复上述root脚本备份，它仍使用上一版硬编码220W。新辅助文件可保留不用，不需要删除；如还要恢复185W，另按用户意图执行nvidia-smi并同步启动设置。证据`acceptance.json`不含页面token。
