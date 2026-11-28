# Agent 智能体接入

Nexent 支持通过 **A2A（Agent-to-Agent）协议**接入第三方 Agent，实现跨平台的多智能体协作。通过 A2A 协议，您可以发现并使用其他平台开发的 Agent，将其作为协作智能体纳入您的工作流程。

## 🤝 什么是 A2A 协议

A2A（Agent-to-Agent）是一个开放协议，旨在实现不同平台、不同技术栈的 AI Agent 之间的互操作。通过 A2A 协议：

- **标准化通信**：统一的 Agent 发现和调用机制
- **能力抽象**：Agent 可以声明自己的能力，无需了解对方实现细节
- **跨平台协作**：来自不同供应商的 Agent 可以无缝协作

### A2A 协议核心概念

| 概念 | 说明 |
|------|------|
| **Agent Card** | Agent 的元数据描述文件，包含名称、描述、端点、能力等信息 |
| **Task** | 任务实体，代表一次 Agent 调用 |
| **Message** | 消息，支持同步和流式两种模式 |
| **Skill** | Agent 提供的具体能力列表 |

## 🔍 发现外部 A2A Agent

Nexent 支持两种发现外部 A2A Agent 的方式：

| 发现方式 | 适用场景 | 前置条件 |
|----------|----------|----------|
| **URL 发现** | 已知 Agent Card 地址 | Agent Card URL 可访问 |
| **Nacos 发现** | 批量发现注册到 Nacos 的 Agent | Nacos 服务运行中 |

### 方式一：URL 发现

当您知道目标 Agent 的 Agent Card 地址时，可以使用 URL 发现方式。

#### Agent Card 示例

符合 A2A 1.0 规范的 Agent Card 如下（端点地址优先从 `supportedInterfaces` 读取）：

```json
{
  "name": "data-analysis-agent",
  "description": "专业的数据分析助手，可以执行统计分析、生成图表、解读数据趋势",
  "url": "https://agent.example.com/nb/a2a/agent-123",
  "version": "1.0.0",
  "capabilities": {
    "streaming": true,
    "pushNotifications": false
  },
  "skills": [
    {
      "id": "statistical-analysis",
      "name": "统计分析",
      "description": "执行描述性统计和推断性统计"
    },
    {
      "id": "chart-generation",
      "name": "图表生成",
      "description": "根据数据生成各种类型的图表"
    }
  ],
  "supportedInterfaces": [
    {
      "url": "https://agent.example.com/nb/a2a/agent-123",
      "protocolVersion": "1.0",
      "capabilities": {"streaming": true}
    }
  ],
  "securitySchemes": {
    "bearer": {
      "type": "httpAuthSecurityScheme",
      "scheme": "bearer"
    }
  }
}
```

> 兼容旧版卡片：若无 `supportedInterfaces`，系统会依次尝试 `endpoints`（优先 `http-streaming`/`http-polling`）、`provider.url` 与顶层 `url` 字段。

#### 操作步骤

1. 进入 **智能体开发** 页面的「协作智能体」配置
2. 点击「接入第三方智能体」（或「A2A发现」按钮），打开「A2A Agent 发现」窗口
3. 选择「URL 发现」页签
4. 填写 Agent Card URL，例如：`https://example.com/.well-known/agent-card.json`
5. 如目标服务使用自签名或内部 CA 的 HTTPS 证书，可取消勾选「校验 SSL 证书」（默认开启，作用于发现、刷新与调用）
6. 如需认证，填写自定义请求头（JSON 格式）：

```json
{"Authorization": "Bearer <token>"}
```

7. 点击「A2A发现」按钮
8. 系统获取 Agent 信息后自动保存到「已发现列表」，并展示 Agent 详情
9. 在「已发现列表」中对 Agent 执行「添加为子 Agent」等操作

<!-- TODO(image): 截图「A2A Agent 发现」弹窗的「URL 发现」页签（Agent Card URL、校验 SSL 证书、自定义请求头）；保存为 doc/docs/zh/integration/assets/a2a-discovery-url-tab.png -->

#### 注意事项

- 自定义请求头仅用于获取和刷新 Agent Card，不会用于后续调用
- 再次发现同一 URL 时，留空会保留现有配置，填写 `{}` 可清空配置
- 外部 Agent 名称不能包含空白字符

### 📡 方式二：Nacos 发现

如果目标 Agent 注册在 Nacos 服务发现平台，可以使用 Nacos 发现方式批量接入。

#### 操作步骤

1. 进入 **智能体开发** 页面的「协作智能体」配置
2. 打开「A2A Agent 发现」窗口（「接入第三方智能体」/「A2A发现」按钮）
3. 选择「Nacos 发现」页签
4. 首次使用时，配置 Nacos 连接信息：

| 配置项 | 说明 | 示例 |
|--------|------|------|
| **配置名称** | 本次 Nacos 配置的名称 | `prod-nacos` |
| **Nacos 地址** | Nacos 服务地址 | `http://127.0.0.1:8848` |
| **命名空间** | Nacos 命名空间（默认 `public`） | `dev` |
| **用户名/密码** | Nacos 访问凭证（可选） | `nacos` / `nacos` |

