# Nexent Docker 升级指南

本文适用于使用 Docker Compose 部署的 Nexent。建议在无人使用或业务低峰窗口执行。备份前必须停止业务写入，但不需要停止容器。

升级和回滚需要宿主机安装 Python 3.9+ 和 tar。保留原部署目录、配置及旧镜像。有可用恢复点时，从新版根目录执行 `bash deploy.sh --rollback docker` 可恢复默认备份目录中当前实例最近一次升级前的选定数据。若升级时自定义了备份位置，回退时需用 `--backup-dir` 指定该次升级生成的完整目录。详见 [Docker 回滚指南](./rollback-guide)。

> ⚠️ 精简备份适用于已停写、存储格式兼容且原卷可复用的升级。不会复制 Elasticsearch、MinIO、Redis、日志、轨迹、监控、工作区、插件或旧 Supabase 数据。若要改变存储版本、路径或格式，请先单独备份受影响的数据并验证恢复能力。

## 1. 升级前检查和备份

确认当前 Docker 上下文连接原主机，`nexent-management` 容器（旧版为 `nexent-config`）正在运行。备份目录必须位于 `ROOT_DIR` 之外。保留原部署包、镜像和 `deploy/env/.env`。先暂停用户写入、API 写入及定时任务，等待在途请求结束。保留原始存储及其挂载信息，确认旧部署包可以重新提供官方技能安装包。

```bash
docker context show
docker ps -a --filter label=com.docker.compose.project=nexent
```

**升级前请检查 Management（旧版 Config）的镜像标签。** 只有当前镜像显式标记为 `latest`（包括 `:latest@sha256:…`）时，脚本才按本地开发版本自升级处理，跳过配置和数据的自动备份，不生成一键回退所需的恢复点。即使指定 `--backup-dir` 也会跳过。其他标签（含自定义标签）仍按常规流程备份。例如，从 `v2.8.3` 升到 `latest` 会备份，从 `latest` 升到 `v2.9.2` 则跳过。其他服务的镜像标签不影响判断。

开发版本自升级需要能写入 `~/nexent-backups/`，用于记录本次跳过备份的时间，防止默认回退误选旧备份。

常规升级会提示写入风险并直接执行备份，无需交互确认。脚本不会拦截请求或自动恢复写入。任何版本都可提前执行以下独立备份命令，另存副本供手动恢复。

```bash
bash deploy/docker/backup.sh
```

脚本核对数据库容器与 `ROOT_DIR/postgresql/data` 的挂载，保留 `ROOT_DIR` 原目录名及其下的 `postgresql/data/`、`skills/` 和已有的 `project-config/`、`nginx/`。官方资源、运行工作区和额外命名卷不在备份范围内。升级从新版部署包刷新官方技能，不读取或迁移旧的 `$HOME/nexent` 目录。需要的官方智能体可在升级后重新部署。迁移本地 Supabase 账号前会核实原数据库挂载，清理旧容器时保留数据。

脚本只估算选中项的空间需求，请为 WAL 和文件系统开销预留余量。数据库容器通过 `pg_basebackup` 在线生成物理副本，流式传回并用本地 `tar` 解包。需要本地复制连接权限、足够的 WAL 保留空间，且不支持额外表空间。数据库备份失败会阻止升级，不会退回直接复制运行中的数据目录。

独立备份默认写入 `~/nexent-backups/docker-时间戳/`。看到 `[PASS] Backup complete` 后保留整个目录。不要使用以 `.partial` 结尾的备份。

## 2. 执行升级

脚本检查 `nexent` Compose 项目的 `nexent-management` 容器（旧版为 `nexent-config`）。只要该容器处于 `running` 状态，即使版本相同或健康状态为 `starting`、`unhealthy`，也能进入升级流程。这样，旧服务等待数据库迁移时，升级脚本仍可执行迁移。已有管理容器未运行、两个名称的容器同时存在、归属冲突或 Docker 查询失败时，脚本会中止。切换后仍会检查目标服务是否就绪。

如果两个管理容器都不存在且没有项目命名卷，即使其他容器仍在运行，重跑 `bash deploy.sh docker` 也会按安装流程复用已有的 `ROOT_DIR`，无需清空目录。请沿用原配置和凭据。`--reuse-from` 会按旧 Compose 目录解析指向已有数据的相对路径。**此时不会自动备份，初始化仍可能修改数据库。** 原目录中存在升级或回退锁时，先核实相关任务状态。

升级时，旧业务实例继续运行，直到初始化完成。临时 Management 容器使用目标 Management 镜像。它成功退出后，Compose 才更新所选业务容器。升级前无需执行 `docker stop` 或 `docker compose down`。基础设施更新和实例替换时可能短暂中断。

终端中的 `[upgrade N/6]` 对应以下六个阶段。

1. **检查原部署。** 获取升级锁，检查当前镜像。常规升级在恢复目录保存旧配置、镜像清单和实例信息。两种模式均准备目标版本的配置和镜像。
2. **备份并校验。** 开发版本自升级会提示跳过备份，继续第 3 阶段。常规升级备份 PostgreSQL、技能和选定配置，记录挂载映射并校验文件。完成后 `config/rollback.json` 的 `status` 才会变为 `complete`。
3. **准备基础设施。** 按部署范围更新或检查依赖，等待服务就绪并核对凭据。
4. **初始化应用。** 以下必要步骤通过后才能切换。
   - 检查历史账号和资源审核数据。已有完整账号时跳过 Supabase。若已有账号表但覆盖不全，脚本会告警并继续，需在恢复写入前核对受影响账号。
   - 需要从旧 Supabase 导入时，临时迁移任务先执行初始化 SQL，再按版本顺序执行迁移。到 v2.9.0 时在事务中导入账号、角色和登录凭据。成功后才清理受管的旧认证服务，保留原存储。
   - 准备官方技能压缩包，尝试导入受管环境参数。导入失败会告警。初始化进程获取数据库锁并核对 SQL 记录和校验和。若账号迁移已完成整套 SQL，就跳过重复执行，否则应用所需迁移。
   - 加载系统配置，注册内置工具，安装和检查官方技能，创建或复用工作台并核对发布版本。
