### 🏗️ Build and Push Images

Recommended unified build entry:

```bash
# Run interactive selection, similar to the deploy scripts
bash build.sh

# Equivalent direct image builder
bash deploy/images/build.sh

# Build selected images with a fixed version tag
bash build.sh \
  --images management,runtime,ops,gateway,web,mcp,data-process,terminal \
  --version v2.5.0 \
  --registry general \
  --platform linux/amd64,linux/arm64 \
  --push

# Build the same image set as latest
bash build.sh \
  --images management,runtime,ops,gateway,web,mcp,data-process \
  --version latest \
  --registry general \
  --platform linux/amd64 \
  --load

# Build one or more explicit images when needed
bash build.sh --web --docs --version v2.5.0 --dry-run

# Rebuild all Web image layers
bash build.sh --web --version v2.5.0 --no-cache
```

The root `build.sh` forwards image builds to `deploy/images/build.sh`. Use `bash build.sh --package ...` to forward to the offline package builder. When run in a terminal without arguments, `build.sh` prompts for images, image version (`latest` or root `VERSION`), and image source. The interactive defaults are images `management,runtime,ops,gateway,web` and version `latest`. Use `--interactive` to force the same prompts.

`--platform` and `--no-cache` are command-line only. Omit `--platform` to build for the local architecture. Web builds using either `general` or `mainland` reuse Docker layers by default. When only frontend source files change, Docker reuses the dependency installation layer and recompiles the frontend. Pass `--no-cache` to rebuild every layer.

On the same BuildKit builder, npm and Alpine packages can still be installed from their download caches. The Web PR workflow also saves intermediate build layers in GitHub Actions, with a separate cache for each architecture.

Variant options:
- `--dependency-variant cpu|gpu` controls data-process dependencies and defaults to `cpu`. `gpu` builds GPU/CUDA dependencies and uses the `-gpu` image-name suffix.
- `--terminal-variant slim|conda` controls the terminal image and defaults to `slim`. `conda` keeps Miniconda, `vim`, and the compiler toolchain and uses the `-conda` image-name suffix.

Two independent sandbox images are available:

- `nexent/nexent-sandbox` is the standard lightweight default. Its Dockerfile is under `deploy/images/dockerfiles/sandbox/`. It retains Python, Jupyter Kernel Gateway, the Nexent SDK, the non-root user, and the workspace protocol.
- `nexent/nexent-sandbox-full` is the optional skills image under `deploy/images/dockerfiles/sandbox-full/`. It is scoped to `docx`, `pdf`, `pptx`, `xlsx`, `canvas-design`, `frontend-design`, `slack-gif-creator`, `mcp-builder`, `web-artifacts-builder`, and `skill-creator`. It provides Node.js 20, the pnpm offline cache, LibreOffice, Pandoc, Poppler, Tesseract, and the Python/Node dependencies for those skills. Playwright/Chromium is intentionally excluded.

`--all` includes only the default lightweight sandbox. Build the full image explicitly:

```bash
bash build.sh --sandbox --version latest --load
bash build.sh --sandbox-full --version latest --load
```

Manual runs of `docker-deploy.yml` also build only the lightweight sandbox by default. Enable `build_full_sandbox` to build the full image as well.

The runtime mechanism is image-variant agnostic. Keep `NEXENT_SANDBOX_DOCKER_IMAGE=nexent/nexent-sandbox:latest` for the standard deployment, or switch it to `nexent/nexent-sandbox-full:latest` and roll the runtime service when the extended capabilities are required. With sandbox networking enabled, the lightweight image can install pure-Python packages or dependencies with compatible wheels at runtime. It cannot install system programs as the non-root runtime user and cannot execute Node.js workspace scripts.

When building `data-process`, `deploy/images/build.sh` prepares `model-assets` automatically: it first uses an existing root `model-assets` directory, then tries `~/model-assets`, and otherwise clones the Hugging Face repository and runs `git lfs pull`. If you run `docker build` directly, prepare `model-assets` in the repository root first.

