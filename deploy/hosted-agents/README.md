# 在服务器上托管镜像 Agent

租户开发者可以在 Agent 页面创建托管 Agent，上传一个 Linux 镜像归档，运行草稿测试，然后发布到主聊天。首个参考镜像使用 DeepSeek Harness。此目录也提供其他框架可以实现的服务契约。

## 启用部署

使用含托管功能和相应数据库迁移的 Nexent 版本。准备一台专用 Docker 工作节点，为获准租户建立专用网络。Runtime 需要能访问 Docker 控制接口，以及工作节点网段中容器的私有 IPv4 地址和 TCP 8080。规划独立可路由网段，允许来自 Runtime 的访问，并在工作节点出口防火墙仅放行授权的模型和业务目的地。Docker 客户端使用 Unix socket 或双向 TLS。给运行实例的卷驱动配置存储配额，保留工作区和会话卷的备份。

在专用节点创建示例网络。按环境分配实际网段。

```sh
docker network create --driver bridge --subnet 172.29.84.0/24 \
  --opt com.docker.network.bridge.enable_icc=false hosted-private
```

在现有部署的 `deploy/env/.env` 中设置以下参数。Management 和 Runtime 读取同一组功能开关及私有镜像桶配置。启动前请准备一个没有匿名访问策略的私有桶，给平台对象存储身份配置限定的读写权限。

| 配置 | 设置 |
|---|---|
| `HOSTED_AGENTS_ENABLED` | 设为 `true` 启用托管。 |
| `HOSTED_AGENT_PUBLISHER_TENANTS` | 填写获准发布的租户 ID，以逗号分隔。发布者需要 `agent:create` 权限，修改已有 Agent 还要具备其草稿编辑权限。 |
| `HOSTED_AGENT_ARCHITECTURE` | 选 `amd64` 或 `arm64`，与工作节点一致。 |
| `HOSTED_AGENT_STORAGE_BUCKET` | 私有归档桶，独立于普通文件桶。默认 `nexent-hosted-images`。 |
| `HOSTED_AGENT_UPLOAD_BYTES`、`HOSTED_AGENT_EXPANDED_BYTES`、`HOSTED_AGENT_TENANT_BYTES` | 分别控制单包传输字节、解压后的层和租户归档总量。默认分别为 1、4、8 GiB。 |
| `HOSTED_AGENT_UPLOAD_SLOTS`、`HOSTED_AGENT_RETENTION_SECONDS` | 每个租户默认最多有 32 个未结束的上传，解除引用后的制品与卷默认保留 7 天。 |
| `HOSTED_WORKERS_FILE` | Runtime 内部能读取的工作节点配置文件。 |
| `HOSTED_INSTANCE_SIGNING_KEY` | 在密钥管理系统生成至少 32 字节的随机密钥，稳定提供给 Runtime。容器只收到作用域内的实例令牌。 |

下面是 `workers.json` 示例。密钥字段是 Runtime 可读取的文件路径。每个租户分配符合其信任边界的节点。Docker Compose 可把 [托管覆盖文件](../docker/compose/docker-compose.hosted.yml) 追加在已有 Compose 文件之后，并设置 `HOSTED_WORKER_CONFIG_DIR` 为包含该文件和证书的宿主目录。部署覆盖前可运行 `docker compose ... config --quiet` 检查组合配置。

```json
{
  "replace-with-tenant-id": {
    "docker_host": "tcp://worker.internal:2376",
    "tls_ca": "/run/nexent-hosted/docker-ca.pem",
    "tls_cert": "/run/nexent-hosted/docker-client.pem",
    "tls_key": "/run/nexent-hosted/docker-client-key.pem",
    "network": "hosted-private",
    "instance_limit": 32,
    "broker_url": "https://model-access.internal/issue",
    "broker_ca": "/run/nexent-hosted/model-ca.pem",
    "broker_cert": "/run/nexent-hosted/model-client.pem",
    "broker_key": "/run/nexent-hosted/model-client-key.pem"
  }
}
```

