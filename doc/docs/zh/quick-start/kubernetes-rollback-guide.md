# Nexent Kubernetes 回滚指南

准备升级前的备份目录 `k8s-时间戳/` 和当时使用的部署目录。旧部署目录中应保留原版 `deploy.sh`、`VERSION`、Helm Chart、`deploy/env/.env`、`deploy/k8s/deploy.options` 以及当时使用的 `deploy/env/monitoring.env`。备份方法见 [Kubernetes 升级指南](./kubernetes-upgrade-guide)。

## 1. 停止写入

确认 `kubectl` 指向原集群和目标命名空间。暂停用户请求和自动任务，等待在途任务结束，另存备份之后需要保留的数据。将仍在写入目标卷的工作负载停下来，确认 Pod 已停止写入。恢复数据时无需保留原业务 Pod，后续部署会重新创建。

## 2. 将备份恢复到对应的持久卷

自动升级的文件备份默认位于执行命令机器上的 `~/nexent-backups/upgrade-k8s-*/k8s-时间戳/`。请完整保留外层恢复目录中的原配置、镜像清单和进度记录。单独运行备份脚本时，`k8s-时间戳/` 直接位于 `~/nexent-backups/` 下。两种方式均可用 `--backup-dir` 更改父目录。下例为指定 `--backup-dir /mnt/backup/nexent` 的独立备份。

```text
/mnt/backup/nexent/
└── k8s-20261126-010000/
    ├── nexent-postgresql/
    ├── nexent-project-config/
    └── nexent-skills/
```

**仅恢复本次成功备份包含的目录。** 自动升级的 `config/backup-paths.tsv` 逐行列出备份子目录和原挂载路径。使用备份的工作副本，保留原件。按实际 PVC 名和原 PV 绑定核对目标，逐卷恢复技能和项目配置。不要清空其他卷。核对旧 Supabase PVC 仍绑定原 PV，避免创建同名空卷。普通文件需保留隐藏文件、属主和权限。工作区、ES、MinIO、Redis、日志、轨迹和监控数据保留原地。如果单独变更了其他存储，使用对应的独立恢复点。

**恢复 PostgreSQL 前先停止数据库。** 对新的物理备份，使用匹配版本的 `pg_verifybackup` 核验包含 `backup_manifest` 的数据目录。保存当前数据后，把完整物理副本恢复到空的原 PGDATA 位置，保留挂载点，恢复数据库用户属主及目录权限（通常为 0700）。使用相同主版本启动并验证。旧版运行中直接复制的数据目录不能替代可验证的数据库备份。

## 3. 在旧部署目录执行部署命令

核对旧配置中的命名空间、存储模式和 PVC，确认旧目录的 `VERSION` 与升级前的镜像标签一致，集群节点也能获取该镜像。以下命令在保存了旧版 `deploy.sh` 和 Helm Chart 的部署目录执行，以 `/opt/nexent/previous` 为例。

```bash
cd /opt/nexent/previous && bash deploy.sh k8s
```

如需显式指定原镜像版本，可在命令末尾添加 `--version X.Y.Z`，将 `X.Y.Z` 换成原版本号。单节点 Docker 运行时使用旧离线包时，可在旧包根目录执行 `bash deploy.sh --load-images --defaults k8s`。其他运行时或多节点集群请按 [Kubernetes 离线部署](./kubernetes-installation#离线部署)准备旧版本镜像。

部署完成后，用 `kubectl -n nexent get deploy,pods,pvc` 检查应用是否就绪、卷是否已绑定。使用其他命名空间时替换 `nexent`。登录并打开一段备份前的会话或附件，确认数据可读后再恢复流量和自动任务。
