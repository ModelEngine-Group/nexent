# MCP 服务接入

MCP（Model Context Protocol，模型上下文协议）是 AI 工具的标准通信协议。Nexent 平台支持接入符合 MCP 规范的工具服务，极大地扩展智能体的能力范围。

## 📋 接入方式概览

Nexent 支持多种 MCP 服务接入方式：

| 接入方式 | 适用场景 | 前置条件 |
|----------|----------|----------|
| **远程链接** | 已独立部署的 MCP 服务（SSE / Streamable HTTP） | 服务 URL 可访问 |
| **容器化部署** | 以容器方式运行的 MCP 服务 | Docker 环境或镜像 |
| **API 转 MCP** | 将 REST API 转换为 MCP 工具 | OpenAPI 规范文档 |
| **上传 MCP 镜像** | 已有 Docker 镜像（.tar 文件）的 MCP 服务 | 管理员开启「上传镜像」功能 |

## 🌐 方式一：远程链接接入

适用于已有独立部署的 MCP 服务，如 ModelScope 提供的 MCP 服务。

### 操作步骤

1. 进入 **MCP 仓库** → **我的 MCP** 页面
2. 点击「添加 MCP 服务」
3. 在弹出的添加窗口中切换到「添加MCP服务器」页签
4. 填写服务配置：

| 配置项 | 说明 | 示例 |
|--------|------|------|
| **服务名称** | MCP 服务的显示名称 | `modelscope-github` |
| **服务 URL** | MCP 服务端点地址（SSE 或 Streamable HTTP） | `https://api.modelscope.cn/mcp/sse` |
| **Authorization Token** | 认证令牌（如需要） | `Bearer xxx` |
| **自定义 Headers** | 额外的 HTTP 请求头（JSON 格式） | `{"X-API-Key": "xxx"}` |
| **校验 SSL 证书** | 远程服务 HTTPS 证书校验开关，默认开启 | 勾选/取消勾选 |

5. 点击「连通性校验」确认服务可访问
6. 点击「保存」完成添加

<div style="display: flex; justify-content: left;">
  <img src="../assets/mcp-add-remote-form.png" alt="「添加 MCP 服务」弹窗的「添加MCP服务器」页签与连接表单" style="width: 80%; height: auto;" />
</div>

> 「连通性校验」在保存前对配置做快速握手验证；保存后仍可在服务卡片上重新发起「连通性校验」，此时会完整拉取服务的工具列表。表单还支持填写描述、标签，并可将服务加入指定分组、设置组内权限。

### SSL 证书校验

如果远程 MCP 服务使用自签名或内部 CA 签发的 HTTPS 证书，可取消勾选「校验 SSL 证书」。该选项默认开启，同时作用于服务发现、健康检查与智能体运行时调用；保存后可在服务详情/编辑弹窗中修改。

### 示例：接入 ModelScope GitHub MCP

ModelScope 提供了丰富的 MCP 服务，以下是接入 GitHub MCP 的示例：