选择 Nexent 模型绑定时，需要工作节点条目中的受限模型凭据签发服务。Runtime 以双向 TLS 提交 `tenant_id`、`user_id`、`deployment_id`、`instance_id` 和 `model_id`。签发服务核对该部署、使用者、模型权限和配额，返回 `token`、HTTPS `base_url`、`model` 和 Unix 秒 `expires_at`。签发两小时的受限令牌即可覆盖单轮运行与续期余量。代理负责校验并限制令牌的模型、用途、时效和并发。参考 DSH 使用 DeepSeek Messages 协议，向返回的根地址追加 `/v1/messages`，通过 `x-api-key` 发送受限凭据。若使用内部 CA，镜像须信任代理的证书链。能够自主完成计算的镜像可留空模型绑定。长期平台模型密钥留在凭据服务中。

## 制作并上传第一个 DSH 镜像

在源码根目录构建与服务器匹配的单架构镜像。以下命令使用现代构建机，示例目标为 Linux amd64。若已有插件或只读项目种子，可从参考镜像派生，在构建时复制到镜像并锁定插件版本。`/opt/agent/seed` 的内容会在首次创建空工作区时复制。

```sh
docker buildx build --platform linux/amd64 --provenance=false --load \
  -t nexent/hosted-dsh:1 deploy/hosted-agents/deepseek-harness
docker save -o hosted-dsh-1.tar nexent/hosted-dsh:1
```

1. 在 Agent 页创建托管镜像 Agent，上传 `hosted-dsh-1.tar`。等待归档校验成功，保存资源档位和模型绑定。
2. 在测试区输入问题，例如让助手从项目 README 查找订单多久过期。测试使用临时工作区。
3. 发布版本。就绪后从主聊天打开 Agent，发送问题并继续追问。浏览器关闭和网络断开后可回到原会话。
4. 发布新版后，新聊天选择新版，旧聊天保留原版本。停止当前对话中的任务仅影响本次运行。在版本面板中操作停止、启动与回滚时，先核对版本和受影响的会话。

## 容器服务契约 v1

镜像应声明 `io.nexent.hosted.contract=v1`，默认启动命令以 UID/GID 65532 运行，内部 HTTP 端口 8080。工作区和会话数据分别存放在 `/workspace` 和 `/dsh-home` 两个可写卷中。根文件系统只读。发布、草稿测试和每个使用者的发布版实例具有独立身份。

| 请求 | 回应 |
|---|---|
| `GET /health/ready` | 能受理请求时返回 200。启动中返回 503。 |
| `GET /.well-known/agent-card.json` | A2A 1.0 JSON-RPC，声明 streaming 和扩展 URI `urn:nexent:hosted:v1`。 |
| `POST /a2a` | 全部业务调用校验 `Authorization: Bearer <NEXENT_HOSTED_INSTANCE_TOKEN>`。使用 JSON-RPC 2.0 请求 ID。 |
| `SendStreamingMessage` | 接收 `message.contextId`、`message.messageId` 及文本 parts，SSE 首帧返回 `result.task.id` 和 `contextId`。连接关闭不取消任务。 |
| `GetTask` / `CancelTask` | 传 `{id}`，返回对应 Task 的已观测状态。取消终态在执行端结束后确认。 |
| `nexent.hosted.resolveSubmission` | 传 `{contextId,messageId}`，返回 `{state:'missing'}`、`{state:'accepted',taskId}` 或 `{state:'unknown'}`。重复提交不能再次执行提示词。 |
| `nexent.hosted.readEvents` | 传 `{taskId,afterSeq,limit}`。返回 `{events,nextSeq,terminal}`，从游标后一条起连续排列。每条包含 `seq` 与 `kind`，回答用 `answer/text`，工具用 `tool/name/status`，最后一条用 `terminal/status`。终态取 `completed`、`stopped` 或 `failed`。 |

参考镜像将 ACP sessionId 和 A2A 受理收据持久化到会话卷。进程重启时，无法确认的在途任务结束为中断，已保存会话可以继续。用户重新执行有副作用的任务前，应先检查工作区。参考实现支持平台侧的停止控制，遇到要求扩大工具权限的 ACP 确认请求将拒绝该请求。

[参考镜像源码](deepseek-harness/) · [DeepSeek Harness ACP 契约](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.3-alpha.4/packages/acp/acp/README.zh.md)
