# Docker 构建指南

这个文档介绍如何构建和推送 Nexent 的 Docker 镜像。

## 🏗️ 构建和推送镜像

推荐使用统一构建入口：

```bash
# 类似部署脚本，进入交互式选择
bash build.sh

# 按镜像构建指定版本
bash build.sh \
  --images management,runtime,ops,gateway,web,mcp,data-process,terminal \
  --version v2.5.0 \
  --registry general \
  --platform linux/amd64,linux/arm64 \
  --push

# 按同一镜像集合构建 latest 镜像
bash build.sh \
  --images management,runtime,ops,gateway,web,mcp,data-process \
  --version latest \
  --registry general \
  --platform linux/amd64 \
  --load

# 需要时也可以只构建一个或多个指定镜像
bash build.sh --web --docs --version v2.5.0 --dry-run

# 重新构建 Web 镜像的所有层
bash build.sh --web --version v2.5.0 --no-cache
```

根目录 `build.sh` 会把镜像构建转发到 `deploy/images/build.sh`。使用 `bash build.sh --package ...` 可以转发到离线包构建脚本。在终端无参数运行 `build.sh` 时，会依次选择镜像、镜像版本（`latest` 或根 `VERSION`）和镜像源。交互式默认选择 `management,runtime,ops,gateway,web` 和 `latest`。也可以用 `--interactive` 强制进入同样的选择流程。

`--platform` 和 `--no-cache` 通过命令行传入，默认按本机架构构建。使用 `general` 或 `mainland` 构建 Web 镜像时，Docker 默认复用镜像层。只修改前端源码时，Docker 会复用依赖安装层，再重新编译前端。传入 `--no-cache` 可以重新构建所有层。

使用同一个 BuildKit 构建器时，npm 和 Alpine 仍可复用已下载的软件包。Web PR 检查还会按架构分别保存中间构建层，供后续工作流运行复用。

变体选项：
- `--dependency-variant cpu|gpu` 控制数据处理依赖，默认 `cpu`。`gpu` 会构建带 GPU/CUDA 依赖的镜像，并使用 `-gpu` 镜像名后缀。
- `--terminal-variant slim|conda` 控制终端镜像，默认 `slim`。`conda` 会保留 Miniconda、`vim` 和编译工具链，并使用 `-conda` 镜像名后缀。

沙箱提供两个独立镜像：

- `nexent/nexent-sandbox` 是标准默认的轻量镜像，Dockerfile 位于 `deploy/images/dockerfiles/sandbox/`。它保留 Python、Jupyter Kernel Gateway、Nexent SDK、非 root 用户和工作区协议。
- `nexent/nexent-sandbox-full` 是按需提供的技能镜像，Dockerfile 位于 `deploy/images/dockerfiles/sandbox-full/`。它只面向 `docx`、`pdf`、`pptx`、`xlsx`、`canvas-design`、`frontend-design`、`slack-gif-creator`、`mcp-builder`、`web-artifacts-builder` 和 `skill-creator`，包含 Node.js 20、pnpm 离线缓存、LibreOffice、Pandoc、Poppler、Tesseract 以及这些技能的 Python/Node 依赖。未包含 Playwright/Chromium。

`--all` 只包含默认轻量沙箱，完整镜像必须显式构建：

```bash
bash build.sh --sandbox --version latest --load
bash build.sh --sandbox-full --version latest --load
```

手动触发 `docker-deploy.yml` 时，默认同样只构建轻量沙箱；勾选 `build_full_sandbox` 才会同时构建完整镜像。

部署机制不区分镜像变体。标准配置保持 `NEXENT_SANDBOX_DOCKER_IMAGE=nexent/nexent-sandbox:latest`；需要完整能力时，将它改为 `nexent/nexent-sandbox-full:latest` 后滚动重启运行服务。轻量镜像支持普通 Python 代码以及在启用沙箱网络时通过 pip 安装纯 Python/有可用 wheel 的依赖，但不能在运行期以非 root 用户补装系统程序，也不能执行需要 Node.js 的 workspace 脚本。

构建 `data-process` 时，`deploy/images/build.sh` 会自动准备 `model-assets`：优先使用仓库根目录已有的 `model-assets`，其次复用 `~/model-assets`，否则从 Hugging Face 仓库拉取并执行 `git lfs pull`。如果直接执行 `docker build`，需要先在仓库根目录准备好 `model-assets`。