1. 访问 [ModelScope MCP 市场](https://modelscope.cn/mcp) 查找 GitHub MCP
2. 获取服务的 SSE 端点地址
3. 在 Nexent 中填写配置：

```json
{
  "name": "modelscope-github",
  "url": "https://api.modelscope.cn/mcp/servers/github",
  "headers": {}
}
```

4. 完成校验后即可使用

## 🐳 方式二：容器化部署接入

适用于以 Docker 容器方式运行的 MCP 服务，如通过 npx 部署的服务。

### 操作步骤

1. 进入 **MCP 仓库** → **我的 MCP** 页面
2. 点击「添加 MCP 服务」
3. 在弹出的添加窗口中切换到「添加容器化MCP服务」页签
4. 填写容器配置 JSON：

```json
{
  "mcpServers": {
    "service-name": {
      "command": "npx",
      "args": ["-y", "@modelScope/mcp-server-package@version"]
    }
  }
}
```

5. 填写容器端口号
6. 点击「保存」，系统会自动启动容器并配置

<!-- TODO(image): 截图「添加容器化MCP服务」页签，展示容器配置 JSON 与端口号字段；保存为 doc/docs/zh/integration/assets/mcp-add-container-form.png -->

### 端口说明

端口行为根据 Nexent 自身的部署方式自动区分：

- **Docker/Kubernetes 部署**：容器端口为统一默认端口，由系统自动分配并锁定，无需手动设置
- **本地部署**：端口由用户设置，可点击「推荐端口」一键获取可用端口，系统会自动检测端口占用

## 🔄 方式三：API 转 MCP

这是 Nexent 提供的强大功能，可以将已有的 REST API 快速转换为 MCP 工具，无需编写 MCP Server 代码。

### 适用场景

- 企业内部已有 REST API 接口，希望快速赋予智能体调用能力
- 第三方服务提供 HTTP API 但没有 MCP 适配
- 快速原型验证，需要将 API 能力快速暴露给智能体

### 操作步骤

该功能有两个入口：**MCP 仓库** → **我的 MCP** → 点击「添加 MCP 服务」后切换到「API转换为MCP」页签；或在 **智能体开发** 页面打开「MCP 配置」。

1. 选择「API转换为MCP」页签
2. 填写配置：

| 配置项 | 说明 | 示例 |
|--------|------|------|
| **服务名称** | MCP 服务的显示名称 | `company-crm-api` |
| **OpenAPI JSON配置** | OpenAPI 3.x 规范的 JSON 内容 | （粘贴 JSON） |
| **服务地址** | API 服务的基础地址 | `https://api.example.com` |
| **自定义 Headers** | 调用 API 时附加的 HTTP 请求头（JSON 格式） | `{"Authorization": "Bearer xxx"}` |

3. 点击「添加」完成转换

<!-- TODO(image): 截图「API转换为MCP」页签表单（服务名称、OpenAPI JSON配置、服务地址、自定义 Headers）；保存为 doc/docs/zh/integration/assets/mcp-add-openapi-form.png -->

### OpenAPI 规范要求

转换功能支持 OpenAPI 3.x 规范的以下特性：

- GET/POST/PUT/DELETE 等 HTTP 方法
- Path 参数、Query 参数、Header 参数
- Request Body（JSON 格式）
- 认证信息：通过「自定义 Headers」传入（如 `Authorization: Bearer ...`、`X-API-Key: ...`）

### 示例：将内部工单系统转换为 MCP

假设您有一个工单系统，OpenAPI 定义如下：

```json
{
  "openapi": "3.0.0",
  "info": {"title": "工单系统", "version": "1.0.0"},
  "paths": {
    "/tickets": {
      "get": {
        "summary": "获取工单列表",
        "parameters": [
          {"name": "status", "in": "query", "schema": {"type": "string"}}
        ]
      },
      "post": {
        "summary": "创建工单",
        "requestBody": {
          "content": {
            "application/json": {
              "schema": {
                "type": "object",
                "properties": {
                  "title": {"type": "string"},
                  "description": {"type": "string"}
                }
              }
            }
          }
        }
      }
    }
  }
}
```

转换为 MCP 后，智能体即可通过自然语言调用这些接口，如「查询所有待处理的工单」。

## 📦 方式四：上传 MCP 镜像

如果第三方提供的是打包好的 Docker 镜像（.tar 文件），可以直接上传镜像部署为 MCP 服务：

1. 在「添加 MCP 服务」窗口切换到「上传MCP镜像」页签
2. 上传 `.tar` 镜像文件并填写端口号
3. 提交后系统自动创建容器并注册服务

<!-- TODO(image): 截图「上传MCP镜像」页签（.tar 上传与端口字段）；保存为 doc/docs/zh/integration/assets/mcp-upload-image.png -->

> 该功能默认关闭，需要管理员在部署配置中开启「上传镜像」（`ENABLE_UPLOAD_IMAGE`）。在 Kubernetes 中部署时，镜像需预先发布到集群可访问的仓库，并在 `.env` 中登记镜像摘要与引用的映射，详见 [MCP 仓库](../../user-guide/resource-repository/mcp-repository)。

## 🛠️ 管理已接入的 MCP 服务

### 查看服务状态

每张服务卡片会显示以下状态：

| 标识 | 说明 |
|------|------|
| **启用/已启用** | 服务是否启用，禁用后工具不出现在智能体工具选择中 |
| **审核中** | 申请上架待管理员审核 |
| **已上架** | 已在仓库中共享 |
| **已驳回** | 上架申请未通过 |

<!-- TODO(image): 截图「我的 MCP」服务卡片，展示启用/审核中/已上架/已驳回状态标识与常用操作按钮；保存为 doc/docs/zh/integration/assets/mcp-service-card-status.png -->

### 常用操作

- **编辑**：修改服务配置
- **连通性校验**：测试服务连接状态
- **申请上架**：将服务共享给同租户成员
- **删除**：移除服务（容器化服务会同步清理容器）

## 🤖 在智能体中使用 MCP 工具

### 分配到智能体

1. 打开要编辑的智能体，进入“智能体配置”。
2. 在“工具管理”中点击“点击添加工具”，切换到“MCP 服务”。
3. 展开已接入的服务并勾选需要的工具。
4. 填写工具的必填参数，确认选择后在“工具管理”中检查结果。界面步骤见[添加 MCP 工具](../../user-guide/local-tools/index.md#configure-mcp-tools)。

### 工具测试

在分配工具时，可以点击工具卡片的「测试」按钮验证功能：

1. 填写测试参数
2. 点击「执行测试」
3. 查看返回结果

## ⭐ 最佳实践

### 安全建议

1. **保护认证信息**：使用平台的密钥管理功能，避免在配置中明文存储 Token
2. **最小权限原则**：仅申请服务所需的最小权限
3. **定期轮换**：定期更换 API Key 等认证信息

### 性能建议

1. **服务可用性**：确保 MCP 服务稳定可靠，避免拉低智能体响应速度
2. **超时设置**：为耗时操作设置合理的超时时间
3. **错误处理**：利用工具测试功能提前发现并处理问题

### 维护建议

1. **版本管理**：关注 MCP 服务更新，及时升级到稳定版本
2. **日志监控**：监控服务调用日志，发现异常及时处理
3. **依赖管理**：记录服务依赖关系，便于故障排查

## ❓ 常见问题

### Q: MCP 服务连接失败怎么办？

1. 检查服务 URL 是否可访问
2. 确认网络连通性和防火墙配置
3. 验证认证信息是否正确
4. 查看服务是否正常运行

### Q: API 转 MCP 如何配置认证？

通过「自定义 Headers」传入认证信息，例如：

```json
{"Authorization": "Bearer xxx"}
```

使用 API Key 请求头时：

```json
{"X-API-Key": "xxx"}
```

### Q: 如何开发自己的 MCP 服务？

请参阅 [MCP 工具开发](../../backend/tools/mcp) 文档。

## 🔗 相关资源

- [MCP 仓库](../../user-guide/resource-repository/mcp-repository) — 浏览、安装和管理 MCP 服务的详细指导
- [智能体配置](../../user-guide/agent-configuration) — 在智能体中使用 MCP 工具
- [MCP 工具开发](../../backend/tools/mcp) — 开发自定义 MCP 服务
- [MCP 生态系统](../../mcp-ecosystem/overview) — 了解更多 MCP 生态
