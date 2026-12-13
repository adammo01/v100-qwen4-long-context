# V100-S23 功耗上限 220W（2026-12-06）

按用户要求，两张V100-SXM2-32GB从185W调至220W。硬件查询允许150..300W，默认300W。使用现有`~/bin/sudo_do.py`执行`nvidia-smi -pl 220`，回读两卡均220W，8084健康200，无需重启模型；回读温度45/44℃，并非长时满载温度。未运行额外性能基准，未更改时钟/电压。

重启配置：现有已启用`nvidia-after-network.service`调用的`/usr/local/sbin/nvidia-after-network.sh`末尾增加`/usr/bin/nvidia-smi -pl 220`。仅做shell语法校验和文件/服务启用状态核对，没有为验证开机行为重启主机。部署源为`nvidia-after-network-220w.sh`。原文件完整备份：`/usr/local/sbin/nvidia-after-network.sh.bak-before-220w-20261206`。

回滚当前值：`python3 ~/bin/sudo_do.py 'nvidia-smi -pl 185'`。

回滚开机设置：`python3 ~/bin/sudo_do.py 'cp -p /usr/local/sbin/nvidia-after-network.sh.bak-before-220w-20261206 /usr/local/sbin/nvidia-after-network.sh'`。恢复文件本身不会改变当前值，应同时执行上一条命令。

前后查询证据：`evidence/power-before-220w-20261206.csv`、`evidence/power-after-220w-20261206.csv`。此前上下文、视觉和吞吐验收在185W下完成，不能作为220W提速实测。
