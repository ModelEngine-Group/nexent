# Nexent Docker 回滚指南

准备升级前的备份目录 `docker-时间戳/` 和当时使用的部署目录。旧部署目录中应保留原版 `deploy.sh`、`VERSION`、`deploy/env/.env`、`deploy/docker/deploy.options` 以及当时使用的 `deploy/env/monitoring.env`。备份方法见 [Docker 升级指南](./upgrade-guide)。

## 1. 停止写入

暂停用户请求和自动任务，等待在途任务结束，另存备份之后需要保留的数据。旧业务容器仍在运行时，先停止所有会写入目标目录或卷的容器。旧容器已经移除也可以恢复，最后用旧部署目录中的脚本重新创建业务容器。

## 2. 将备份恢复到原挂载位置

自动升级的文件备份默认位于执行命令机器上的 `~/nexent-backups/upgrade-docker-*/docker-时间戳/`。请完整保留外层恢复目录中的原配置、镜像清单和进度记录。单独运行备份脚本时，`docker-时间戳/` 直接位于 `~/nexent-backups/` 下。两种方式均可用 `--backup-dir` 更改父目录。下例为指定 `--backup-dir /mnt/backup/nexent` 的独立备份。

```text
/mnt/backup/nexent/
└── docker-20261126-010000/
    └── nexent-data/
        ├── postgresql/data/
        ├── skills/
        ├── project-config/
        └── nginx/
```

**仅恢复本次成功备份包含的目录。** 自动升级的 `config/backup-paths.tsv` 逐行列出备份子目录和原挂载路径。使用备份的工作副本，保留原件。按实际 `ROOT_DIR` 核对原路径，只替换备份中存在的技能和配置子目录。禁止清空整个 `ROOT_DIR` 或命名卷。保留 `official-agents/` 和 `agent-workspace/`，按回退版本的部署包恢复官方技能压缩包。为原 Supabase 重新挂载原数据库目录和配置卷。普通文件需保留隐藏文件、属主和权限。工作区、ES、MinIO、Redis、日志、轨迹和监控数据保留原地。如果单独变更了其他存储，使用对应的独立恢复点。

**恢复 PostgreSQL 前先停止数据库。** 对新的物理备份，使用匹配版本的 `pg_verifybackup` 核验包含 `backup_manifest` 的数据目录。保存当前数据后，把完整物理副本恢复到空的原 PGDATA 位置，保留挂载点，恢复数据库用户属主及目录权限（通常为 0700）。使用相同主版本启动并验证。旧版运行中直接复制的数据目录不能替代可验证的数据库备份。

## 3. 在旧部署目录执行部署命令

确认镜像版本与升级前一致，进入保存了旧版 `deploy.sh` 的部署目录执行命令。下面以 `/opt/nexent/previous` 为例，请替换为实际旧部署目录。

```bash
cd /opt/nexent/previous && bash deploy.sh docker
```

如需显式指定原镜像版本，可在命令末尾添加 `--version X.Y.Z`，将 `X.Y.Z` 换成原版本号。使用旧离线包且需要重新加载镜像时，在旧包根目录执行 `bash deploy.sh --load-images --defaults docker`。

部署完成后，用 `docker ps -a --filter label=com.docker.compose.project=nexent` 检查容器状态。登录并打开一段备份前的会话或附件，确认数据可读后再恢复流量和自动任务。