镜像选项：
- `--web` 构建 `nexent-web`
- `--data-process` 构建 `nexent-data-process`
- `--mcp` 同时构建共享的 `nexent-management` 后端镜像和 `nexent-mcp` 代理镜像。用 `--images mcp` 可以单独构建代理。MCP 后端使用 Management 镜像启动独立容器。
- `--ops` 构建运维后端镜像 `nexent-ops`
- `--terminal` 构建 `nexent-ubuntu-terminal`
- `--docs` 构建 `nexent-docs`
- `--sandbox` 构建默认轻量 `nexent-sandbox`
- `--sandbox-full` 构建可选完整 `nexent-sandbox-full`

```bash
# 🛠️ 创建并使用支持多架构构建的新构建器实例
docker buildx create --name nexent_builder --use

# 🚀 为多个架构构建应用程序
bash build.sh --images management,runtime,ops --platform linux/amd64,linux/arm64 --registry general --push
bash build.sh --images management,runtime,ops --platform linux/amd64,linux/arm64 --registry mainland --push

# 📊 为多个架构构建数据处理服务
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t nexent/nexent-data-process -f deploy/images/dockerfiles/data-process/Dockerfile . --push
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t ccr.ccs.tencentyun.com/nexent-hub/nexent-data-process -f deploy/images/dockerfiles/data-process/Dockerfile . --push

# 🌐 为多个架构构建前端
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t nexent/nexent-web -f deploy/images/dockerfiles/web/Dockerfile . --push
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t ccr.ccs.tencentyun.com/nexent-hub/nexent-web -f deploy/images/dockerfiles/web/Dockerfile . --push

# 📚 为多个架构构建文档
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t nexent/nexent-docs -f deploy/images/dockerfiles/docs/Dockerfile . --push
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t ccr.ccs.tencentyun.com/nexent-hub/nexent-docs -f deploy/images/dockerfiles/docs/Dockerfile . --push

# 🔗 为多个架构构建 MCP Server
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t nexent/nexent-mcp -f deploy/images/dockerfiles/mcp/Dockerfile . --push
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t ccr.ccs.tencentyun.com/nexent-hub/nexent-mcp -f deploy/images/dockerfiles/mcp/Dockerfile . --push

# 💻 为多个架构构建 Ubuntu Terminal
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t nexent/nexent-ubuntu-terminal -f deploy/images/dockerfiles/terminal/Dockerfile . --push
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t ccr.ccs.tencentyun.com/nexent-hub/nexent-ubuntu-terminal -f deploy/images/dockerfiles/terminal/Dockerfile . --push
```

## 💻 本地开发构建

```bash
# 🚀 构建应用程序镜像（仅当前架构）
bash build.sh --images management,runtime,ops --load

# 📊 构建数据处理镜像（仅当前架构）
docker build --progress=plain -t nexent/nexent-data-process -f deploy/images/dockerfiles/data-process/Dockerfile .

# 📊 构建 GPU 数据处理镜像（仅当前架构）
docker build --progress=plain -t nexent/nexent-data-process-gpu -f deploy/images/dockerfiles/data-process/Dockerfile --build-arg DATA_PROCESS_DEPENDENCY_VARIANT=gpu .

# 🌐 构建前端镜像（仅当前架构）
docker build --progress=plain -t nexent/nexent-web -f deploy/images/dockerfiles/web/Dockerfile .

# 📚 构建文档镜像（仅当前架构）
docker build --progress=plain -t nexent/nexent-docs -f deploy/images/dockerfiles/docs/Dockerfile .

# 🔗 构建 MCP Server 镜像（仅当前架构）
docker build --progress=plain -t nexent/nexent-mcp -f deploy/images/dockerfiles/mcp/Dockerfile .

# 💻 构建 OpenSSH Server 镜像（默认 slim 变体，仅当前架构）
docker build --progress=plain -t nexent/nexent-ubuntu-terminal -f deploy/images/dockerfiles/terminal/Dockerfile .

# 💻 构建带 Conda 的 OpenSSH Server 镜像（conda 变体，仅当前架构）
docker build --progress=plain -t nexent/nexent-ubuntu-terminal-conda -f deploy/images/dockerfiles/terminal/Dockerfile --build-arg TERMINAL_VARIANT=conda .
```