Image options:
- `--web` builds `nexent-web`
- `--data-process` builds `nexent-data-process`
- `--mcp` builds the shared `nexent-management` backend and the `nexent-mcp` proxy image. Use `--images mcp` to build just the proxy. The deployed MCP backend runs in a separate container using the Management image.
- `--ops` builds the `nexent-ops` backend image.
- `--terminal` builds `nexent-ubuntu-terminal`
- `--docs` builds `nexent-docs`
- `--sandbox` builds the default lightweight `nexent-sandbox`
- `--sandbox-full` builds the optional `nexent-sandbox-full`

```bash
# 🛠️ Create and use a new builder instance that supports multi-architecture builds
docker buildx create --name nexent_builder --use

# 🚀 build application for multiple architectures
bash build.sh --images management,runtime,ops --platform linux/amd64,linux/arm64 --registry general --push
bash build.sh --images management,runtime,ops --platform linux/amd64,linux/arm64 --registry mainland --push

# 📊 build data_process for multiple architectures
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t nexent/nexent-data-process -f deploy/images/dockerfiles/data-process/Dockerfile . --push
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t ccr.ccs.tencentyun.com/nexent-hub/nexent-data-process -f deploy/images/dockerfiles/data-process/Dockerfile . --push

# 🌐 build web frontend for multiple architectures
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t nexent/nexent-web -f deploy/images/dockerfiles/web/Dockerfile . --push
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t ccr.ccs.tencentyun.com/nexent-hub/nexent-web -f deploy/images/dockerfiles/web/Dockerfile . --push

# 📚 build documentation for multiple architectures
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t nexent/nexent-docs -f deploy/images/dockerfiles/docs/Dockerfile . --push
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t ccr.ccs.tencentyun.com/nexent-hub/nexent-docs -f deploy/images/dockerfiles/docs/Dockerfile . --push

# 🔗 build MCP Server for multiple architectures
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t nexent/nexent-mcp -f deploy/images/dockerfiles/mcp/Dockerfile . --push
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t ccr.ccs.tencentyun.com/nexent-hub/nexent-mcp -f deploy/images/dockerfiles/mcp/Dockerfile . --push

# 💻 build Ubuntu Terminal for multiple architectures
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t nexent/nexent-ubuntu-terminal -f deploy/images/dockerfiles/terminal/Dockerfile . --push
docker buildx build --progress=plain --platform linux/amd64,linux/arm64 -t ccr.ccs.tencentyun.com/nexent-hub/nexent-ubuntu-terminal -f deploy/images/dockerfiles/terminal/Dockerfile . --push
```

### 💻 Local Development Build

```bash
# 🚀 Build application image (current architecture only)
bash build.sh --images management,runtime,ops --load

# 📊 Build data process image (current architecture only)
docker build --progress=plain -t nexent/nexent-data-process -f deploy/images/dockerfiles/data-process/Dockerfile .

# 📊 Build GPU data process image (current architecture only)
docker build --progress=plain -t nexent/nexent-data-process-gpu -f deploy/images/dockerfiles/data-process/Dockerfile --build-arg DATA_PROCESS_DEPENDENCY_VARIANT=gpu .

# 🌐 Build web frontend image (current architecture only)
docker build --progress=plain -t nexent/nexent-web -f deploy/images/dockerfiles/web/Dockerfile .

# 📚 Build documentation image (current architecture only)
docker build --progress=plain -t nexent/nexent-docs -f deploy/images/dockerfiles/docs/Dockerfile .

# 🔗 Build MCP Server image (current architecture only)
docker build --progress=plain -t nexent/nexent-mcp -f deploy/images/dockerfiles/mcp/Dockerfile .

# 💻 Build OpenSSH Server image (default slim variant, current architecture only)
docker build --progress=plain -t nexent/nexent-ubuntu-terminal -f deploy/images/dockerfiles/terminal/Dockerfile .

# 💻 Build OpenSSH Server image with Conda (conda variant, current architecture only)
docker build --progress=plain -t nexent/nexent-ubuntu-terminal-conda -f deploy/images/dockerfiles/terminal/Dockerfile --build-arg TERMINAL_VARIANT=conda .
```

