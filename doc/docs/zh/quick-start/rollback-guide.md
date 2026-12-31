# Nexent Docker 回滚指南

## 一键回退

**先暂停业务写入、定时任务和外部流量。命令会直接覆盖选定数据，不再询问，也不会另存新版数据。** 使用原部署上下文和具备备份访问权限的账号，在新版源码或离线包根目录执行。即使新版 Management 启动失败也可以进入回退。

```bash
bash deploy.sh --rollback docker
```

升级和回退共用数据目录中的互斥锁。如果提示已有任务，请按[升级指南](./upgrade-guide)核对持有者，确认所有相关任务已停止后再清理残留锁。

### 选择恢复点

**不支持一键回退到 `latest`。** 如果升级前的 Management（旧版 Config）镜像标签为 `latest`，脚本会在 `~/nexent-backups/.no-backup-docker-*.json` 中记录该实例跳过备份的 UTC 时间。如果默认目录中没有比这次记录更新的恢复点，默认回退会在停服前退出，避免误用旧备份。可用 `--backup-dir` 明确选择其他有效恢复点，数据将恢复到所选时间。历史恢复点若记录的是 `latest` 镜像，即使指定 `--backup-dir` 或 `--reuse-from` 也无法一键回退。

脚本默认只扫描当前用户的 `~/nexent-backups/`，用 Docker 守护进程 ID 识别实例，按目录名中的 UTC 时间选择最近一次升级。最新恢复点未完成、损坏或已成功回滚时，脚本会停止。同一秒有多个匹配项时，需手动指定。

**升级时 `--backup-dir` 指定父目录，回滚时必须指定某一次升级的完整目录。** 如果升级时使用了自定义位置，省略该参数可能选中默认目录中的旧备份。请将下例中的 `point` 换成升级日志打印的恢复目录，将 `/opt/nexent/previous` 换成旧部署目录。

```bash
point=/mnt/backup/nexent/upgrade-docker-20261221-080000-AbCdEf
test -f "$point/config/rollback.json" && \
  bash deploy.sh --rollback docker --backup-dir "$point" --reuse-from /opt/nexent/previous
```

- `--backup-dir` 指向含 `config/rollback.json` 的外层目录。内层 `docker-时间戳/` 只存放数据。独立备份和旧格式备份请按下文手工恢复。
- `--reuse-from` 可省略，默认使用升级时记录的旧部署目录。脚本会将原配置写回该目录。若已原地更新代码，请指定另存的可写旧版目录，保留匹配的 `VERSION`、部署文件和官方技能压缩包。
- 可追加 `--verify-script /opt/check-nexent`。脚本必须可执行，接收一个参数 `docker`，返回非零表示回滚验收失败。

保留旧版 Compose 文件和本地镜像。镜像 ID 必须与升级前一致。Compose CLI 需支持 JSON 配置渲染、`--no-env-resolution` 和 `--pull never`。Elasticsearch、MinIO 和 Redis 必须仍在原挂载上运行，请勿先执行 `docker compose down`。

### 七个阶段和故障处理

1. 选择恢复点并核对实例。
2. 预检旧版本、备份完整性、存储和镜像，打印目标版本及覆盖范围。前两步失败不会停服。
3. 停止写入服务和应用使用的 PostgreSQL 实例。
4. 用备份覆盖原挂载上的 PostgreSQL 数据、技能、项目配置和 nginx 目录，从旧部署包重新加载官方技能压缩包。
5. 将备份的环境配置和部署选项写回旧部署目录。
6. 用旧版 Compose 清单和本地镜像依次恢复数据库、原认证服务和应用。
7. 检查容器健康状态和数据库实例标识。如指定 `--verify-script`，再执行该脚本。

除原 Compose 健康检查外，脚本还检查 Management（旧版为 Config）和 Runtime。v2.4.x 和 v2.5.x 使用容器内的 `/docs`，v2.6.0 及以后使用 `/health/ready`。两项均需返回 HTTP 200。

Elasticsearch、MinIO、Redis、日志、轨迹、工作区和旧 Supabase 存储原地复用。升级后对这些数据的修改会保留，已删除的附件或索引不会随数据库回滚而恢复。

从第 3 阶段起，发生错误（包括验收脚本失败）时，脚本会尝试停止写入服务。保持停写，检查实际服务状态和恢复目录中的 `rollback.log`。若 `rollback-state.json` 为 `restoring` 或 `failed`，确认原进程已退出并排除故障后，指定**同一个恢复点**重试。`done` 表示已成功回滚，脚本会拒绝再次覆盖。

恢复流量和定时任务前，用原账号登录，打开历史对话和附件，用已知文档验证知识库检索，再检查工具调用和工作台。恢复目录包含密钥，请限制访问并保留原始文件和状态记录。

## 手工恢复旧格式或独立备份

准备升级前的备份目录 `docker-时间戳/` 和当时使用的部署目录。旧部署目录中应保留原版 `deploy.sh`、`VERSION`、`deploy/env/.env`、`deploy/docker/deploy.options` 以及当时使用的 `deploy/env/monitoring.env`。备份方法见 [Docker 升级指南](./upgrade-guide)。

### 1. 停止写入

暂停用户请求和自动任务，等待在途任务结束，另存备份之后需要保留的数据。旧业务容器仍在运行时，先停止所有会写入目标目录或卷的容器。旧容器已经移除也可以恢复，最后用旧部署目录中的脚本重新创建业务容器。

### 2. 将备份恢复到原挂载位置

常规升级的文件备份默认位于执行命令机器上的 `~/nexent-backups/upgrade-docker-*/docker-时间戳/`。请完整保留外层恢复目录中的原配置、镜像清单和进度记录。单独运行备份脚本时，`docker-时间戳/` 直接位于 `~/nexent-backups/` 下。两种方式均可用 `--backup-dir` 更改父目录。下例为指定 `--backup-dir /mnt/backup/nexent` 的独立备份。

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

### 3. 在旧部署目录执行部署命令

确认镜像版本与升级前一致，进入保存了旧版 `deploy.sh` 的部署目录执行命令。下面以 `/opt/nexent/previous` 为例，请替换为实际旧部署目录。

```bash
cd /opt/nexent/previous && bash deploy.sh docker
```

如需显式指定原镜像版本，可在命令末尾添加 `--version X.Y.Z`，将 `X.Y.Z` 换成原版本号。使用旧离线包且需要重新加载镜像时，在旧包根目录执行 `bash deploy.sh --load-images --defaults docker`。

部署完成后，用 `docker ps -a --filter label=com.docker.compose.project=nexent` 检查容器状态。登录并打开一段备份前的会话或附件，确认数据可读后再恢复流量和自动任务。
