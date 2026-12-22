# Nexent Kubernetes 升级指南

本文适用于使用 Helm 部署的 Nexent。建议在无人使用或业务低峰窗口执行。备份前必须停止业务写入，但不需要停止 Pod。

升级和回滚需要宿主机安装 Python 3.9+ 和 tar。保留原部署目录、配置及旧镜像。从新版根目录执行 `bash deploy.sh --rollback k8s` 可恢复默认备份目录中当前实例最近一次升级前的选定数据。若升级时自定义了备份位置，回退时需用 `--backup-dir` 指定该次升级生成的完整目录。详见 [Kubernetes 回滚指南](./kubernetes-rollback-guide)。

> ⚠️ 精简备份适用于已停写、存储格式兼容且原卷可复用的升级。不会复制 Elasticsearch、MinIO、Redis、日志、轨迹、监控、工作区、插件或旧 Supabase 数据。若要改变存储版本、路径或格式，请先单独备份受影响的数据并验证恢复能力。

## 1. 升级前检查和备份

确认当前 kubectl 上下文指向目标集群，命名空间为 `nexent`，已有独立的 `nexent` 和 `nexent-infrastructure` release，Config 正在运行。备份写到执行命令的管理机。初始化 Job 需要能与旧 Pod 同时挂载原 PVC。保留原部署包、镜像和 `deploy/env/.env`。先暂停用户写入、API 写入及定时任务，等待在途请求结束。保留原始存储及其挂载信息，确认旧部署包可以重新提供官方技能安装包。

第 2 节的部署命令检测到已有正常应用后，会提示写入风险并直接执行文件备份，无需交互确认。脚本不会拦截请求或自动恢复写入。以下独立备份命令仅用于提前另存一份副本，可跳过。

```bash
bash deploy/k8s/backup.sh --namespace nexent
```

脚本按运行中 PostgreSQL、Config 和 Web 的实际挂载选择应用数据库、技能和项目配置卷，保留实际 PVC 名称。选中的 PVC 必须为 `Bound` 且完整挂载，不支持 `subPath`。无关 PVC 不参与检查。普通文件优先使用 `kubectl cp`，失败时尝试流式传输。容器不包含 tar 时，使用 Bash 和基础文件工具逐文件传输。保留原 Helm 配置、Secret 及 PVC/PV 绑定关系。

脚本只估算选中项的空间需求，请为 WAL 和文件系统开销预留余量。数据库容器通过 `pg_basebackup` 在线生成物理副本，流式传回并用本地 `tar` 解包。需要本地复制连接权限、足够的 WAL 保留空间，且不支持额外表空间。数据库备份失败会阻止升级，不会退回直接复制运行中的数据目录。

独立备份默认写入 `~/nexent-backups/k8s-时间戳/`。看到 `[PASS] Backup complete` 后保留整个目录。不要使用以 `.partial` 结尾的备份。

## 2. 执行升级

脚本在 `nexent` 命名空间检查 Helm release 和 `nexent-config` Deployment。应用 release 已部署，且所属 Config 的预期副本数大于零并全部就绪时，进入升级。未发现应用时还要列出 Deployment、PVC 和集群 PV，检查是否有遗留资源。首次安装可复用独立部署的基础设施。使用预建卷时，显式指定 `--persistence-mode existing`，按需添加 `--existing-claim-prefix <前缀>`。空环境执行首次安装并跳过备份。仅有 `.env` 不会触发升级。即使版本相同，已有正常应用也会执行升级。应用异常、存在未确认的遗留资源或查询失败时，脚本会中止，请先核对环境。

升级时，旧业务实例继续运行，直到初始化完成。独立 Job 使用本次专属的 ConfigMap 和 Secret，复用原 PVC。成功并清理临时资源后，脚本只升级一次应用 release。默认同时更新基础设施，可用 `--release-scope nexent` 仅检查已有基础设施。显式指定 `--direct-upgrade` 会跳过自动备份和系统初始化 Job，仅适用于已初始化且无需重新初始化的应用。基础设施更新和实例替换时可能短暂中断。

1. 检查旧部署，记录原配置和镜像清单，准备目标配置和镜像。
2. 提示写入风险，复制持久化文件并检查备份结果。
3. 更新或检查基础设施，确认依赖就绪并准备凭据。
4. 初始化应用。任一必要步骤失败都会阻止切换。
   - 检查应用数据库的账号表。若只有旧成员表，定位并按需启动原 Supabase 数据库。此时保留旧表的邮箱和角色字段。
   - 仅在需要导入历史账号时，临时 Management Job 先执行初始化 SQL，再按文件名的版本顺序执行迁移。到 v2.9.0 时，在同一事务中迁移账号、角色和登录凭据。全部 SQL 成功后才清理受管的旧 Supabase 服务，保留原存储。
   - 同步官方 Skills 压缩包，导入环境配置（失败仅告警）。获取 SQL 锁，校验初始化和迁移记录，跳过已完成且校验和一致的 SQL，执行剩余迁移。
   - 加载系统配置，注册内置工具，补装并检查官方 Skills，创建或复用 Workbench，发布或核对已有版本。
