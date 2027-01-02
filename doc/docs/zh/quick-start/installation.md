# 基于 Docker 安装部署

## 环境准备

如需使用 AIDP，请在部署前[核对配套版本并创建访问密钥](./aidp-setup.md#versions)。Nexent 默认启用内置知识库，两种知识库不能同时启用。

### 🎯 系统要求

| 资源 | 最低要求 | 推荐配置 |
|----------|---------|-------------|
| **CPU**  | 4 核 | 8 核 |
| **内存**  | 8 GiB | 16 GiB |
| **磁盘** | 40 GiB | 100 GiB |
| **架构** | x86_64 / ARM64 | |
| **软件** | Docker Engine 18.09+、Docker Compose v2 | 使用仍受维护的 Docker Engine 和 Compose v2 |

> **💡 注意**：推荐配置适合启用完整应用、数据处理和 Docker 沙箱的环境。模型服务通常独立部署，不计入上表资源。

### 安装 Docker 和 Compose

| 部署主机 | 安装方法 |
| --- | --- |
| Linux 服务器 | 按发行版的官方步骤配置软件仓库，安装 Docker Engine、命令行工具和 Compose 插件，然后启动 Docker 服务。已有 Engine 的主机可单独补装 Compose 插件。[安装 Docker Engine](https://docs.docker.com/engine/install/) · [安装 Compose 插件](https://docs.docker.com/compose/install/linux/) |
| macOS 或 Windows 开发机 | 安装并启动 Docker Desktop，它自带 Docker Engine 和 Compose。Windows 上使用 Linux 容器，并在可运行 Bash 的终端执行后续部署命令。[在 macOS 上安装 Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/) · [在 Windows 上安装 Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) |

用准备执行部署的账号，在同一终端运行以下命令。已有 Docker 环境可以直接从这里开始检查。

```bash
docker version
docker compose version
```

`docker version` 应同时显示 `Client` 和 `Server` 信息，第二条命令应输出 Compose 版本。如果只看到客户端信息并提示连接失败，先确认 Docker 服务或 Docker Desktop 已启动，并检查当前账号能否访问 Docker。检查通过后，在线和离线部署均可继续。

## 🚀 快速开始

- [在线部署](#在线部署)
- [离线部署](#离线部署)
- [升级已有实例](./upgrade-guide) · [回滚到旧版本](./rollback-guide)

### 在线部署

#### 1. 下载和设置

```bash
git clone https://github.com/ModelEngine-Group/nexent.git
cd nexent
```

首次部署前如需指定配置，请将 `deploy/env/.env.example` 复制为 `deploy/env/.env`。如果已有 `deploy/env/.env`，请直接编辑该文件。使用 AIDP 时，请在此文件中[填写连接信息](./aidp-setup.md#configure)。

管理员密码和数据存储目录也可在此设置。部署脚本会保留已有值，补充模板中新增的变量。若运行脚本时没有 `deploy/env/.env`，脚本优先复用旧版 `docker/.env`，否则从模板创建。

#### 2. 部署选项

运行以下命令开始部署：

```bash
bash deploy.sh docker
```

如果没有 `nexent-management`、旧版 `nexent-config` 和项目命名卷，脚本会按安装流程部署，**可以直接复用非空的 `ROOT_DIR`**，默认路径为 `~/nexent-data`。如果上次安装在基础设施启动后中断，修复问题后可直接重跑上述命令，无需先移除其他容器。重新部署时请沿用原 `deploy/env/.env` 中的凭据。安装流程会按需执行数据库迁移，不会自动备份。

如果 `nexent` 项目中只有一个管理容器且状态为 `running`，脚本会自动进入升级流程，默认复用已保存的选项。旧容器的健康状态不影响升级识别。已有管理容器未运行、归属冲突或 Docker 查询失败时，脚本会中止。常规升级在初始化和替换前将备份写入执行命令的机器上的 `~/nexent-backups/`，可用 `--backup-dir /mnt/backup/nexent` 更改位置。

**如果升级前的 Management（旧版 Config）镜像标签为 `latest`，脚本按本地开发版本自升级处理，跳过自动备份，本次升级无法一键回退。** 升级前请先暂停业务写入并按[升级指南](./upgrade-guide.md)核对备份方式。

安装器根据端口策略选择 `deploy/docker/compose/docker-compose.yml`（开发）或 `docker-compose.prod.yml`（生产）。两份主配置都包含 Gateway 和 Ops，无需叠加其他文件。可选的外部监控服务仍使用 `docker-compose-monitoring.yml`。

部署脚本用目标 Management 镜像运行一次性容器，检查并应用待执行的 SQL，初始化并发布工作台。成功后才启动或更新应用。容器退出后自动删除，输出保存在部署日志中。常驻的 `nexent-management` 和 `nexent-runtime` 只等待迁移就绪。直接执行 `docker compose up` 无法初始化空库或应用新迁移。

旧部署在其他目录时，可在新源码根目录执行 `bash deploy.sh docker --reuse-from /path/to/previous/nexent`。这会用旧配置覆盖当前目录的对应文件。

安装开始时，终端会显示本次部署日志的路径。日志默认保存在仓库或离线包根目录的 `logs/deploy/deploy-YYYYMMDD-HHMMSS.log`。如果部署失败，打开终端提示的文件，查看镜像加载、拉取或 Compose 启动阶段的具体报错。安装器生成的 Elasticsearch API Key 保存在 `deploy/env/.env` 的 `ELASTICSEARCH_API_KEY` 中。

在线首次安装时，默认通过 Bash TUI 选择部署参数。可使用方向键或 `j/k` 移动，空格切换多选项，回车确认，`b`/Backspace 返回上一步，`q` 退出。

**组件组合**

| 组件 | 默认选择 | 用途 |
| --- | --- | --- |
| `infrastructure` | 必选 | 提供 Elasticsearch、PostgreSQL、Redis 和 MinIO。 |
| `application` | 是 | 启动 Web、Gateway、Management、Runtime、MCP 和 Ops 服务。需要访问网页、运行智能体或查看运行轨迹时，保留此项。 |
| `terminal` | 否 | 为智能体的终端工具提供 OpenSSH 服务。 |
| `monitoring` | 否 | 将遥测数据发送到所选 OpenTelemetry 后端。 |

如果部署摘要里有`data-process`，请先核对安装包版本。以v2.9.3为例，这个组件默认启用，负责解析文件并导入知识库。当前分支由Management清洗文件，Runtime负责索引和检索。部署时保留`application`即可，无需在`--components`中另加`data-process`。从旧版升级前，请先等队列中的任务和正在导入的文件全部处理完毕。

**沙箱模式**默认选用轻量镜像（`lightweight`）。如果 Skill 依赖文档处理、设计或前端构建工具，可选择 `full` 镜像。Runtime 根据执行策略创建和复用沙箱容器。

**端口策略**默认为 `development`，会向宿主机发布数据库和内部服务的调试端口。`production` 收起这些端口，基础应用仍发布 Web、Gateway 和 Ops，默认分别为 3000、5013 和 5016。

**镜像来源**默认为 `general`（标准公开仓库）。也可以选 `mainland`（中国大陆镜像源），或用 `local-latest` 复用本地已有的 Nexent 应用镜像。

要跳过配置菜单，可使用 `--defaults` 并按需覆盖选项。以下命令分别演示不同的安装方式，选择其中一条执行即可。

```bash
# 使用已保存的 deploy.options 或内置默认值，不进入 TUI
bash deploy.sh docker --defaults

# 默认组件组合，development 端口策略，标准镜像源
bash deploy.sh docker --defaults --components infrastructure,application --port-policy development --image-source general

# 同时启用终端工具
bash deploy.sh docker --components infrastructure,application,terminal

# Use a mainland registry
bash deploy.sh docker --defaults --image-source mainland

# Use local application images tagged latest
bash deploy.sh docker --defaults --image-source local-latest
```

#### HTTPS（可选）

Web 容器内的 Nginx 固定监听 3000，每次部署只启用一种协议。使用 `--https-mode disabled` 启用 HTTP。启用 HTTPS 时，可按下方示例选择证书来源。切换协议会短暂中断现有连接。

可交互启用（安装器只询问一个问题：HTTPS 模式），也可非交互启用：

```bash
# 自签证书（内网部署推荐）
bash deploy.sh docker --defaults --https-mode self-signed

# 使用自己的证书（路径也可以预先写入 deploy/env/.env）
bash deploy.sh docker --defaults --https-mode custom --https-cert-file /path/to/server.pem --https-key-file /path/to/server.key
```

- **self-signed**：安装器生成 99 年有效期的自签证书（私钥不加密），保存在 `<ROOT_DIR>/nginx/ssl/`，重复部署时自动复用。SAN 条目从部署主机网卡自动探测（排除回环与 Docker 网桥）；如需指定，在 `deploy/env/.env` 预填 `NEXENT_HTTPS_SAN`（例如 `NEXENT_HTTPS_SAN=10.0.0.5,example.com`）。浏览器会提示证书不受信任，将证书导入系统信任链后即可消除。
- **custom**：通过 `NEXENT_HTTPS_CERT_FILE` 与 `NEXENT_HTTPS_KEY_FILE` 指定 PEM 证书与私钥。安装器在部署前校验证书对（PEM 格式、证书与私钥匹配、有效期）。支持加密私钥：通过 `NEXENT_HTTPS_KEY_PASSPHRASE` 或 `--https-key-passphrase` 提供密码；与其他部署凭证一致，密码以明文保存在 `deploy/env/.env` 中。
- 使用 OAuth 或 CAS 登录时，请把对应的 `OAUTH_CALLBACK_BASE_URL` 或 `CAS_CALLBACK_BASE_URL` 设为浏览器实际使用的地址，例如 `https://nexent.example.com:3000`。如已配置固定的对话分享地址，也请更新 `SHARE_BASE_URL`。
- 如要切回 HTTP，使用 `--https-mode disabled` 重新部署。Nginx 在 3000 端口提供 HTTP，证书文件保留供下次使用。

部署成功后，非敏感部署选项会保存到 `deploy/docker/deploy.options`。`--defaults` 会优先复用该文件；文件不存在时使用内置默认值。下次交互部署时可选择复用本地配置或重新全量配置。

#### 自定义 Web 转发

使用支持自定义路由的 Web 镜像和 Compose 文件部署后，将 Nginx 片段放到宿主机的 `${ROOT_DIR}/nginx/routes.d/`，文件名以 `.conf` 结尾。Web 容器以只读方式挂载整个目录，并在已有 `server` 块内加载这些文件。部署脚本会创建这个目录。直接使用 Compose 时，可先手动创建目录。

例如，将下面的配置保存为 `reports.conf`：

```nginx
location /reports/ {
    proxy_pass http://reports:8080/;
    proxy_set_header Host $proxy_host;
    proxy_set_header Cookie "";
    proxy_set_header Authorization "";
}
```

`reports` 必须能从 Web 容器解析并访问。请求 `/reports/summary?year=2026` 会转发为 `/summary?year=2026`。部署前缀为 `/team/web` 时，访问 `/team/web/reports/`，片段里依然写 `/reports/`。路由重叠时遵循 Nginx 的 `location` 匹配顺序。

保存片段后，先校验再重载。校验失败时，Nginx 继续使用已加载的配置。

```bash
docker exec nexent-web nginx -t && docker exec nexent-web nginx -s reload
```

#### 首次安装的管理员密码

安装完整应用时，系统会创建超级管理员 `suadmin@nexent.com`。首次安装前可在 `deploy/env/.env` 中设置 `NEXENT_SUPER_ADMIN_PASSWORD`，默认值为 `Nexent@123`。脚本自动创建账号后，会在终端显示此次使用的密码。使用离线包并显式指定 `--config` 时，按提示输入并确认密码，终端会隐藏输入内容。

### 离线部署

目标服务器无法访问公网镜像仓库时，可从 GitHub Actions 获取已经打包好的离线部署包：

1. 登录 GitHub，打开 [Build Offline Deployment Package](https://github.com/ModelEngine-Group/nexent/actions/workflows/build-offline-package.yml)。
2. 选择目标版本对应的成功运行记录，在页面底部的 **Artifacts** 中下载与服务器架构匹配的压缩包。
3. `amd64` 服务器下载 `nexent-<version>-amd64.zip`，ARM64 服务器下载 `nexent-<version>-arm64.zip`。

GitHub Actions 构建产物默认保留 30 天。如果目标版本的产物已过期，请联系维护者重新运行工作流。

下载后，将压缩包复制到离线服务器。把下例中的文件名替换为实际下载的文件名，再解压并运行安装脚本。

```bash
unzip 'nexent-<version>-amd64.zip' -d nexent
cd nexent
```

使用 AIDP 时，请先在解压目录的 `deploy/env/.env` 中[填写连接信息](./aidp-setup.md#configure)，再执行部署命令。

```bash
bash deploy.sh --load-images docker
```

离线包默认跳过配置菜单。包内 `manifest.yaml` 列出了打包时选定的组件和镜像。官方工作流包含基础设施、应用和终端工具镜像。需要启用终端工具或重新选择组件时，可以添加 `--config`。离线环境所选组件及沙箱模式所需的镜像须已包含在包内或预先导入服务器。

```bash
bash deploy.sh --load-images --config docker
```

如果服务器上保留了旧部署目录，可通过 `--reuse-from` 复用其中的环境配置和部署选项：

```bash
bash deploy.sh \
  --reuse-from /path/to/previous/nexent \
  --load-images \
  docker
```

指定目录必须是旧版源码仓库或解压后部署包的根目录，并包含 `deploy/env/.env`。该参数会导入旧 `.env`、保留其已有值，并立即追加当前包 `.env.example` 新增的变量。存在 `monitoring.env` 和 Docker `deploy.options` 时也会复用；Docker 派生配置由新版本脚本重新生成。`--reuse-from` 可与 `--config`、`--defaults` 或 `--push-images` 组合使用。

如果需要先将镜像推送到目标环境可访问的内部仓库：

```bash
bash deploy.sh \
  --push-images \
  --image-registry-prefix registry.example.com/nexent \
  docker
```

未传入仓库前缀时，脚本会先询问前缀；随后 `push-images.sh` 会在推送前询问仓库用户名和密码。

### 访问您的安装

1. HTTP 部署使用 `http://部署主机:3000`，HTTPS 部署使用 `https://部署主机:3000`。使用 HTTPS 时请填写证书上的主机名。
2. 使用超级管理员 `suadmin@nexent.com` 及首次安装时的密码登录。在 **租户资源** 中创建租户并邀请租户管理员。
3. 使用租户管理员账号登录，按需配置模型和资源。具体操作见[用户指南](../user-guide/home-page)。

Docker 部署脚本根据 Web 的 HTTPS 模式设置登录 Cookie。启用 HTTPS 时设置 `Secure`，选择 `--https-mode disabled` 时设置 `NEXENT_AUTH_COOKIE_SECURE=false`。

反向代理应保留浏览器请求的 `Host`。Web 使用 HTTPS 时，会话续期自动支持标准端口 443。若代理终止 TLS 后通过 HTTP 转发到 Web，或浏览器使用自定义端口，请在 `deploy/env/.env` 设置 `NEXENT_WEB_PUBLIC_ORIGIN`，直接使用 Helm 时设置 `global.webPublicOrigin`。值为浏览器访问的协议、主机和可选端口，例如 `https://chat.example.com:8443`。部署前缀另由 `NEXT_PUBLIC_BASE_PATH` 配置。

在部署主机检查容器状态及 Web、Gateway 和 Ops。下例使用 HTTP 和默认端口。启用 Web HTTPS 时，用证书对应的 HTTPS 地址检查 `/healthz`。若修改了 `OPS_PORT`，将 5016 换成实际端口。

```bash
docker ps -a --filter label=com.docker.compose.project=nexent
curl --fail http://localhost:3000/healthz
curl --fail http://localhost:5013/health/ready
curl --fail http://localhost:5016/health/ready
```

如果 Web 已经打开，但调用管理接口失败，可以用 Gateway 镜像自带的 `curl` 从容器内检查 Management 和 Runtime 是否就绪。以下命令也适用于仅在容器网络内提供 Management 服务的生产端口策略。

```bash
docker exec nexent-gateway curl --fail --show-error --silent --noproxy '*' --max-time 5 http://nexent-management:5010/health/ready
docker exec nexent-gateway curl --fail --show-error --silent --noproxy '*' --max-time 5 http://nexent-runtime:5014/health/ready
```

历史账号迁移、管理员账号异常和数据恢复请参阅[统一迁移与排障手册](https://github.com/ModelEngine-Group/nexent/blob/develop/deploy/sql/tools/supabase_to_postgres/README.md)。


## 📦 服务架构

Nexent 采用微服务架构，通过 Docker Compose 进行部署。

**应用服务**

| 服务 | 描述 | 默认端口 |
|---------|-------------|--------------|
| nexent-web | Web 界面，浏览器请求通过 Gateway 访问后端 | 3000 |
| nexent-gateway | 统一 API 入口，负责身份校验并向 Management、Runtime 和 Ops 转发请求 | 5013 |
| nexent-management | Management 服务，负责配置、资源管理和北向业务 API | 5010 |
| nexent-runtime | 智能体运行时 API | 5014 |
| nexent-mcp | MCP 管理与工具服务 | 5011/5015 |
| nexent-ops | 运维指标和历史轨迹查询 | 5016 |

**基础设施服务**

| 服务 | 描述 |
|---------|-------------|
| nexent-postgresql | 关系型数据库 |
| nexent-elasticsearch | 搜索引擎和索引服务 |
| nexent-minio | S3 兼容对象存储 |
| redis | 缓存、分布式锁和任务消息代理 |

**可选服务**

| 服务或组件 | 描述 |
|---------|-------------|
| nexent-openssh-server | AI 智能体 SSH 终端 |
| monitoring | 安装 OpenTelemetry Collector，并按所选后端启动对应的监控服务 |

**按需执行环境**

| 组件 | 描述 |
|---------|-------------|
| nexent-sandbox | Runtime 按策略创建的隔离执行环境，用于运行模型生成的代码和 Skill 脚本 |

## 💾 数据持久化

Docker 部署将数据库、对象存储和原始轨迹保存到宿主机目录。默认根目录是运行部署脚本的用户的 `$HOME/nexent-data`，可以在 `deploy/env/.env` 中通过 `ROOT_DIR` 指定其他位置。

| 数据 | 默认挂载方式和位置 |
| --- | --- |
| PostgreSQL | 宿主机目录 `${ROOT_DIR}/postgresql/data` |
| Elasticsearch | 宿主机目录 `${ROOT_DIR}/elasticsearch` |
| Redis | 宿主机目录 `${ROOT_DIR}/redis` |
| MinIO | 宿主机目录 `${ROOT_DIR}/minio/data` |
| 会话轨迹 | 宿主机目录 `${ROOT_DIR}/trajectory`，默认挂载到容器内的 `/mnt/nexent-data/trajectory`，供 Management、Runtime 和 Ops 共用 |
| 技能和项目配置 | `${ROOT_DIR}/skills` 和 `${ROOT_DIR}/project-config` |
| Web 证书和自定义路由 | `${ROOT_DIR}/nginx/ssl` 和 `${ROOT_DIR}/nginx/routes.d` |
| 服务日志 | 宿主机 `${ROOT_DIR}/logs`，容器内固定为 `/mnt/nexent-data/logs` |
| 官方技能压缩包 | `${ROOT_DIR}/official-skills-zip`，Management 只读挂载到 `/mnt/nexent/official-skills-zip` |
| 官方智能体 | `${ROOT_DIR}/official-agents`，Management 读写挂载到 `/mnt/nexent/official-agents` |
| 智能体运行工作区 | `${ROOT_DIR}/agent-workspace`，Runtime 挂载到 `/mnt/nexent/workdir`，与沙箱共享 |

Nginx 将访问日志写入标准输出，将 `crit` 及以上错误写入标准错误。Compose 在宿主机的 `${ROOT_DIR}/logs/web/` 中保存 `nexent_web.log`、`nexent_web_error.log` 和 `nexent_web_crond.log`。crond 诊断和轮转任务输出只写入 `nexent_web_crond.log`。各文件独立轮转，容器重建后仍保留日志、归档和轮转状态。

Web 访问日志以本地时间开头（`YYYY/MM/DD HH:MM:SS`），随后是相对于站点根目录的请求路径。路径中的分享令牌和邀请码使用占位符，例如 `/api/share/{share_token}/assets/123/download`。会话 ID、资产 ID、附件名及其他普通路径值保留原样，包括返回 304 的静态文件和返回 404 的未知路径。日志省略查询参数。错误日志也以相同格式记录返回 4xx 或 5xx 的请求。

Web 和 Gateway 共用 `deploy/env/.env` 中的文件日志轮转参数。修改后重新部署即可生效。

| 环境变量 | 默认值 | 含义 |
| --- | --- | --- |
| `LOG_ROTATION_INTERVAL` | `1` | 轮转间隔，单位为天，须为正整数。 |
| `LOG_MAX_BYTES` | `52428800`（50 MiB） | 按大小提前轮转的阈值，单位为字节。设为 `0` 只按时间轮转。 |
| `LOG_BACKUP_COUNT` | `30` | 保留的归档份数。设为 `0` 保留全部归档。 |

时间间隔按本地日期计算。例如，间隔为 3 天，周一下午轮转后，到周四零点即可再次轮转。非空文件提前达到大小阈值时也会轮转。Web 每分钟检查一次，Gateway 在写入日志时检查。

### 卸载 Docker 部署

请在仓库根目录使用统一卸载入口：

```bash
# 停止并删除容器；是否删除持久化数据由交互确认
bash uninstall.sh docker

# 非交互卸载并保留数据
bash uninstall.sh docker --keep-volumes

# Remove volumes and deployment-managed data directories
bash uninstall.sh docker --delete-volumes true

# Remove containers, volumes, and deployment-managed data directories
bash uninstall.sh docker delete-all
```

如果后续需要复用已有数据，请使用 `--keep-volumes`。选择删除数据时，脚本会清理 `${ROOT_DIR}` 下的数据库、对象存储、技能等服务目录，也会删除 `logs`、`trajectory`、`memory-provider-plugins` 和 `nginx`（含证书和私钥）。请事先备份需要保留的文件。脚本会保留根目录和其他非部署目录。

## 🔌 端口映射

下表列出 `development` 策略下常用的宿主机映射。`production` 策略默认发布 Web、Gateway 和 Ops 端口。

| 服务 | 内部端口 | 外部端口 | 描述 |
|---------|---------------|---------------|-------------|
| Web 界面 | 3000 | 3000 | 通过部署时选择的 HTTP 或 HTTPS 访问 |
| Gateway API | 5013 | 5013 | Web 和北向 API 的统一入口 |
| Ops API | 5016 | 5016 | 运维与历史轨迹服务 |
| Management API | 5010 | 5010 | 配置与管理服务 |
| Runtime API | 5014 | 5014 | 智能体运行时服务 |
| MCP API | 5011/5015 | 5011/5015 | MCP 管理与工具服务 |
| PostgreSQL | 5432 | 5434 | 数据库连接 |
| Elasticsearch | 9200 | 9210 | 搜索引擎 API |
| MinIO API | 9000 | 9010 | 对象存储 API |
| MinIO 控制台 | 9001 | 9011 | 存储管理 UI |
| Redis | 6379 | 6379 | 缓存服务 |
| SSH 服务器 | 22 | 2222 | 终端工具访问 |

使用开发容器时，端口转发方式见[开发容器指南](../deployment/devcontainer)。

## 🔧 高级配置

Docker 部署模板默认使用系统级沙箱，可在多次运行之间复用容器。Runtime 通过共享工作目录交换上传文件和生成文件，运行结束后将需要保留的产物同步到 MinIO。

常用配置位于 `deploy/env/.env`：

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `NEXENT_SANDBOX_DEFAULT_LEVEL` | `docker` | 隔离级别，可选 `local`、`docker`、`wasm` |
| `NEXENT_SANDBOX_DEFAULT_SCOPE` | `system` | 容器生命周期，可选 `session` 或 `system` |
| `NEXENT_SANDBOX_DOCKER_IMAGE` | `nexent/nexent-sandbox:latest` | Docker 沙箱镜像 |
| `NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE` | `${ROOT_DIR}/agent-workspace` | Compose 自动传入的宿主机路径 |
| `NEXENT_SANDBOX_MEMORY_LIMIT_MB` | `2048` | 沙箱内存上限，单位为 MiB |
| `NEXENT_SANDBOX_CPU_QUOTA` | `1.0` | 沙箱 CPU 配额 |
| `NEXENT_SANDBOX_TIMEOUT_S` | `30` | 单步执行超时，单位为秒 |
| `NEXENT_SANDBOX_NETWORK` | `disabled` | 是否允许沙箱访问网络 |
| `NEXENT_SANDBOX_SHELL_POLICY` | `disabled` | Shell 调用策略，可选 `disabled`、`restricted`、`boxed` |
| `NEXENT_SANDBOX_AUTO_SYNC_OUTPUTS` | `true` | 是否自动将输出文件同步到 MinIO |
| `AGENT_WORKSPACE_ROOT` | `/mnt/nexent/workdir` | 每次运行的临时文件工作区 |

#### 可选的工作区命令

为专用已发布智能体授权，关闭委派并移除无关工具。默认授权列表为空。轻量版和完整版镜像均须包含配套的启动器与任务隔离程序。启用前先验证离线网络和任务工作区。Docker SYSTEM 和 SESSION 均需设置 `NEXENT_SANDBOX_WORKSPACE_MODE=bind`、`NEXENT_SANDBOX_CONTAINER_WORKSPACE_ROOT=/mnt/nexent/workdir`、`NEXENT_SANDBOX_FAILURE_POLICY=error`、`NEXENT_SANDBOX_NETWORK=disabled`。将 `NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE` 指向 Runtime 工作目录在 Docker 宿主机上的实际路径，控制记录保留在该路径外。须实测宿主机的出站限制，尤其是使用桥接网络连接 Jupyter 的 SESSION 模式。

```dotenv
NEXENT_SANDBOX_SHELL_POLICY=restricted
NEXENT_SANDBOX_SHELL_GRANTS=[{"tenant_id":"team","agent_id":7,"version_no":2,"access":"read"}]
```

按实际租户、智能体及已发布版本替换示例。`read` 仅允许有限查询，`write` 允许在 `outputs` 和 `tmp` 中受控修改，`python` 另允许使用已有沙箱内核。智能体如有显式策略，须允许受限命令，写入还需显式开启 `shell_write_enabled`。输入文件使用授权范围内的只读副本，仅在任务成功完成后发布输出。回滚时先排空运行中的任务，清空授权列表并关闭策略，再重启 Runtime。保留结果未确认的任务供恢复。

生产环境不建议将隔离级别改为 `local`。调整资源、网络或 Shell 策略后，需要重新部署 Runtime。

### 监控配置

运维看板按 `OPS_MONITORING_TIMEZONE` 划分统计日期。新安装使用的 `deploy/env/.env.example` 默认配置为 `Asia/Shanghai`。已有部署沿用 `deploy/env/.env` 中保存的时区。

#### 在可观测中心查看本地轨迹

按默认选项部署 `application` 后，Runtime 会采集智能体会话的执行轨迹，Ops 提供历史查询。只使用 Nexent 自带的可观测中心时，保留默认组件选择即可。

1. 在 `deploy/env/.env` 中确认 `LOCAL_FILE_MONITORING_ENABLED=true`（默认值）。部署脚本会在 `deploy/env/monitoring.env` 中同步采集开关，并写入 `TRAJECTORY_READ_ENABLED=true` 以启用历史查询。
2. 部署完成后，运行以下命令检查 Ops 容器，正常时输出 `healthy`。默认配置将宿主机的 `${ROOT_DIR}/trajectory` 挂载到 Management、Runtime 和 Ops 容器内的 `/mnt/nexent-data/trajectory`，三个服务需要访问同一份文件。

   ```bash
   docker inspect --format '{{.State.Health.Status}}' nexent-ops
   ```

3. 在智能体对话中完成一轮问答，复制顶部的会话 ID。使用有页面权限的运维管理员或超级管理员账号，在 **可观测中心** 搜索该 ID 并打开会话详情。操作示例见[可观测中心](../user-guide/observability)。

如需停止采集新对话并继续查看保留期内的历史轨迹，在 `deploy/env/.env` 中设置 `LOCAL_FILE_MONITORING_ENABLED=false`，在 `deploy/env/monitoring.env` 中保留 `TRAJECTORY_READ_ENABLED=true`，然后执行 `bash deploy.sh docker --defaults` 使配置生效。

#### 向第三方平台导出轨迹

需要同时向其他平台上报时，在部署菜单中额外勾选 `monitoring` 并选择目标。本地采集开关独立生效。例如，以下命令在默认应用组件的基础上部署 Phoenix。

```bash
bash deploy.sh docker --components infrastructure,application,monitoring --monitoring-provider phoenix
```

| 目标 | 部署后的访问方式 |
| --- | --- |
| `otlp` | 启动 OpenTelemetry Collector，默认通过调试导出器输出到 Collector 日志。 |
| `phoenix` | 启动本地 Phoenix，在部署主机访问 `http://localhost:6006`。 |
| `langfuse` | 启动本地 Langfuse，在部署主机访问 `http://localhost:3001`。 |
| `langsmith` | 将轨迹发送到托管的 LangSmith，部署前在 `deploy/env/monitoring.env` 中填写 `LANGSMITH_API_KEY`，并按需设置 `LANGSMITH_PROJECT`。 |

第三方面板的地址和可见角色分别由 `MONITORING_DASHBOARD_URL` 和 `MONITORING_DASHBOARD_ALLOWED_ROLES` 控制。远程用户需要能从浏览器访问该地址。若需调整 Phoenix 或 Langfuse 的端口，编辑 `deploy/env/monitoring.env` 中的 `PHOENIX_PORT` 或 `LANGFUSE_PORT`，同步修改面板地址并重新部署。

### OAuth 登录配置

OAuth 登录使用 application 中的本地账号。启用第三方登录时，请将 `OAUTH_CALLBACK_BASE_URL` 设置为浏览器可访问的 Nexent Web 地址。

```bash
bash deploy.sh docker --components infrastructure,application
```

Docker 部署在 `deploy/env/.env` 中配置 OAuth：

```bash
# Web 入口地址。回调完整路径会自动拼接为：
# {OAUTH_CALLBACK_BASE_URL}/api/user/oauth/callback?provider=<provider>
OAUTH_CALLBACK_BASE_URL=http://localhost:3000

# GitHub OAuth
GITHUB_OAUTH_CLIENT_ID=
GITHUB_OAUTH_CLIENT_SECRET=

# GDE OAuth
GDE_URL=
GDE_OAUTH_CLIENT_ID=
GDE_OAUTH_CLIENT_SECRET=

# Link App OAuth
LINK_APP_URL=
LINK_APP_OAUTH_CLIENT_ID=
LINK_APP_OAUTH_CLIENT_SECRET=

# WeChat OAuth
ENABLE_WECHAT_OAUTH=false
WECHAT_OAUTH_APP_ID=
WECHAT_OAUTH_APP_SECRET=

# 访问 OAuth provider 时的 TLS 校验
OAUTH_SSL_VERIFY=true
OAUTH_CA_BUNDLE=

# disabled: 隐藏 OAuth 登录入口并禁用自动跳转
# button: 显示已配置的 OAuth 登录按钮
# force: 恰好配置一个 Provider 时，未登录用户自动跳转
OAUTH_LOGIN_MODE=button
```

Provider 启用规则：

| Provider | 必填变量 | 回调地址 |
|----------|----------|----------|
| GitHub | `GITHUB_OAUTH_CLIENT_ID`、`GITHUB_OAUTH_CLIENT_SECRET` | `{OAUTH_CALLBACK_BASE_URL}/api/user/oauth/callback?provider=github` |
| GDE | `GDE_URL`、`GDE_OAUTH_CLIENT_ID`、`GDE_OAUTH_CLIENT_SECRET` | `{OAUTH_CALLBACK_BASE_URL}/api/user/oauth/callback?provider=gde` |
| Link App | `LINK_APP_URL`、`LINK_APP_OAUTH_CLIENT_ID`、`LINK_APP_OAUTH_CLIENT_SECRET` | `{OAUTH_CALLBACK_BASE_URL}/api/user/oauth/callback?provider=link_app` |
| WeChat | `ENABLE_WECHAT_OAUTH=true`、`WECHAT_OAUTH_APP_ID`、`WECHAT_OAUTH_APP_SECRET` | `{OAUTH_CALLBACK_BASE_URL}/api/user/oauth/callback?provider=wechat` |

本地默认回调示例为 `http://localhost:3000/api/user/oauth/callback?provider=github`。生产环境应改为公网 HTTPS 域名，例如 `https://nexent.example.com:3000/api/user/oauth/callback?provider=github`，并在 OAuth provider 控制台中登记相同地址。

`OAUTH_LOGIN_MODE` 支持 `disabled`、`button`、`force`，默认为 `button`。`force` 模式下，恰好有一个 Provider 满足启用条件时，未登录访问 Nexent 会直接跳转到该 Provider；没有可用 Provider 时禁用 OAuth，多个 Provider 时回退到登录按钮。若同时配置了 CAS `force` 模式，CAS 优先。

### CAS 登录配置

CAS SSO 使用本地账号。启用 CAS 时，请将 `CAS_CALLBACK_BASE_URL` 设置为浏览器可访问的 Nexent Web 地址，且不要带结尾 `/`。`CAS_SERVER_URL` 是 CAS Server 根地址，也不要带结尾 `/`。

Docker 部署在 `deploy/env/.env` 中配置 CAS：

```bash
CAS_ENABLED=true
CAS_SERVER_URL=http://localhost:8080/cas
# 可选：后端容器访问 CAS 的内部地址；为空时复用 CAS_SERVER_URL。
CAS_INTERNAL_SERVER_URL=
CAS_VALIDATE_PATH=/p3/serviceValidate
CAS_CALLBACK_BASE_URL=http://localhost:3000

# disabled: 禁用 CAS 登录入口和自动跳转
# button: 在登录页显示 CAS 登录按钮
# force: 未登录访问 Nexent 时自动跳转到 CAS
CAS_LOGIN_MODE=force

# 为空时使用 <cas:user>；填写 userName 时从 <cas:attributes><cas:userName> 取用户标识
CAS_USER_ATTRIBUTE=
CAS_EMAIL_ATTRIBUTE=email
CAS_ROLE_ATTRIBUTE=role
CAS_DEFAULT_ROLE=USER
CAS_TENANT_ATTRIBUTE=tenant_id
CAS_DEFAULT_TENANT_ID=tenant_id
CAS_ROLE_MAP_JSON='{"cas-admin":"ADMIN","cas-user":"USER"}'
CAS_SESSION_MAX_AGE_SECONDS=3600
LOCAL_SESSION_MAX_AGE_SECONDS=3600
CAS_HEARTBEAT_URL=
CAS_HEARTBEAT_INTERVAL_SECONDS=300
CAS_HEARTBEAT_COOKIE_NAME=
CAS_RENEW_BEFORE_SECONDS=300
CAS_RENEW_TIMEOUT_SECONDS=10
CAS_SYNTHETIC_EMAIL_DOMAIN=cas.local

# 为空时 Nexent 主动退出不会调用 CAS Server 登出接口。
# 可配置为 /logout，系统会基于 CAS_SERVER_URL 拼接。
CAS_LOGOUT_URL=/logout
CAS_SSL_VERIFY=true
CAS_CA_BUNDLE=
```

CAS 未返回 `CAS_ROLE_ATTRIBUTE` 指定的角色属性、属性为空或映射后的角色不受支持时，使用 `CAS_DEFAULT_ROLE`。支持的默认角色为 `SU`、`ADMIN`、`DEV` 和 `USER`；配置无效时回退到 `USER`。

CAS 未返回 `CAS_TENANT_ATTRIBUTE` 指定的租户属性或属性为空时，使用 `CAS_DEFAULT_TENANT_ID`。

`CAS_HEARTBEAT_URL` 用于启用独立的 CAS 用户活动心跳。页面可见时，首次用户活动立即发送 GET；之后点击、键盘、鼠标、触摸、窗口聚焦或页面可见性变化在所有浏览器标签页中每 `CAS_HEARTBEAT_INTERVAL_SECONDS` 最多发送一次。若配置的 Cookie 可被前端读取，请求会携带 `X-Auth-Token: <cookie-name>=<cookie-value>`；读取不到时仍发送心跳，但不带该 Header。由于浏览器直接访问心跳地址，认证源必须通过 CORS 允许 Nexent Origin、GET、OPTIONS 和 `X-Auth-Token`。心跳只保活认证源会话，现有无感续期仍负责刷新 Nexent 本地会话。

常用 CAS 地址：

| 用途 | 地址 |
|------|------|
| Nexent 登录入口 | `{CAS_CALLBACK_BASE_URL}/api/user/cas/login?redirect=/` |
| CAS service 回调 | `{CAS_CALLBACK_BASE_URL}/api/user/cas/callback` |
| CAS 无感续期回调 | `{CAS_CALLBACK_BASE_URL}/api/user/cas/renew_callback` |
| CAS 单点登出回调 | `POST {CAS_CALLBACK_BASE_URL}/api/user/cas/logout_callback` |

Apereo CAS 使用 JSON Service Registry 时，可以新增一个服务注册文件，例如 `Nexent-10001.json`。文件需要放到 CAS 部署配置的 service registry 目录中，`id` 必须全局唯一。下面是本地 Docker 示例：

```json
{
  "@class": "org.apereo.cas.services.RegexRegisteredService",
  "serviceId": "http://localhost:3000(/.*)?",
  "name": "Nexent CAS Client",
  "id": 10001,
  "description": "Nexent CAS SSO client",
  "evaluationOrder": 1,
  "logoutType": "BACK_CHANNEL",
  "logoutUrl": "http://localhost:3000/api/user/cas/logout_callback"
}
```

生产环境建议保持 `CAS_SSL_VERIFY=true`；自签名证书优先配置 `CAS_CA_BUNDLE`，仅本地验证时再临时设置 `CAS_SSL_VERIFY=false`。

#### CAS 对接 ModelEngine

在 `deploy/env/.env` 中填写以下配置，将尖括号及其中的文字替换为实际值。

```bash
CAS_ENABLED=true
CAS_SERVER_URL='https://<ModelEngine IP>:5443/SSOSvr'
CAS_VALIDATE_PATH=/p3/serviceValidate
CAS_CALLBACK_BASE_URL='http://<Nexent IP>:3000'
CAS_LOGIN_MODE=force
CAS_USER_ATTRIBUTE=userName
CAS_EMAIL_ATTRIBUTE=email
CAS_ROLE_ATTRIBUTE=userType
CAS_DEFAULT_ROLE=USER
CAS_TENANT_ATTRIBUTE=tenant_id
CAS_DEFAULT_TENANT_ID=tenant_id
CAS_ROLE_MAP_JSON='{"1":"ADMIN","3":"DEV"}'
CAS_SESSION_MAX_AGE_SECONDS=3600
LOCAL_SESSION_MAX_AGE_SECONDS=3600
CAS_HEARTBEAT_URL='https://<ModelEngine IP>:5443/<heartbeat-path>'
CAS_HEARTBEAT_INTERVAL_SECONDS=300
CAS_HEARTBEAT_COOKIE_NAME='<cookie-name>'
CAS_RENEW_BEFORE_SECONDS=300
CAS_RENEW_TIMEOUT_SECONDS=10
CAS_SYNTHETIC_EMAIL_DOMAIN=cas.local
CAS_LOGOUT_URL='/logout?service=http://<Nexent IP>:3000'
CAS_SSL_VERIFY=false
CAS_CA_BUNDLE=
```

将以下 JSON 保存为 `Nexent-10000001.json`，并把其中的 `<Nexent IP>` 替换为实际地址。

```json
{
  "@class": "org.apereo.cas.services.CasRegisteredService",
  "serviceId": "http://<Nexent IP>:3000(/.*)?",
  "name": "Nexent CAS Client",
  "id": 1000001,
  "description": "Nexent CAS SSO client",
  "evaluationOrder": 1,
  "logoutType": "BACK_CHANNEL",
  "logoutUrl": "http://<Nexent IP>:3000/api/user/cas/logout_callback"
}
```

然后在管理 ModelEngine 集群的终端，将注册文件复制到 OMS 容器并设置属主。

```bash
kubectl cp Nexent-10000001.json model-engine/$(kubectl get pods -n model-engine -l app=oms --no-headers | awk '{print $1}'):/opt/huawei/fce/apps/platform/webapps/SSOSvr/WEB-INF/classes/services/Nexent-10000001.json
kubectl exec -i -n model-engine $(kubectl get pods -n model-engine -l app=oms --no-headers | awk '{print $1}') -- chown tomcat:fusioncube /opt/huawei/fce/apps/platform/webapps/SSOSvr/WEB-INF/classes/services/Nexent-10000001.json
```

### 北向接口配置 (NORTHBOUND_EXTERNAL_URL)

Web 界面中的北向 API 和 A2A 示例沿用浏览器当前的协议、主机、端口和部署前缀。例如，从 `https://example.com/team/web/zh/` 进入时，北向 API 示例使用 `https://example.com/team/web/nb/v1/chat/run`。

当 `NORTHBOUND_EXTERNAL_URL` 未设置或为空时，已发布的 Agent Card 会根据获取卡片的地址生成协议地址。通过 Web 获取时保留 Web 的协议、主机、端口和部署前缀，直连 Gateway 时使用 Gateway 地址。例如，从 `https://example.com/team/web/` 获取卡片，协议地址就位于 `https://example.com/team/web/nb/a2a/` 下。

如需公布固定地址，在 `deploy/env/.env` 中设置 `NORTHBOUND_EXTERNAL_URL`，填写带路径前缀的公开地址。外层反向代理终止 HTTPS 或改写公开路径时，也使用此设置。后端会在该地址后拼接 `/nb/...`。已发现的智能体可通过刷新记录获取新地址。对外文件链接也使用此设置，未设置时仍使用 `http://localhost:5013/api`。

```dotenv
NORTHBOUND_EXTERNAL_URL=https://example.com/team/web
```

直接使用 Helm 安装时，将 `nexent-common.config.services.northboundExternalUrl` 设为相同的地址。

## 🤖 官方智能体部署

Nexent 主平台安装完成后，可以从部署包中的官方智能体资源目录安装指定行业的官方智能体。官方智能体部署与 Nexent 主平台部署解耦，不会在平台启动时自动安装。

### 部署前提

执行前请确认：

1. Nexent 已完成 Docker 或 Kubernetes 部署；
2. `nexent-management` 服务已启动并完成数据库初始化；
3. 部署包中存在 `deploy/official-agents` 目录；
4. Docker 环境使用 Git Bash 或 WSL 执行脚本；Kubernetes 环境使用能够访问目标集群的终端执行脚本。

官方智能体资源不需要额外配置环境变量，也不需要用户手工执行 Git、`docker cp` 或同步接口。

### 交互式部署

在 Nexent 仓库根目录执行：

```bash
bash deploy/deploy-official-agents.sh
```

脚本会扫描 `deploy/official-agents` 下实际存在的一级目录，并将这些目录作为可选 Profile 显示。可以输入单个 Profile、多个 Profile（例如 `2,3`），或输入 `all` 安装全部 Profile。脚本会校验目录和 `agent.json`，选择无效时不会执行复制或同步。

Docker 部署时，脚本会将选中的 Profile 复制到 `nexent-management` 容器的 `/mnt/nexent/official-agents/`，然后同步到官方智能体仓库。

Kubernetes 部署使用本机和 Config Pod 中的 `tar`，通过 `kubectl exec` 将所选 Profile 直接写入工作区 PVC。

```bash
bash deploy/deploy-official-agents.sh --kubernetes
```

如需指定命名空间：

```bash
bash deploy/deploy-official-agents.sh \
  --kubernetes \
  --namespace custom-namespace
```

### 部署后的使用方式

部署完成后，用户可以在 **智能体仓库** 的官方列表中复制智能体。复制时可以根据页面提示选择模型，并选择复用或创建知识库、Skill 和 MCP 配置。

官方智能体部署阶段只发布模板，不会为所有租户自动创建知识库。包含知识库的官方智能体在首次复制时，要求目标租户配置可用的向量模型。

### 部署验证

Docker 环境可以查看已复制的资源：

```bash
docker exec nexent-management find /mnt/nexent/official-agents -name agent.json -print
```

登录 Nexent 后，打开 **智能体仓库**，切换到官方智能体列表，确认所选 Profile 中的模板已经出现。

### 删除官方智能体

删除官方模板需要超级管理员权限：

1. 进入 **资源管理**；
2. 打开 **智能体** 页面；
3. 点击 **管理官方智能体**；
4. 选择需要删除的官方模板并确认。

删除操作会删除官方智能体仓库条目、system 租户中的官方源 Agent 和服务器上的对应 Bundle 文件；已经复制到普通租户中的 Agent 副本不会被删除。

## 💡 需要帮助

- 浏览 [常见问题](./faq) 了解常见安装问题
- 在我们的 [Discord 社区](https://discord.gg/tb5H3S3wyv) 提问
- 在 [GitHub Issues](https://github.com/ModelEngine-Group/nexent/issues) 中提交错误报告或功能建议

## 🔧 从源码构建

想要从源码构建或添加新功能？查看 [Docker 构建指南](../deployment/docker-build) 获取详细说明。

有关详细的安装说明和自定义选项，请查看我们的 [开发者指南](../developer-guide/overview)。
