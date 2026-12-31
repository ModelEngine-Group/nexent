# Nexent Kubernetes 回滚指南

## 一键回退

**先暂停业务写入、定时任务和外部流量。命令会直接覆盖选定数据，不再询问，也不会另存新版数据。** 使用原部署上下文和具备备份访问权限的账号，在新版源码或离线包根目录执行。即使新版 Management 启动失败也可以进入回退。

```bash
bash deploy.sh --rollback k8s
```

### 选择恢复点

**不支持一键回退到 `latest`。** 如果升级前的 Management（旧版 Config）镜像标签为 `latest`，脚本会在 `~/nexent-backups/.no-backup-k8s-*.json` 中记录该实例跳过备份的 UTC 时间。如果默认目录中没有比这次记录更新的恢复点，默认回退会在停服前退出，避免误用旧备份。可用 `--backup-dir` 明确选择其他有效恢复点，数据将恢复到所选时间。历史恢复点若记录的是 `latest` 镜像，即使指定 `--backup-dir` 或 `--reuse-from` 也无法一键回退。

脚本默认只扫描当前用户的 `~/nexent-backups/`，用 `nexent` 命名空间的 UID 识别实例，按目录名中的 UTC 时间选择最近一次升级。最新恢复点未完成、损坏或已成功回滚时，脚本会停止。同一秒有多个匹配项时，需手动指定。

**升级时 `--backup-dir` 指定父目录，回滚时必须指定某一次升级的完整目录。** 如果升级时使用了自定义位置，省略该参数可能选中默认目录中的旧备份。请将下例中的 `point` 换成升级日志打印的恢复目录，将 `/opt/nexent/previous` 换成旧部署目录。

```bash
point=/mnt/backup/nexent/upgrade-k8s-20261221-080000-AbCdEf
test -f "$point/config/rollback.json" && \
  bash deploy.sh --rollback k8s --backup-dir "$point" --reuse-from /opt/nexent/previous
```

- `--backup-dir` 指向含 `config/rollback.json` 的外层目录。内层 `k8s-时间戳/` 只存放数据。独立备份和旧格式备份请按下文手工恢复。
- `--reuse-from` 可省略，默认使用升级时记录的旧部署目录。脚本会将原配置写回该目录。若已原地更新代码，请指定另存的可写旧版目录，保留匹配的 `VERSION`、部署文件和官方技能压缩包。
- 可追加 `--verify-script /opt/check-nexent`。脚本必须可执行，接收一个参数 `k8s`，返回非零表示回滚验收失败。

保留原 `nexent` 命名空间、两个 Helm release、旧版 Chart、Values 和 PVC/PV 绑定。Helm 需支持服务端 dry-run。部署账号需要创建临时 Pod、读取 PV、缩放 Deployment 和升级 release 的权限。临时 `emptyDir` 需容纳 PostgreSQL 物理备份，节点需能拉取原镜像。

### 七个阶段和故障处理

1. 选择恢复点并核对实例。
2. 预检旧版本、备份完整性、存储和镜像，打印目标版本及覆盖范围。前两步失败不会停服。
3. 停止写入服务和应用使用的 PostgreSQL 实例。
4. 用备份覆盖原挂载上的 PostgreSQL 数据、技能和项目配置，从旧部署包重新加载官方技能压缩包。
5. 将备份的环境配置和部署选项写回旧部署目录。
6. 先恢复基础设施，再恢复应用及原副本数，保留新版新增的持久卷。
7. 核对 PVC/PV 绑定、副本数和镜像 ID。如指定 `--verify-script`，再执行该脚本。

Elasticsearch、MinIO、Redis、日志、轨迹、工作区和旧 Supabase 存储原地复用。升级后对这些数据的修改会保留，已删除的附件或索引不会随数据库回滚而恢复。