Root and subpath deployments use the same Web image. Set `NEXT_PUBLIC_BASE_PATH` in `deploy/env/.env` at deployment time. Leave it empty or set it to `/` for the root. A subpath starts with a slash and has no trailing slash, for example `/team_1/web-v2~x`. Each segment allows only ASCII letters, digits, underscores, hyphens, and tildes.

Nginx removes the deployment prefix before matching site routes. In a subpath deployment, browser URLs for pages, assets, and APIs use that prefix. The health check uses the root path `/healthz`.

### 🧹 Clean up Docker resources

```bash
# 🧼 Clean up Docker build cache and unused resources
docker builder prune -f && docker system prune -f
```

### 🔧 Image Descriptions

#### Backend Images
- `nexent/nexent-management` provides the Management API and hosts the MCP backend.
- `nexent/nexent-runtime` runs AgentOS.
- `nexent/nexent-ops` provides operations and monitoring APIs.

#### Data Processing Image (nexent/nexent-data-process)
- Contains data processing service
- Built from `deploy/images/dockerfiles/data-process/Dockerfile`
- Handles document parsing and vectorization

#### Web Frontend Image (nexent/nexent-web)

- The build stage in `deploy/images/dockerfiles/web/Dockerfile` uses Node.js and Vite to compile the React application into static files.
- Nginx serves those files and forwards browser API requests to Gateway. The Web container listens on port 3000 using either HTTP or built-in HTTPS.
- The site configuration lives in `deploy/images/dockerfiles/web/site.conf.template`. The frontend build generates the page routes. After deployment, run `docker exec nexent-web nginx -T` to see the full configuration in the container.
- Browser HTTP APIs, SSE, and voice WebSockets share `/api/` and use `PROXY_TIMEOUT_MS`. Nginx serves public configuration at `/api/frontend-config` directly. The northbound routes `/nb/` and `/api/nb/` use `SSE_PROXY_TIMEOUT_MS` for reads. Both timeouts default to 10 minutes.
- Web serves the selected protocol, HTTP or HTTPS, on port 3000. Browser and northbound APIs both use `nexent-gateway:5013`. At startup, Nginx resolves Gateway and `nexent-minio:9000` using the system resolver. If you replace an upstream independently and its IP changes, restart Web to resolve it again. The Web attachment path is `/nexent/attachments/` under the site prefix and uses `nexent-minio:9000` as the signing Host.

#### Documentation Image (nexent/nexent-docs)
- Contains Vitepress documentation site
- Built from `deploy/images/dockerfiles/docs/Dockerfile`
- Provides project documentation and API reference

#### MCP Server Image (nexent/nexent-mcp)
- Contains MCP (Model Context Protocol) proxy service
- Built from `deploy/images/dockerfiles/mcp/Dockerfile`
- Provides MCP server functionality for AI model integration

##### Pre-installed Tools and Features
- **Python Environment**: Python 3.11 + pip
- **MCP Proxy**: mcp-proxy package for protocol handling
- **Node.js**: Node.js 20.17.0 with npm
- **Architecture Support**: linux/amd64, linux/arm64
- **Base Image**: python:3.11-slim

#### OpenSSH Server Image (nexent/nexent-ubuntu-terminal)
- Ubuntu 24.04-based SSH server container
- Built from `deploy/images/dockerfiles/terminal/Dockerfile`
- Defaults to OpenSSH, Python, pip, venv, Git, Curl, and Wget
- `TERMINAL_VARIANT=conda` also installs Miniconda, Vim, and the compiler toolchain
- Runs as root and allows root login with password authentication

##### Pre-installed Tools and Features
- **Python Environment**: Python 3 + pip + venv
- **Conda Management**: Miniconda3 is included only in the `conda` variant
- **Development Tools**: Git, Curl, Wget; the `conda` variant also includes Vim and build-essential
- **SSH Service**: Container port 22, root login and password authentication enabled

### 🏷️ Tagging Strategy

Repository selection depends on `--registry` and `--push`:
- `--registry general` builds or pushes `nexent/*`.
- `--registry mainland --push` pushes to `ccr.ccs.tencentyun.com/nexent-hub/*` for mainland China acceleration.
- `--registry mainland` without `--push` still builds local `nexent/*` tags while using mainland build mirrors.