根路径和子路径使用同一个 Web 镜像。在部署配置 `deploy/env/.env` 中设置 `NEXT_PUBLIC_BASE_PATH`。留空或填 `/` 表示根路径。子路径以 `/` 开头，末尾不加斜杠，例如 `/team_1/web-v2~x`。每段只允许英文字母、数字、下划线、连字符和波浪号。

Nginx 在匹配站点路由前统一移除部署前缀。子路径部署时，浏览器使用带前缀的页面、资源和 API 地址，健康检查使用根路径 `/healthz`。

## 🔧 镜像说明

### 后端镜像
- `nexent/nexent-management` 提供 Management API，并运行 MCP 后端。
- `nexent/nexent-runtime` 运行 AgentOS。
- `nexent/nexent-ops` 提供运维和监控 API。

### 数据处理镜像 (nexent/nexent-data-process)
- 包含数据处理服务
- 基于 `deploy/images/dockerfiles/data-process/Dockerfile` 构建
- 处理文档解析和向量化

### 前端镜像 (nexent/nexent-web)

- `deploy/images/dockerfiles/web/Dockerfile` 的构建阶段使用 Node.js 和 Vite 将 React 应用编译为静态文件。
- 运行时由 Nginx 提供页面和静态资源，并将浏览器 API 请求转发给 Gateway。Web 容器固定监听 3000 端口，HTTP 和内置 HTTPS 二选一。
- 站点配置集中在 `deploy/images/dockerfiles/web/site.conf.template`，页面路径清单随前端构建生成。部署后可运行 `docker exec nexent-web nginx -T` 查看容器生效的完整配置。
- 浏览器的普通 API、SSE 和语音 WebSocket 共用 `/api/` 和 `PROXY_TIMEOUT_MS`。公开配置 `/api/frontend-config` 由 Nginx 直接返回，北向接口 `/nb/` 与 `/api/nb/` 共用 `SSE_PROXY_TIMEOUT_MS` 作为读取超时。两个超时均默认 10 分钟。
- Web 在 3000 端口提供选定的 HTTP 或 HTTPS。浏览器 API 和北向 API 都走固定上游 `nexent-gateway:5013`。Nginx 启动时通过系统 DNS 解析 Gateway 和 `nexent-minio:9000`。单独替换上游且其 IP 改变后，重启 Web 以重新解析。Web 附件路径固定为站点前缀下的 `/nexent/attachments/`，对象存储签名 Host 为 `nexent-minio:9000`。

### 文档镜像 (nexent/nexent-docs)
- 包含 Vitepress 文档站点
- 基于 `deploy/images/dockerfiles/docs/Dockerfile` 构建
- 提供项目文档和 API 参考

### MCP Server 镜像 (nexent/nexent-mcp)
- 包含 MCP (Model Context Protocol) 代理服务
- 基于 `deploy/images/dockerfiles/mcp/Dockerfile` 构建
- 为 AI 模型集成提供 MCP 服务器功能

#### 预装工具和特性
- **Python 环境**: Python 3.11 + pip
- **MCP Proxy**: mcp-proxy 包用于协议处理
- **Node.js**: Node.js 20.17.0 包含 npm
- **架构支持**: linux/amd64, linux/arm64
- **基础镜像**: python:3.11-slim

### OpenSSH Server 镜像 (nexent/nexent-ubuntu-terminal)
- 基于 Ubuntu 24.04 的 SSH 服务器容器
- 基于 `deploy/images/dockerfiles/terminal/Dockerfile` 构建
- 默认预装 OpenSSH、Python、pip、venv、Git、Curl、Wget
- `TERMINAL_VARIANT=conda` 额外预装 Miniconda、Vim 和编译工具链
- 以 root 用户运行，支持 root 登录和密码认证

#### 预装工具和特性
- **Python 环境**: Python 3 + pip + venv
- **Conda 管理**: 仅 `conda` 变体包含 Miniconda3
- **开发工具**: Git、Curl、Wget；`conda` 变体额外包含 Vim 和 build-essential
- **SSH 服务**: 容器端口 22，允许 root 登录和密码认证

## 🏷️ 标签策略