5. 更新应用，等待就绪，按需初始化超级管理员。
6. 如已指定验收脚本，执行通过后保存部署选项。默认直接保存选项并标记待人工验收。按第 3 节检查通过后，手工恢复写入。

**已有集群要沿用原来的存储模式和卷。** 新版脚本在没有保存或显式指定存储模式时使用 `dynamic`，并在省略 `--storage-class` 时使用集群的默认 StorageClass。升级前核对 `deploy/k8s/deploy.options`、目标命名空间和已有 PVC。旧环境使用静态 hostPath 且没有保存存储模式时，在部署命令中补上 `--persistence-mode local`。使用预建 PVC 的环境应保留原来的 `existing` 设置和卷名。

Web 默认使用带 `Secure` 属性的登录 Cookie。从其他机器验证登录时，请使用已配置的 HTTPS 入口。本机临时验证可按 [Kubernetes 安装部署](./kubernetes-installation#访问您的安装)转发 Web 端口。

### 2.1 在线升级

在能够访问 GitHub 和所需镜像仓库的环境中，使用当前 Nexent 仓库执行在线升级。先确认当前分支和目标版本，再以快进方式更新。

```bash
git branch --show-current
git pull --ff-only
bash deploy.sh k8s
```

升级默认复用已保存的部署选项，跳过交互界面。需要指定镜像版本或将备份写入其他磁盘时，可在上面的部署命令后追加 `--version X.Y.Z` 或 `--backup-dir /mnt/backup/nexent`。两项均可省略。独立备份也支持指定同一个备份父目录。省略 `--version` 时，脚本读取当前部署目录中的 `VERSION`。旧配置中的应用版本不会覆盖本次版本选择。详见 [Kubernetes 安装部署](./kubernetes-installation.md#在线部署)。

如果新旧版本位于不同目录，请在新版本源码根目录执行以下命令来替代上面的部署命令。

```bash
bash deploy.sh k8s --reuse-from /path/to/previous/nexent
```

旧目录须包含 `deploy/env/.env`。脚本会用旧配置覆盖当前目录的 `.env`，并在旧目录中存在 `monitoring.env` 和当前平台的 `deploy.options` 时覆盖对应文件。旧目录中的配置保持不变。在线升级无需 `--load-images`。

### 2.2 离线升级

目标集群无法访问公网镜像仓库时，按 [Kubernetes 离线部署](./kubernetes-installation.md#离线部署) 下载与集群节点架构匹配的目标版本包，复制到能够访问目标集群的管理节点并解压：

```bash
unzip 'nexent-<version>-amd64.zip' -d 'nexent-<version>'
cd 'nexent-<version>'
```

单节点且使用 Docker 容器运行时的集群，可直接加载新包镜像并升级：

```bash
bash deploy.sh \
  --reuse-from /path/to/previous/nexent \
  --load-images \
  --defaults \
  k8s
```

其他单节点或多节点集群，应将新包镜像推送到集群可访问的内部仓库：

```bash
bash deploy.sh \
  --reuse-from /path/to/previous/nexent \
  --push-images \
  --image-registry-prefix registry.example.com/nexent \
  --defaults \
  k8s
```

`/path/to/previous/nexent` 必须是旧版源码仓库或解压后部署包的根目录，且包含 `deploy/env/.env`。`--reuse-from` 会复用旧目录中的 `.env`、`monitoring.env` 和 Kubernetes 部署选项。ARM64 集群节点应使用对应的 `arm64` 包名。

## 3. 升级后检查

检查终端打印的本次恢复目录，默认是 `~/nexent-backups/upgrade-k8s-*/`。其中 `config/` 保存原始配置和 `images.txt`，`k8s-*/` 保存持久化文件。`images.txt` 只记录镜像引用，旧版镜像需另行保留。备份包含密钥，请限制访问。`progress.log` 记录阶段和结果，详细日志见 `logs/deploy/`。

可以追加 `--verify-script /absolute/path/check.sh`。脚本必须可信且可执行，接收一个参数 `k8s`，返回非零值会使升级失败。未提供时，结果为 `pending-manual-verification`。请使用已有账号验证登录、历史会话、附件、Workbench 和工具调用，确认后再恢复写入。

**失败时保持停写。** 第 6 步之前失败不会主动替换旧业务实例，但数据库或共享文件可能已有修改。切换后失败也不会自动回滚。先核对已完成的迁移和备份，再决定重试或恢复。重试会创建新的备份目录，保留首次升级前的恢复点。

升级锁 `nexent-upgrade-lock` 通常在退出时自动释放。若进程被强制终止，先确认没有升级、初始化或迁移仍在运行，再核查并清理`nexent` 命名空间中的同名 ConfigMap。

在目标命名空间检查应用和存储。以下示例使用默认命名空间 `nexent`。

```bash
kubectl get pods -n nexent -o wide
```

确认各业务 Deployment 的就绪副本数符合预期，原有 PVC 仍为 `Bound` 且绑定预期的 PV。Pod 长时间处于 `Pending` 时，检查 PVC 事件和 StorageClass。最后用已有账号登录并打开一段升级前的会话或附件，确认应用实际读取了原数据。