All images include:
- `nexent/nexent-management`, `nexent/nexent-runtime`, and `nexent/nexent-ops` - Backend services
- `nexent/nexent-data-process` - Data processing service
- `nexent/nexent-web` - Nginx serving the static Web application
- `nexent/nexent-docs` - Vitepress documentation site
- `nexent/nexent-mcp` - MCP server proxy service
- `nexent/nexent-ubuntu-terminal` - OpenSSH development server container
- `nexent/nexent-sandbox` - Agent Python code sandbox runtime

## 📚 Documentation Image Standalone Deployment

The documentation image can be built and run independently to serve nexent.tech/doc:

### Build Documentation Image

```bash
docker build -t nexent/nexent-docs -f deploy/images/dockerfiles/docs/Dockerfile .
```

### Run Documentation Container

```bash
docker run -d --name nexent-docs -p 4173:4173 nexent/nexent-docs
```

### Check Container Status

```bash
docker ps
```

### View Container Logs

```bash
docker logs nexent-docs
```

### Stop and Remove Container

```bash
docker stop nexent-docs
```

```bash
docker rm nexent-docs
```

Notes:
- 🔧 Use `--platform linux/amd64,linux/arm64` to specify target architectures
- 📤 The `--push` flag automatically pushes the built images to Docker Hub
- 🔑 Make sure you are logged in to Docker Hub (`docker login`)
- ⚠️ If you encounter build errors, ensure Docker's buildx feature is enabled
- 🧹 Cleanup commands explanation:
  - `docker builder prune -f`: Cleans build cache
  - `docker system prune -f`: Cleans unused data (including dangling images, networks, etc.)
  - The `-f` flag forces execution without confirmation
- 🔧 The `--load` flag loads the built image into the local Docker images list
- ⚠️ `--load` can only be used with single architecture builds
- 📝 Use `docker images` to verify the images are loaded locally
- 📊 Use `--progress=plain` to see detailed build and push progress
- 📈 Use `--build-arg MIRROR=...` to set up a pip mirror to accelerate your build-up progress

## 🚀 Deployment Recommendations

After building is complete, you can deploy local images from the repository root:

```bash
bash deploy.sh docker --image-source local-latest
```

> `local-latest` uses local `latest` Nexent application images and avoids pulling those images again. You do not need to modify `deploy/docker/deploy.sh`.

### Build Offline Deployment Packages

On an internet-connected machine, build an offline package containing both Docker and Kubernetes deployment resources from the repository root:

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

Common options:

| Option | Description |
| --- | --- |
| `--target` | Include `docker`, `k8s`, or `all` deployment resources |
| `--version` | Nexent image version to pull and package |
| `--platform` | Target host architecture: `amd64` or `arm64` |
| `--components` | Deployment components; also controls which images are packaged |
| `--image-source` | `general`, `mainland`, or `local-latest` |
| `--include-source` | Include project source code; defaults to `false` |
| `--compress` | Create a zip archive; defaults to `false` |
| `--output-dir` | Output directory for the unpacked package |

To package locally built `latest` application images:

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

`local-latest` reuses local Nexent application images instead of pulling those `latest` images again. The builder produces image tar files, deployment resources, `manifest.yaml`, and `checksums.txt`. It does not copy the packaging host's `deploy/env/.env`, `deploy/env/monitoring.env`, or `deploy.options`.

With `--compress true`, the builder creates `nexent-offline-<target>-<platform>-<version>.zip` next to the output directory. You can also manually run [Build Offline Deployment Package](https://github.com/ModelEngine-Group/nexent/actions/workflows/build-offline-package.yml) in GitHub Actions. The workflow publishes separate `nexent-<version>-<platform>.zip` artifacts for AMD64 and ARM64 with a default retention period of 30 days.

In addition, the offline deployment package supports configuring the compressed artifact and image registry prefix, and supports uploading to Huawei OBS by name in CI scenarios. The MinIO image source has switched to Quay.

For package download and installation instructions, see:

- [Offline Deployment in Docker Installation](../quick-start/installation#offline-deployment)
- [Offline Deployment in Kubernetes Installation](../quick-start/kubernetes-installation#offline-deployment)