5. 点击「测试连接」验证连通性，然后点击「保存并使用」
6. 填写要扫描的 Agent 服务名称（支持多个）
7. 点击「扫描」，系统从 Nacos 的 A2A 注册信息中获取匹配的 Agent 列表
8. 选择需要的 Agent，确认后加入「已发现列表」

> 系统固定使用 Nacos 默认分组 `DEFAULT_GROUP`。支持保存多套 Nacos 配置，并可对已有配置进行编辑、删除和连接测试。

<!-- TODO(image): 截图「Nacos 发现」页签（配置名称、Nacos 地址、命名空间、凭据、保存并使用/测试连接按钮）；保存为 doc/docs/zh/integration/assets/a2a-discovery-nacos-tab.png -->

#### 前提条件

- Nacos 服务正常运行
- 目标 Agent 已注册到 Nacos 的 A2A 注册接口（Nacos v3 管理 API `/nacos/v3/admin/ai/a2a`），注册信息中包含 Agent 服务地址
- 系统会按 Agent Card 的 well-known 路径（`agent-card.json` / `agent.json`）自动探测卡片

## 🛠️ 管理外部 Agent

在「已发现列表」中，每个外部 Agent 支持以下操作：

| 操作 | 说明 |
|------|------|
| **刷新** | 重新获取最新 Agent Card |
| **协议设置** | 选择调用协议：JSON-RPC（默认）或 HTTP + JSON |
| **Agent 认证** | 按 Agent Card 的 `securitySchemes` 填写认证凭证，凭证会注入后续每次调用（发现与刷新除外） |
| **对话** | 打开对话窗口，实时与 Agent 交互验证（兼做连通性与功能测试） |
| **添加为子 Agent** | 将 Agent 加入当前智能体的协作列表 |
| **删除** | 从已发现列表中移除 |

点击 Agent 卡片可查看完整信息：名称、描述、版本、URL 端点、能力列表（Skills）、调用协议支持。列表还会显示每个 Agent 的可用性状态（可用/不可用），便于在调用前发现服务异常。

<!-- TODO(image): 截图「已发现列表」及 Agent 操作（刷新/协议设置/Agent 认证/对话/添加为子 Agent/删除）；保存为 doc/docs/zh/integration/assets/a2a-discovered-list-actions.png -->

### 支持的认证方式

Agent Card 声明的 `securitySchemes` 支持以下类型，在「Agent 认证」中填写对应凭证即可：

- HTTP 认证（`httpAuthSecurityScheme`）：Bearer Token、Basic Auth 等（`bearerFormat: JWT` 时按 Bearer 处理）
- API Key（`apiKeySecurityScheme`）：可放置在 Header / Query / Cookie

## 👥 与外部 Agent 协作

发现并配置外部 Agent 后，可以将其设为当前智能体的协作智能体。

### 操作步骤

1. 在 **智能体开发** 页面，进入「协作智能体」配置
2. 切换到「外部智能体」页签，在列表中选择目标外部 Agent
3. Agent 会出现在「已选择的协作智能体」列表中
4. 保存智能体配置

被选中的外部 Agent 会作为可调用的工具暴露给主智能体（以调用名称区分），主智能体在执行任务时自主决定何时调用。

### 协作调用示例

当主智能体需要执行特定任务时，可以调用协作智能体：

```
用户：帮我分析这份销售数据，并生成周报

主智能体分析任务后，决定：
- 调用「数据分析 Agent」执行统计计算
- 调用「图表生成 Agent」生成可视化图表
- 综合结果生成最终周报
```

### 示例：接入 DataAgent A2A Agent

[DataAgent](https://gitcode.com/datagallery/dataagent) 是一个支持 A2A 协议的智能体平台，以下是接入步骤：

#### 1. 部署 DataAgent

参考 DataAgent 文档，以 A2A 服务模式启动。

> 如果 DataAgent 的 Agent Card 声明了 `securitySchemes`，可在添加后通过「Agent 认证」配置凭证；启动时未启用认证则无需额外配置。

#### 2. 获取 Agent Card 地址

DataAgent 以 A2A 模式启动后，其 Agent Card 地址为：
```
http://<IP>:9999/.well-known/agent-card.json
```

#### 3. 在 Nexent 中添加

1. 选择「URL 发现」
2. 填写 URL：`http://<IP>:9999/.well-known/agent-card.json`
3. 点击「发现」
4. 添加成功后配置调用协议为 HTTP + JSON

#### 4. 测试和使用

添加成功后，可以测试 Agent 响应，确认正常后将其设为协作智能体使用。

## ❓ 常见问题

### Q: Agent 发现失败怎么办？

1. 确认 Agent Card URL 可访问
2. 检查网络连通性和防火墙配置
3. 验证 Agent 服务是否正常运行
4. 确认认证信息是否正确

### Q: 调用协议应该如何选择？

- **JSON-RPC**：系统默认协议，符合 A2A 标准调用方式
- **HTTP + JSON**：如 Agent 端明确要求 REST 风格调用时选择

### Q: 如何开发支持 A2A 的 Agent？

请参阅 [A2A 协议规范](https://a2a-protocol.org/)，或参考 Nexent 的实现方式。

## 🔗 相关资源

- [添加外部 A2A Agent](../../user-guide/agent-development/a2a-external) — 在协作智能体中添加外部 A2A Agent 的完整操作指南
- [A2A 协议规范](https://a2a-protocol.org/) — 官方协议文档