5. **切换应用。** 更新所选服务，等待就绪，按需初始化超级管理员。
6. **验收。** 如指定 `--verify-script`，先运行验收脚本。成功或未指定脚本时保存部署选项。未指定时还需按第 3 节人工验收，再恢复写入。

启用 Web HTTPS 时，登录 Cookie 带有 `Secure` 属性。Docker 部署脚本在 HTTP 模式下关闭此属性。通过外层代理终止 TLS 时，按[安装指南](./installation)核对 `NEXENT_WEB_PUBLIC_ORIGIN`。

### 2.1 在线升级

建议将目标版本放在新目录，保留旧目录供回滚使用。下例从新版根目录执行，将旧目录和备份父目录替换为实际路径。省略 `--backup-dir` 时使用 `~/nexent-backups/`。

```bash
cat VERSION
bash deploy.sh docker --reuse-from /opt/nexent/previous --backup-dir /mnt/backup/nexent
```

旧目录须包含 `deploy/env/.env`。脚本会用旧配置覆盖当前目录的 `.env`，并在旧目录中存在 `monitoring.env` 和当前平台的 `deploy.options` 时覆盖对应文件。旧目录中的配置保持不变。在线升级无需 `--load-images`。

如果在原目录更新，先另存一份完整的旧部署包并记录原镜像版本。更新到目标版本后运行 `bash deploy.sh docker`。回滚时用 `--reuse-from` 指向另存的旧版目录。

升级默认复用已保存的部署选项，跳过交互界面。可追加 `--version X.Y.Z` 指定镜像版本。独立备份也可用 `--backup-dir` 指定相同的父目录。升级前应确认 `deploy/docker/deploy.options` 中的组件、端口策略和镜像源与原环境一致。详见 [Docker 安装部署](./installation.md#在线部署)。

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

切换时，脚本会移除旧版 `nexent-config`、`nexent-data-process` 和 `nexent-northbound` 等已被替代的受管容器。新版主 Compose 文件已经包含 Gateway 和 Ops。

## 3. 升级后检查

开发版本自升级请查看 `logs/deploy/` 中的部署日志。常规升级还需检查终端打印的本次恢复目录，默认是 `~/nexent-backups/upgrade-docker-*/`。其中 `config/` 保存原始配置和 `images.txt`，`docker-*/` 保存持久化文件。`images.txt` 只记录镜像引用，旧版镜像需另行保留。备份包含密钥，请限制访问。`progress.log` 记录阶段和结果，详细日志见 `logs/deploy/`。

可以追加 `--verify-script /absolute/path/check.sh`。脚本必须可信且可执行，接收一个参数 `docker`，返回非零值会使升级失败。未提供时，结果为 `pending-manual-verification`。请使用已有账号验证登录、历史会话、附件、Workbench 和工具调用，确认后再恢复写入。

升级到包含 v2.9.2 用户名补全迁移的版本时，已有用户名保持不变。缺失用户名的账号使用邮箱中 `@` 前的有效部分。忽略大小写后重名或已被占用的前缀留空，仍可使用邮箱登录。请核对历史账号、模型连通性和系统参数，再用一份已知文档验证知识库检索及多轮问答。

**失败时保持停写。** 第 5 阶段开始前，旧业务实例尚未切换，但数据库和共享文件可能已经改变。第 5 阶段及以后失败时，部分或全部服务可能已更新。开发版本自升级不保存配置和数据副本，迁移失败后如需还原，请使用另存的备份。常规原地升级在切换前失败时，脚本会尝试还原已备份的环境文件和部署选项，但不会自动回滚数据。先检查部署日志和实际服务状态，再决定重试或[回滚](./rollback-guide)。重试时会重新检查当前镜像标签。若首次升级生成了恢复点，想恢复到该次升级前的状态，请显式指定首次升级的完整恢复目录。

Docker 升级和回退通过原数据目录下的 `<ROOT_DIR>/.nexent-upgrade.lock.d/` 互斥。正常完成、失败退出或处理 Ctrl+C 后，持有者会释放锁。请勿同时使用新旧两版脚本操作同一实例，旧版的 `.nexent-upgrade.lock` 文件与新锁相互独立。

断电或强制结束进程可能留下锁目录。查看其中的 `owner.json`，核对操作类型、主机、进程号和 UTC 开始时间。即使文件缺失或损坏，也要先确认相关主机上所有升级、回退和迁移任务均已停止，再手动移除该锁目录并重试。脚本不会按时间自动清除锁。

查看 Nexent 及可选监控项目的容器健康状态。

```bash
docker ps -a --filter label=com.docker.compose.project=nexent \
  --format 'table {{.Names}}\t{{.Status}}'
docker ps -a --filter label=com.docker.compose.project=monitor \
  --format 'table {{.Names}}\t{{.Status}}'
```

等待配置了健康检查的容器显示 `healthy`。如有 `unhealthy` 容器，检查部署日志和该容器的日志。再用已有账号登录并打开一段升级前的会话，确认应用能读取原数据。
