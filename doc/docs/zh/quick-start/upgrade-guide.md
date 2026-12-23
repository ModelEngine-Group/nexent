# Nexent Docker 升级指南

本文适用于使用 Docker Compose 部署的 Nexent。建议在无人使用或业务低峰窗口执行。备份前必须停止业务写入，但不需要停止容器。

升级和回滚需要宿主机安装 Python 3.9+ 和 tar。保留原部署目录、配置及旧镜像。从新版根目录执行 `bash deploy.sh --rollback docker` 可恢复默认备份目录中当前实例最近一次升级前的选定数据。若升级时自定义了备份位置，回退时需用 `--backup-dir` 指定该次升级生成的完整目录。详见 [Docker 回滚指南](./rollback-guide)。

> ⚠️ 精简备份适用于已停写、存储格式兼容且原卷可复用的升级。不会复制 Elasticsearch、MinIO、Redis、日志、轨迹、监控、工作区、插件或旧 Supabase 数据。若要改变存储版本、路径或格式，请先单独备份受影响的数据并验证恢复能力。

## 1. 升级前检查和备份

确认当前 Docker 上下文连接原主机，`nexent-management` 容器（旧版为 `nexent-config`）正在运行。备份目录必须位于 `ROOT_DIR` 之外。保留原部署包、镜像和 `deploy/env/.env`。先暂停用户写入、API 写入及定时任务，等待在途请求结束。保留原始存储及其挂载信息，确认旧部署包可以重新提供官方技能安装包。

第 2 节的部署命令检测到已有正常应用后，会提示写入风险并直接执行文件备份，无需交互确认。脚本不会拦截请求或自动恢复写入。以下独立备份命令仅用于提前另存一份副本，可跳过。

```bash
bash deploy/docker/backup.sh
```

脚本核对数据库容器与 `ROOT_DIR/postgresql/data` 的挂载，保留 `ROOT_DIR` 原目录名及其下的 `postgresql/data/`、`skills/` 和已有的 `project-config/`、`nginx/`。官方资源、运行工作区和额外命名卷不在备份范围内。升级从新版部署包刷新官方技能，不读取或迁移旧的 `$HOME/nexent` 目录。需要的官方智能体可在升级后重新部署。迁移本地 Supabase 账号前会核实原数据库挂载，清理旧容器时保留数据。

脚本只估算选中项的空间需求，请为 WAL 和文件系统开销预留余量。数据库容器通过 `pg_basebackup` 在线生成物理副本，流式传回并用本地 `tar` 解包。需要本地复制连接权限、足够的 WAL 保留空间，且不支持额外表空间。数据库备份失败会阻止升级，不会退回直接复制运行中的数据目录。

独立备份默认写入 `~/nexent-backups/docker-时间戳/`。看到 `[PASS] Backup complete` 后保留整个目录。不要使用以 `.partial` 结尾的备份。

## 2. 执行升级

脚本检查 `nexent` Compose 项目的 `nexent-management` 容器（旧版为 `nexent-config`）。容器运行中且健康检查通过（或没有配置健康检查）时，进入升级。未发现应用时还会检查同项目的容器、命名卷和数据根目录。空环境执行首次安装并跳过备份。仅有 `.env` 不会触发升级。即使版本相同，已有正常应用也会执行升级。应用异常、存在未确认的遗留资源或查询失败时，脚本会中止，请先核对环境。

升级时，旧业务实例继续运行，直到初始化完成。临时 Management 容器使用目标 Management 镜像。它成功退出后，Compose 才更新所选业务容器。升级前无需执行 `docker stop` 或 `docker compose down`。基础设施更新和实例替换时可能短暂中断。

1. 检查旧部署，记录原配置和镜像清单，准备目标配置和镜像。
2. 提示写入风险，复制持久化文件并检查备份结果。
3. 更新或检查基础设施，确认依赖就绪并准备凭据。
4. 初始化应用。任一必要步骤失败都会阻止切换。
   - 检查应用数据库的账号表。若只有旧成员表，定位并按需启动原 Supabase 数据库。此时保留旧表的邮箱和角色字段。
   - 仅在需要导入历史账号时，临时 Management 容器先执行初始化 SQL，再按文件名的版本顺序执行迁移。到 v2.9.0 时，在同一事务中迁移账号、角色和登录凭据。全部 SQL 成功后才清理受管的旧 Supabase 服务，保留原存储。
   - 同步官方 Skills 压缩包，导入环境配置（失败仅告警）。获取 SQL 锁，校验初始化和迁移记录，跳过已完成且校验和一致的 SQL，执行剩余迁移。
   - 加载系统配置，注册内置工具，补装并检查官方 Skills，创建或复用 Workbench，发布或核对已有版本。