镜像仓库由 `--registry` 和 `--push` 决定：
- `--registry general` 构建或推送 `nexent/*`。
- `--registry mainland --push` 推送到 `ccr.ccs.tencentyun.com/nexent-hub/*`，用于中国大陆加速。
- `--registry mainland` 但不带 `--push` 时，仍构建本地 `nexent/*` tag，同时使用大陆构建镜像源。

所有镜像包括：
- `nexent/nexent-management`、`nexent/nexent-runtime` 和 `nexent/nexent-ops` 提供后端服务
- `nexent/nexent-data-process` - 数据处理服务
- `nexent/nexent-web` - 使用 Nginx 提供静态 Web 应用
- `nexent/nexent-docs` - Vitepress 文档站点
- `nexent/nexent-mcp` - MCP 服务器代理服务
- `nexent/nexent-ubuntu-terminal` - OpenSSH 开发服务器容器
- `nexent/nexent-sandbox` - 智能体 Python 代码沙箱运行时

## 📚 文档镜像独立部署

文档镜像可以独立构建和运行，用于为 nexent.tech/doc 提供服务：

### 构建文档镜像

```bash
docker build -t nexent/nexent-docs -f deploy/images/dockerfiles/docs/Dockerfile .
```

### 运行文档容器

```bash
docker run -d --name nexent-docs -p 4173:4173 nexent/nexent-docs
```

### 查看容器状态

```bash
docker ps
```

### 查看容器日志

```bash
docker logs nexent-docs
```

### 停止和删除容器

```bash
docker stop nexent-docs
```

```bash
docker rm nexent-docs
```

## 🚀 部署建议

构建完成后，可以在仓库根目录使用部署脚本启动本地镜像：

```bash
bash deploy.sh docker --image-source local-latest
```

> `local-latest` 会使用本地 `latest` Nexent 应用镜像并避免重新拉取这些镜像，无需修改 `deploy/docker/deploy.sh`。

### 构建离线部署包

在联网机器上，可从仓库根目录构建包含 Docker 和 Kubernetes 资源的离线部署包：

```bash
bash build.sh --package \
  --target all \
  --version v2.5.0 \
  --platform amd64 \
  --components infrastructure,application,data-process \
  --image-source general \
  --compress true \
  --output-dir offline-package
```

常用参数：

| 参数 | 说明 |
| --- | --- |
| `--target` | 生成 `docker`、`k8s` 或 `all` 部署资源 |
| `--version` | 要拉取并打包的 Nexent 镜像版本 |
| `--platform` | 目标服务器架构：`amd64` 或 `arm64` |
| `--components` | 部署组件，同时决定需要打包的镜像 |
| `--image-source` | `general`、`mainland` 或 `local-latest` |
| `--include-source` | 是否加入项目源码，默认 `false` |
| `--compress` | 是否生成 zip 压缩包，默认 `false` |
| `--output-dir` | 未压缩离线包的输出目录 |

如需打包本地构建的 `latest` 应用镜像：

```bash
bash build.sh --package \
  --target docker \
  --version latest \
  --platform amd64 \
  --components infrastructure,application,data-process \
  --image-source local-latest \
  --compress true \
  --output-dir offline-package/docker-local
```

`local-latest` 会复用本地 Nexent 应用镜像，不会再次拉取这些 `latest` 镜像。构建脚本会生成镜像 tar、部署资源、`manifest.yaml` 和 `checksums.txt`，且不会复制本机的 `deploy/env/.env`、`deploy/env/monitoring.env` 或 `deploy.options`。

启用 `--compress true` 后，会在输出目录旁生成 `nexent-offline-<target>-<platform>-<version>.zip`。也可以手动运行 GitHub Actions 中的 [Build Offline Deployment Package](https://github.com/ModelEngine-Group/nexent/actions/workflows/build-offline-package.yml)，工作流会为 AMD64 和 ARM64 分别生成可下载的 `nexent-<version>-<platform>.zip`，默认保留 30 天。

此外，离线部署包支持压缩产物与镜像仓库前缀配置，并支持在 CI 场景下按命名上传至华为 OBS。MinIO 镜像源已切换为 Quay。

离线包的获取和安装方法参见：

- [Docker 安装部署中的离线部署](../quick-start/installation#离线部署)
- [Kubernetes 安装部署中的离线部署](../quick-start/kubernetes-installation#离线部署)