从第 3 阶段起，发生错误（包括验收脚本失败）时，脚本会尝试停止写入服务。保持停写，检查实际服务状态和恢复目录中的 `rollback.log`。若 `rollback-state.json` 为 `restoring` 或 `failed`，确认原进程已退出并排除故障后，指定**同一个恢复点**重试。`done` 表示已成功回滚，脚本会拒绝再次覆盖。

恢复流量和定时任务前，用原账号登录，打开历史对话和附件，用已知文档验证知识库检索，再检查工具调用和工作台。恢复目录包含密钥，请限制访问并保留原始文件和状态记录。

## 手工恢复旧格式或独立备份

准备升级前的备份目录 `k8s-时间戳/` 和当时使用的部署目录。旧部署目录中应保留原版 `deploy.sh`、`VERSION`、Helm Chart、`deploy/env/.env`、`deploy/k8s/deploy.options` 以及当时使用的 `deploy/env/monitoring.env`。备份方法见 [Kubernetes 升级指南](./kubernetes-upgrade-guide)。

### 1. 停止写入

确认 `kubectl` 指向原集群和目标命名空间。暂停用户请求和自动任务，等待在途任务结束，另存备份之后需要保留的数据。将仍在写入目标卷的工作负载停下来，确认 Pod 已停止写入。恢复数据时无需保留原业务 Pod，后续部署会重新创建。

### 2. 将备份恢复到对应的持久卷

常规升级的文件备份默认位于执行命令机器上的 `~/nexent-backups/upgrade-k8s-*/k8s-时间戳/`。请完整保留外层恢复目录中的原配置、镜像清单和进度记录。单独运行备份脚本时，`k8s-时间戳/` 直接位于 `~/nexent-backups/` 下。两种方式均可用 `--backup-dir` 更改父目录。下例为指定 `--backup-dir /mnt/backup/nexent` 的独立备份。

```text
/mnt/backup/nexent/
└── k8s-20261126-010000/
    ├── nexent-postgresql/
    ├── nexent-project-config/
    └── nexent-skills/
```

**仅恢复本次成功备份包含的目录。** 自动升级的 `config/backup-paths.tsv` 逐行列出备份子目录和原挂载路径。使用备份的工作副本，保留原件。按实际 PVC 名和原 PV 绑定核对目标，逐卷恢复技能和项目配置。不要清空其他卷。核对旧 Supabase PVC 仍绑定原 PV，避免创建同名空卷。普通文件需保留隐藏文件、属主和权限。工作区、ES、MinIO、Redis、日志、轨迹和监控数据保留原地。如果单独变更了其他存储，使用对应的独立恢复点。

**恢复 PostgreSQL 前先停止数据库。** 对新的物理备份，使用匹配版本的 `pg_verifybackup` 核验包含 `backup_manifest` 的数据目录。保存当前数据后，把完整物理副本恢复到空的原 PGDATA 位置，保留挂载点，恢复数据库用户属主及目录权限（通常为 0700）。使用相同主版本启动并验证。旧版运行中直接复制的数据目录不能替代可验证的数据库备份。

### 3. 在旧部署目录执行部署命令

核对旧配置中的命名空间、存储模式和 PVC，确认旧目录的 `VERSION` 与升级前的镜像标签一致，集群节点也能获取该镜像。以下命令在保存了旧版 `deploy.sh` 和 Helm Chart 的部署目录执行，以 `/opt/nexent/previous` 为例。

```bash
cd /opt/nexent/previous && bash deploy.sh k8s
```

如需显式指定原镜像版本，可在命令末尾添加 `--version X.Y.Z`，将 `X.Y.Z` 换成原版本号。单节点 Docker 运行时使用旧离线包时，可在旧包根目录执行 `bash deploy.sh --load-images --defaults k8s`。其他运行时或多节点集群请按 [Kubernetes 离线部署](./kubernetes-installation#离线部署)准备旧版本镜像。

部署完成后，用 `kubectl -n nexent get deploy,pods,pvc` 检查应用是否就绪、卷是否已绑定。使用其他命名空间时替换 `nexent`。登录并打开一段备份前的会话或附件，确认数据可读后再恢复流量和自动任务。
