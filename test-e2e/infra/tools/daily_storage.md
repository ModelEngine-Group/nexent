# Daily 执行机磁盘维护

适用于使用用户级 systemd、测试根目录为 `$HOME/nexent-test-suite` 的 Linux 执行机。由运行 Daily 的同一用户执行。维护脚本独立安装到测试根目录的 `runtime/daily-storage` 下。更新脚本后重新安装即可生效。

在 `test-e2e/infra/tools` 下先预览，再安装。

```bash
python3 daily_storage.py --home "$HOME/nexent-test-suite"
python3 daily_host_gc.py --home "$HOME/nexent-test-suite" --weekly
bash install_daily_storage.sh
```

- 北京时间每天 18 点运行维护。两项任务共用 Daily 执行锁，遇到运行中的批次直接跳过。
- 只处理 `runs/repository-daily` 中同时有终态、结束时间和最终检查点的批次。批次和文件都满 30 天后，回收根批次和部署组的 `cases` 内的 Trace、截图、视频、HAR 和日志。正式汇总、报告、JSON 诊断、清理回执和部署日志保留。预览输出为文件逻辑大小，硬链接可能影响实际回收量。
- 需要长期保留的现场，可在批次目录或具体用例目录内添加 `.keep`。用例目录中的 `evidence-expired.marker` 供看板解释过期情况。
- A2A Mock Nacos 已轮转日志保留 7 天，超过 2 GiB 时优先删除超过一天的旧日志文件。当前日志和数据库保持原样。
- 仅回收闲置且创建超过 7 天的指定 TFP anchor 监控卷，或带有 `nexent.daily.ephemeral=true` 标签的 `nexent-e2e-` 临时卷。有同项目容器或网络时保留。
- 周日额外维护测试专用 uv 缓存。仅在镜像名以 `nexent-e2e-` 开头、带有相同临时标签且只有一个标签名时才纳入镜像治理。保留每个仓库最近两版、7 天内的镜像以及所有容器引用的镜像。
- 每 5 分钟记录磁盘和阶段，定时 Daily 服务另在启停时记录。采样失败不会改变测试退出状态。查看历史数据可运行以下命令。

```bash
journalctl --user -u nexent-storage-sample -u nexent-storage-clean --since yesterday -o cat
journalctl --user -u nexent-daily-scheduled --since yesterday -o cat | grep free_bytes
```

暂停维护时使用 `systemctl --user disable --now nexent-storage-clean.timer`。该操作保留磁盘采样和 Daily 定时计划。
