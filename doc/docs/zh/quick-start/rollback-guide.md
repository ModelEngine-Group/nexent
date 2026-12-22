# Nexent Docker 回滚指南

## 一键回退

**先暂停业务写入、定时任务和外部流量。命令会直接覆盖选定数据，不再询问，也不会另存新版数据。** 使用原部署上下文和具备备份访问权限的账号，在新版源码或离线包根目录执行。即使新版 Config 启动失败也可以进入回退。

```bash
bash deploy.sh --rollback docker
```

默认只扫描当前用户的 `~/nexent-backups/`，根据升级目录名中的 UTC 时间选择当前平台、当前实例最近的恢复点。若最新恢复点未完成、已损坏或已使用，脚本会停止，不会自动尝试更早的备份。同一秒有多个匹配的恢复点时，需手动指定。

**升级时使用了自定义备份位置，回退时必须用 `--backup-dir` 指定具体升级目录。** 省略该参数时，脚本只看默认目录，可能选中更早的一次升级。以下参数可按需组合。

```bash
bash deploy.sh --rollback docker --backup-dir /backup/upgrade-docker-20261221-080000-AbCdEf --reuse-from /opt/nexent/previous --verify-script /opt/check-nexent
```

- `--backup-dir` 指向包含 `config/rollback.json` 的完整升级目录。独立备份和旧格式备份按下文手工恢复。
- `--reuse-from` 默认使用升级时记录的旧部署根目录。旧目录应可写，需包含版本匹配的 VERSION、部署文件及官方技能压缩包。原地更新代码时，请另外准备对应版本的部署包。
- `--verify-script` 接收 `docker`，返回非零表示验收失败。未指定时，请在恢复流量前人工核对登录、对话、附件、知识库、工具和工作台。

脚本依次选择恢复点、预检并打印覆盖范围、停止业务和应用 PostgreSQL、覆盖数据、写回旧配置、启动旧版、检查健康及验收。只覆盖 PostgreSQL、技能、备份中存在的项目配置和 nginx 目录，从旧部署包重新加载官方技能压缩包。ES、MinIO、Redis、日志、轨迹、业务工作区和旧 Supabase 存储原地复用，升级后对这些数据的修改会保留。

请保留原本地镜像和原始挂载。需要支持 JSON 配置渲染、`--no-env-resolution` 和 `--pull never` 的 Compose CLI。脚本核对本地镜像 ID，使用原 Compose 服务清单，复用运行中的 ES、MinIO 和 Redis。旧认证服务重新挂载原数据库和配置卷。

启动和验收时，脚本会在原 Compose 的健康检查之外，确认 Config 和 Runtime 已能响应请求。v2.4.x 和 v2.5.x 检查容器内的 `/docs`，v2.6.0 及以后检查 `/health/ready`。两个服务都必须返回 HTTP 200。超时时可在回退日志中查看未通过的服务及检查项。

回退过程记录在恢复点的 `rollback.log`。预检失败不会停服。开始停服后若失败，脚本会尝试停止写入服务。请保持停写，检查实际服务状态，排除故障后重跑原命令。成功后同一恢复点不会再执行覆盖。请保护包含密钥的恢复点，保留原备份和状态文件。

## 手工恢复旧格式或独立备份

准备升级前的备份目录 `docker-时间戳/` 和当时使用的部署目录。旧部署目录中应保留原版 `deploy.sh`、`VERSION`、`deploy/env/.env`、`deploy/docker/deploy.options` 以及当时使用的 `deploy/env/monitoring.env`。备份方法见 [Docker 升级指南](./upgrade-guide)。

### 1. 停止写入

暂停用户请求和自动任务，等待在途任务结束，另存备份之后需要保留的数据。旧业务容器仍在运行时，先停止所有会写入目标目录或卷的容器。旧容器已经移除也可以恢复，最后用旧部署目录中的脚本重新创建业务容器。

### 2. 将备份恢复到原挂载位置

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

### 3. 在旧部署目录执行部署命令

确认镜像版本与升级前一致，进入保存了旧版 `deploy.sh` 的部署目录执行命令。下面以 `/opt/nexent/previous` 为例，请替换为实际旧部署目录。

```bash
cd /opt/nexent/previous && bash deploy.sh docker
```

如需显式指定原镜像版本，可在命令末尾添加 `--version X.Y.Z`，将 `X.Y.Z` 换成原版本号。使用旧离线包且需要重新加载镜像时，在旧包根目录执行 `bash deploy.sh --load-images --defaults docker`。

部署完成后，用 `docker ps -a --filter label=com.docker.compose.project=nexent` 检查容器状态。登录并打开一段备份前的会话或附件，确认数据可读后再恢复流量和自动任务。