5. 更新应用，等待就绪，按需初始化超级管理员。
6. 如已指定验收脚本，执行通过后保存部署选项。默认直接保存选项并标记待人工验收。按第 3 节检查通过后，手工恢复写入。

Web 默认给登录 Cookie 加上 `Secure`。如果内网仍通过 HTTP 直连 Web，升级前在 `deploy/env/.env` 中设置 `NEXENT_AUTH_COOKIE_SECURE=false`，让浏览器能保存会话。通过 HTTPS 反向代理访问时保留默认值 `true`，即使代理和 Web 之间使用 HTTP。

### 2.1 在线升级

在能够访问 GitHub 和所需镜像仓库的环境中，使用当前 Nexent 仓库执行在线升级。先确认当前分支和目标版本，再以快进方式更新。不要用未记录的 `latest` 代替明确版本。

```bash
git branch --show-current
git pull --ff-only
bash deploy.sh docker
```

升级默认复用已保存的部署选项，跳过交互界面。需要指定镜像版本或将备份写入其他磁盘时，可在上面的部署命令后追加 `--version X.Y.Z` 或 `--backup-dir /mnt/backup/nexent`。两项均可省略。独立备份也支持指定同一个备份父目录。升级前应确认 `deploy/docker/deploy.options` 中的组件、端口策略和镜像源与原环境一致。详见 [Docker 安装部署](./installation.md#在线部署)。

如果新旧版本位于不同目录，请在新版本源码根目录执行以下命令来替代上面的部署命令。

```bash
bash deploy.sh docker --reuse-from /path/to/previous/nexent
```

旧目录须包含 `deploy/env/.env`。脚本会用旧配置覆盖当前目录的 `.env`，并在旧目录中存在 `monitoring.env` 和当前平台的 `deploy.options` 时覆盖对应文件。旧目录中的配置保持不变。在线升级无需 `--load-images`。

### 2.2 离线升级

目标主机无法访问公网镜像仓库时，按 [Docker 离线部署](./installation.md#离线部署) 下载与服务器架构匹配的目标版本包，复制到目标主机并解压到新目录：

```bash
unzip 'nexent-<version>-amd64.zip' -d 'nexent-<version>'
cd 'nexent-<version>'
bash deploy.sh \
  --reuse-from /path/to/previous/nexent \
  --load-images \
  --defaults \
  docker
```

`/path/to/previous/nexent` 必须是旧版源码仓库或解压后部署包的根目录，且包含 `deploy/env/.env`。`--reuse-from` 会复用旧目录中的 `.env`、`monitoring.env` 和 Docker 部署选项，`--load-images` 会加载新包中的镜像。ARM64 服务器应使用对应的 `arm64` 包名。

升级时由 `nexent-management` 执行数据库自动迁移，其他后端容器等待 Management 就绪。数据库结构变更使用新增迁移，保留已合并的 SQL 文件。

## 3. 升级后检查

检查终端打印的本次恢复目录，默认是 `~/nexent-backups/upgrade-docker-*/`。其中 `config/` 保存原始配置和 `images.txt`，`docker-*/` 保存持久化文件。`images.txt` 只记录镜像引用，旧版镜像需另行保留。备份包含密钥，请限制访问。`progress.log` 记录阶段和结果，详细日志见 `logs/deploy/`。

可以追加 `--verify-script /absolute/path/check.sh`。脚本必须可信且可执行，接收一个参数 `docker`，返回非零值会使升级失败。未提供时，结果为 `pending-manual-verification`。请使用已有账号验证登录、历史会话、附件、Workbench 和工具调用，确认后再恢复写入。

**失败时保持停写。** 第 6 步之前失败不会主动替换旧业务实例，但数据库或共享文件可能已有修改。切换后失败也不会自动回滚。先核对已完成的迁移和备份，再决定重试或恢复。重试会创建新的备份目录，保留首次升级前的恢复点。

Docker 升级和回退共用原数据目录下的 `<ROOT_DIR>/.nexent-upgrade.lock`。同一时间只能执行一次升级或回退。持锁进程全部退出后，系统自动释放锁。空文件会保留，无需手动删除。运行期间删除它可能导致两个操作同时执行。

查看 Nexent 及可选监控项目的容器健康状态。

```bash
docker ps -a --filter label=com.docker.compose.project=nexent \
  --format 'table {{.Names}}\t{{.Status}}'
docker ps -a --filter label=com.docker.compose.project=monitor \
  --format 'table {{.Names}}\t{{.Status}}'
```

等待配置了健康检查的容器显示 `healthy`。如有 `unhealthy` 容器，检查部署日志和该容器的日志。再用已有账号登录并打开一段升级前的会话，确认应用能读取原数据。
