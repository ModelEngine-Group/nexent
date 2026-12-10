# A2A 配置

A2A（Agent-to-Agent）让不同平台的智能体可以互相调用。通过 **A2A Client**，Nexent 可以发现外部 Agent，并把它作为协作智能体。通过 **A2A Server**，外部平台可以发现和调用已发布的 Nexent 智能体。

## A2A Client {#a2a-client}

打开「智能体配置」，进入要使用外部 Agent 的主智能体，在「协作智能体管理」区域点击「接入第三方智能体」。如果是新建智能体，请先保存，再添加协作智能体。

### 通过 Agent Card URL 发现 {#discover-by-url}

Agent Card 是描述智能体的 JSON 文档，包含名称、技能、调用地址、协议和流式能力等信息。向服务提供方获取 Agent Card URL，例如 `https://agent.example.com/.well-known/agent-card.json`。

1. 在「A2A Agent 发现」中选择「URL 发现」，填写「Agent Card URL」。
2. 如果获取卡片需要凭证，在「自定义请求头」中填写键和值均为字符串的 JSON 对象，例如 `{"Authorization":"Bearer <card-token>"}`。Nexent 会保存这些请求头，并在获取和刷新该 Agent Card 时使用。
3. 「校验 SSL 证书」默认开启。服务使用自签名证书或 Nexent 尚未信任的内部 CA 时，可按环境需要取消勾选。该设置也用于刷新卡片和后续调用。
4. 点击「A2A发现」，检查返回的名称和调用地址。点击「添加到本地 Agent」即可把它关联到当前智能体。

![从「接入第三方智能体」打开 URL 发现，填写 Agent Card URL 和自定义请求头](./assets/agent-configuration/a2a/a2a-url-discovery.png)

### 通过 Nacos 发现 {#discover-by-nacos}

目标 Agent 需要事先注册到 Nacos 的 A2A 注册中心，且 Nexent 能访问 Nacos 和注册信息中提供的 Agent 地址。

1. 切换到「Nacos 发现」。已有配置时，在表格中选择一条配置。首次使用时，点击「添加 Nacos 配置」，填写配置名称、Nacos 地址（例如 `http://nacos.example.com:8848`）和命名空间。命名空间默认是 `public`。Nacos 开启认证时，填写 Nacos 用户名和密码。
2. 可先点击「测试连接」，再点击「保存并使用」。
3. 在「Agent 名称列表」中输入已注册的 Agent 名称，每输入一个名称按回车，可一次扫描多个 Agent。点击「扫描」。
4. 在「已发现的 Agent」中核对结果，对需要协作的 Agent 点击「添加到本地 Agent」。

![Nacos 发现页签中的连接配置、扫描条件和发现结果](./assets/agent-configuration/a2a/a2a-nacos-discovery.png)

### 选择调用协议与认证 {#client-protocol-and-auth}

在「已发现列表」中打开目标 Agent 的「协议设置」。可用协议取决于卡片列出的 `supportedInterfaces`，Nexent 支持以下两种调用方式。

| 协议 | 非流式 | 流式 |
| --- | --- | --- |
| HTTP + JSON（REST） | `POST <接口地址>/message:send` | `POST <接口地址>/message:stream` |
| JSON-RPC | 向接口地址发送 `SendMessage` 请求 | 向同一地址发送 `SendStreamingMessage` 请求 |

![在已发现列表的「协议设置」中选择 JSONRPC 或 HTTP+JSON](./assets/agent-configuration/a2a/a2a-client-protocol.png)

在「已发现列表」中打开目标 Agent 的「Agent 认证」。Agent Card 的 `securitySchemes` 定义每个认证字段的类型和传递方式，`securityRequirements` 定义可用的认证组合。同一组内的字段必须填齐，有多个备选组合时选择一组即可。

![Agent 认证弹窗中的 X-HW-ID 和 Authorization 字段](./assets/agent-configuration/a2a/a2a-client-authentication.png)

外部 Agent 作为子智能体调用时，支持无认证、HTTP Bearer（包括 JWT）、HTTP Basic 和通过请求头传递的 API Key。API Key 的请求头名称由 `apiKeySecurityScheme` 的 `name` 指定，HTTP 认证通过 `httpAuthSecurityScheme` 声明。Bearer 只填写 Token，Nexent 会添加 `Bearer` 前缀。Basic 填写 Base64 编码后的 `用户名:密码`。通过查询参数或 Cookie 传递 API Key 的方式仅适用于「已发现列表」中的直接对话。

Nexent 的 A2A Mock 提供下面四种可用于测试的配置。Agent Card URL 为 `<Mock 服务地址>/<路径>/.well-known/agent-card.json`。

| Mock Agent（路径） | `securityRequirements` | 在「Agent 认证」中填写 | 调用时发送的认证请求头 |
| --- | --- | --- | --- |
| `nexent_a2a_mock_basic`（`basic`） | 无认证要求 | 无需配置 | 无 |
| `nexent_a2a_mock_idkey`（`idkey`） | `hwId` + `hwAppKey` | `hwId` 填 `hw-id-001`，`hwAppKey` 填 `hw-key-001` | `X-HW-ID`、`X-HW-APPKEY` |
| `nexent_a2a_mock_jwt`（`jwt`） | `hwId` + `hwBearerJwt` | `hwId` 填 `hw-id-002`，`hwBearerJwt` 填 `jwt` 对应的测试 Token | `X-HW-ID`、`Authorization: Bearer <token>` |
| `nexent_a2a_mock_both`（`both`） | `hwId` + `hwAppKey`，或 `hwId` + `hwBearerJwt` | `hwId` 填 `hw-id-003`。选择应用密钥组合时填写 `hw-key-003`，选择 JWT 组合时填写 `both` 对应的测试 Token | `X-HW-ID` 加上 `X-HW-APPKEY` 或 `Authorization: Bearer <token>` |

![both Mock 的调用认证方式下拉框，展示应用密钥和 Bearer JWT 两套组合](./assets/agent-configuration/a2a/a2a-client-authentication-both.png)

#### Agent Card 认证字段示例

下列片段仅摘录认证字段，省略了可选的描述。`basic` 的卡片省略 `securitySchemes` 和 `securityRequirements`，因此认证部分为空。`both` 的数组包含两项，每项是一套可单独使用的认证组合。

::: code-group

```json [basic]
{}
```

```json [idkey]
{
  "securitySchemes": {
    "hwId": {
      "apiKeySecurityScheme": { "location": "header", "name": "X-HW-ID" }
    },
    "hwAppKey": {
      "apiKeySecurityScheme": { "location": "header", "name": "X-HW-APPKEY" }
    }
  },
  "securityRequirements": [
    { "schemes": { "hwId": {}, "hwAppKey": {} } }
  ]
}
```

```json [jwt]
{
  "securitySchemes": {
    "hwId": {
      "apiKeySecurityScheme": { "location": "header", "name": "X-HW-ID" }
    },
    "hwBearerJwt": {
      "httpAuthSecurityScheme": { "scheme": "bearer", "bearerFormat": "JWT" }
    }
  },
  "securityRequirements": [
    { "schemes": { "hwId": {}, "hwBearerJwt": {} } }
  ]
}
```

```json [both]
{
  "securitySchemes": {
    "hwId": {
      "apiKeySecurityScheme": { "location": "header", "name": "X-HW-ID" }
    },
    "hwAppKey": {
      "apiKeySecurityScheme": { "location": "header", "name": "X-HW-APPKEY" }
    },
    "hwBearerJwt": {
      "httpAuthSecurityScheme": { "scheme": "bearer", "bearerFormat": "JWT" }
    }
  },
  "securityRequirements": [
    { "schemes": { "hwId": {}, "hwAppKey": {} } },
    { "schemes": { "hwId": {}, "hwBearerJwt": {} } }
  ]
}
```

:::


### 作为子智能体调用 {#call-as-subagent}

1. 添加后，确认目标 Agent 已出现在主智能体的「协作智能体」区域。
2. 在主智能体的提示词中说明适合委派给它的任务，例如「查询天气时，调用天气助手获取城市和日期对应的预报」。
3. 在「调试」中提交能触发委派的问题，并展开子智能体的运行记录。验证后发布主智能体，即可在发布版本中使用该协作配置。

Jiuwen 和 Smolagents 都根据所选协议及 Agent Card 的 `capabilities.streaming` 决定如何调用。同一个智能体可以使用支持流式的外部 Agent，也可以使用只支持普通 JSON 响应的外部 Agent。

| 运行框架 | 卡片声明支持流式 | 卡片未声明支持流式 |
| --- | --- | --- |
| Jiuwen | 通过 Jiuwen 的 A2A 客户端发起流式请求，收到正文时更新子智能体展示区域，结束时确认最终正文 | 发起普通请求，收到完整结果后展示 |
| Smolagents | 通过 Nexent 的 A2A 调用组件发起流式请求，将收到的正文转发到子智能体展示区域，结束时确认最终正文 | 发起普通请求，收到完整结果后展示 |

流式请求通过 SSE 接收。外部 Agent 通过 `artifactUpdate` 发送文本片段时，子智能体区域逐段更新，完成时确认正文且只显示一份。主智能体在一次子调用结束后接收完整结果，并据此继续执行。

![智能体调试页中展开的外部 A2A 子智能体调用记录与答复](./assets/agent-configuration/a2a/a2a-call-as-subagent.png)

## A2A Server {#a2a-server}

### 发布 Nexent 智能体 {#publish-as-a2a}

1. 在「智能体配置」中打开智能体，展开「高级设置」并勾选「启用A2A」。

   ![高级设置中的「启用A2A」选项](./assets/agent-configuration/a2a/a2a-enable.png)

2. 完成配置与调试，点击右上角「发布」，填写版本信息并确认发布。
3. 在「智能体发布」页找到「A2A 链接」，复制该智能体的 Agent Card URL。如果页面显示相对路径，请在路径前加上外部调用方可访问的北向服务地址。例如 Docker 本地部署的北向地址为 `http://localhost:5013/api`，跨机器调用时使用可访问的网关地址。
4. 为调用方准备有权调用该智能体的北向 API Key。Agent Card 可直接读取，发送消息和查询任务时需要在请求头中携带 `Authorization: Bearer <API Key>`。外部平台按卡片中的 `supportedInterfaces` 选择协议和实际调用地址。

Agent Card 通过 `securitySchemes` 和 `securityRequirements` 声明调用所需的 Bearer 认证。另一套 Nexent 可以在「已发现列表」中打开「Agent 认证」，将北向 API Key 填入 `nexentApiKey` 字段。已发现过该智能体时，可先刷新 Agent Card，再配置调用凭证。

如果卡片中的调用地址指向 `localhost` 或内部地址，请由部署管理员将 `NORTHBOUND_EXTERNAL_URL` 配置为调用方可访问的北向服务地址。

### 接口和消息格式 {#server-protocols}

Nexent 发布的 Agent 使用 A2A 1.0，支持 HTTP + JSON（REST）和 JSON-RPC 2.0 两种协议绑定。下表以 `/api/nb/a2a/{endpoint_id}` 为公共路径；实际地址以 Agent Card 为准。

| 操作 | HTTP + JSON（REST） | JSON-RPC 2.0 |
| --- | --- | --- |
| 获取 Agent Card | `GET /.well-known/agent-card.json` | 同一 Agent Card URL |
| 发送消息，等待完整响应 | `POST /message:send` | `POST /v1`，`method` 为 `SendMessage` |
| 发送消息，逐条接收 SSE | `POST /message:stream` | `POST /v1`，`method` 为 `SendStreamingMessage` |
| 按任务 ID 查询 | `GET /tasks/{task_id}` | `POST /v1`，`method` 为 `GetTask`，传入 `params.id` |

发布页面列出了流式调用端点。通过 Agent Card 自动选择调用模式的客户端还会检查 `capabilities.streaming`，普通发布生成的卡片默认将该字段设为 `false`。需要验证 SSE 时，可直接调用下文的流式端点。

以下示例使用虚构的销售分析智能体。请将域名、`YOUR_ENDPOINT_ID`、`YOUR_API_KEY` 替换为实际值。响应示例保留了与调用有关的字段，运行事件和生成的 ID 以实际返回为准。

#### 获取 Agent Card

```bash
curl 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/.well-known/agent-card.json'
```

响应为 `200 OK`，正文是普通 JSON。`supportedInterfaces` 中的 REST 地址供客户端拼接操作路径，JSON-RPC 地址则是可直接发起 `POST` 的完整端点。

```json
{
  "name": "销售分析助手",
  "description": "汇总销售数据并给出趋势分析。",
  "version": "3",
  "capabilities": { "streaming": false },
  "securitySchemes": {
    "nexentApiKey": {
      "httpAuthSecurityScheme": { "scheme": "bearer" }
    }
  },
  "securityRequirements": [
    { "schemes": { "nexentApiKey": {} } }
  ],
  "supportedInterfaces": [
    {
      "protocolBinding": "JSONRPC",
      "url": "https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/v1",
      "protocolVersion": "1.0"
    },
    {
      "protocolBinding": "HTTP+JSON",
      "url": "https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID",
      "protocolVersion": "1.0"
    }
  ],
  "skills": [
    { "id": "chat", "name": "销售分析助手", "description": "汇总销售数据并给出趋势分析。" }
  ]
}
```

#### HTTP + JSON（REST）

##### 发送消息 · `message:send`

A2A 1.0 的发送消息接口可以返回 `message` 或 `task`。在 Nexent 中，独立问答返回 `message`。带上 `contextId` 或非空 `history` 时，Nexent 创建任务并返回 `task`。如果请求带上已有且可继续的 `taskId`，则沿用该任务。

**请求示例一 · 独立问答**

```bash
curl 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/message:send' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -H 'A2A-Version: 1.0' \
  -H 'Content-Type: application/json' \
  -d '{"message":{"messageId":"msg-001","role":"ROLE_USER","parts":[{"text":"请总结本周销售数据"}]}}'
```

该请求成功时返回 `200 OK` 和 `message`。可在 `message.parts[].data` 中查找 `type` 为 `final_answer` 的运行事件。

```json
{
  "message": {
    "messageId": "msg_2811da7168084a759589d33a923086bd",
    "role": "ROLE_AGENT",
    "parts": [
      {"mediaType": "application/json", "data": {"type": "final_answer", "content": "本周销售额较上周增长 8%。"}}
    ]
  }
}
```

**请求示例二 · 在同一上下文中继续对话**

假设上一轮已经总结了销售数据，这一轮要把结论改成周报文案。后续请求可以继续使用同一个 `contextId`，把这些问题归到同一个业务上下文。需要 Agent 看到上一轮说了什么，就把相关消息放进 `history`。

- `message.contextId` 是上下文 ID。示例使用 `sales-demo`。
- `history` 是这次请求要带给 Agent 的历史消息，放在 REST 请求体顶层，与 `message` 同级。

```bash
curl 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/message:send' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -H 'A2A-Version: 1.0' \
  -H 'Content-Type: application/json' \
  -d '{
    "message": {
      "messageId": "msg-sales-follow-up",
      "contextId": "sales-demo",
      "role": "ROLE_USER",
      "parts": [{"text": "把刚才的结论改成适合周报的一句话。"}]
    },
    "history": [
      {"role": "ROLE_USER", "parts": [{"text": "请总结本周销售数据。"}]},
      {"role": "ROLE_AGENT", "parts": [{"text": "本周销售额较上周增长 8%。"}]}
    ]
  }'
```

该请求成功时返回 `200 OK` 和 `task`。示例中的 `TASK_STATE_COMPLETED` 表示周报改写已经完成，仍可用 `task.id` [查询这次改写的结果](#query-a2a-task)。

```json
{
  "task": {
    "id": "task_bb97e18225ec4a27aab459149fe3e624",
    "contextId": "sales-demo",
    "status": {
      "state": "TASK_STATE_COMPLETED",
      "timestamp": "2026-12-10T06:29:00Z",
      "message": {
        "role": "ROLE_AGENT",
        "parts": [
          {"mediaType": "application/json", "data": {"type": "final_answer", "content": "本周销售额环比增长 8%。"}}
        ]
      }
    }
  }
}
```

##### 流式发送消息 · `message:stream`

```bash
curl -N 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/message:stream' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -H 'A2A-Version: 1.0' \
  -H 'Accept: text/event-stream' \
  -H 'Content-Type: application/json' \
  -d '{"message":{"messageId":"msg-002","contextId":"sales-demo","role":"ROLE_USER","parts":[{"text":"请总结本周销售数据"}]}}'
```

响应为 `200 OK`，内容类型为 `text/event-stream`。每条 `data:` 都是独立的 JSON，事件之间以空行分隔。下面演示 Agent 分三次发出答复正文的情况。客户端可以按到达顺序读取 `artifactUpdate.artifact.parts[].data.content`，先显示「本周销售额」，再追加「较上周增长」和「 8%。」。空的 `parts` 配合 `lastChunk: true` 标记片段结束，最后的 `statusUpdate` 给出任务状态。正文分几次发送取决于 Agent 的输出方式。

```text
data: {"statusUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","status":{"state":"TASK_STATE_WORKING"}}}

data: {"artifactUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","artifact":{"parts":[{"mediaType":"application/json","data":{"type":"final_answer","answer_phase":"delta","content":"本周销售额"}}],"lastChunk":false},"append":true,"lastChunk":false}}

data: {"artifactUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","artifact":{"parts":[{"mediaType":"application/json","data":{"type":"final_answer","answer_phase":"delta","content":"较上周增长"}}],"lastChunk":false},"append":true,"lastChunk":false}}

data: {"artifactUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","artifact":{"parts":[{"mediaType":"application/json","data":{"type":"final_answer","answer_phase":"delta","content":" 8%。"}}],"lastChunk":false},"append":true,"lastChunk":false}}

data: {"artifactUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","artifact":{"parts":[],"lastChunk":true},"append":true,"lastChunk":true}}

data: {"statusUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","status":{"state":"TASK_STATE_COMPLETED","timestamp":"2026-12-10T06:30:00Z"}}}
```

##### 查询任务 · `GET /tasks/{task_id}` {#query-a2a-task}

任务（`task`）是 Nexent 对一次具体处理的记录，例如示例二的「把销售结论改成周报文案」。任务记录有自己的状态，完成后可以查询保存的回答。一个 `contextId` 可以关联多次问答，每次创建的任务都有自己的 `taskId`。任务下若有多件产物，`artifactId` 用于标识其中某一件。

查询时使用发起任务时的调用身份，把任务 ID 放进 URL。普通响应里取 `task.id`，流式事件里取 `taskId`。下面直接使用示例二返回的任务 ID。单轮流式调用没有创建任务时，事件中的 `simple` 只是标识，无需查询。

```bash
curl 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/tasks/task_bb97e18225ec4a27aab459149fe3e624' \
  -H 'Authorization: Bearer YOUR_API_KEY'
```

响应为 `200 OK`。`task.status` 给出当前状态，已保存的答复正文位于 `task.artifacts[].parts[].text`。

```json
{
  "task": {
    "id": "task_bb97e18225ec4a27aab459149fe3e624",
    "contextId": "sales-demo",
    "status": { "state": "TASK_STATE_COMPLETED", "timestamp": "2026-12-10T06:29:00" },
    "artifacts": [
      { "parts": [{ "text": "本周销售额环比增长 8%。" }], "lastChunk": true }
    ]
  }
}
```

如果 Agent 正在等待补充输入，也可以把原任务 ID 放在下一条消息的 `message.taskId` 中，继续这一次处理。任务完成后，如果要在同一上下文里提出新问题，沿用 `contextId` 并按需传入 `history`。

#### JSON-RPC 2.0

请求发送到 Agent Card 列出的 JSON-RPC URL。A2A 消息放入 `params`，`id` 用于匹配请求和响应。

##### 发送消息 · `SendMessage`

```bash
curl 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/v1' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -H 'A2A-Version: 1.0' \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"SendMessage","params":{"message":{"messageId":"msg-003","role":"ROLE_USER","parts":[{"text":"请总结本周销售数据"}]}}}'
```

`SendMessage` 与 REST 的 `message:send` 使用相同的判断规则。`contextId` 和 `taskId` 写在 `params.message` 中，历史消息写在 `params.history` 中。下面的请求只包含当前消息，因此成功时返回 `result.message`。如果请求创建或继续任务，则返回 `result.task`。JSON-RPC 方法错误通过 `error` 返回。

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "message": {
      "messageId": "msg_4641837bb25746df85271a2995d88640",
      "role": "ROLE_AGENT",
      "parts": [
        {"mediaType": "application/json", "data": {"type": "final_answer", "content": "本周销售额较上周增长 8%。"}}
      ]
    }
  }
}
```

##### 流式发送消息 · `SendStreamingMessage`

```bash
curl -N 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/v1' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -H 'A2A-Version: 1.0' \
  -H 'Accept: text/event-stream' \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":2,"method":"SendStreamingMessage","params":{"message":{"messageId":"msg-004","contextId":"sales-demo","role":"ROLE_USER","parts":[{"text":"请总结本周销售数据"}]}}}'
```

响应内容类型为 `text/event-stream`。每条成功事件的 `data:` 都带有相同的 JSON-RPC 请求 ID。正文同样分段到达，客户端从 `result.artifactUpdate.artifact.parts` 读取并依次追加。

```text
data: {"jsonrpc":"2.0","id":2,"result":{"statusUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","status":{"state":"TASK_STATE_WORKING"}}}}

data: {"jsonrpc":"2.0","id":2,"result":{"artifactUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","artifact":{"parts":[{"mediaType":"application/json","data":{"type":"final_answer","answer_phase":"delta","content":"本周销售额"}}],"lastChunk":false},"append":true,"lastChunk":false}}}

data: {"jsonrpc":"2.0","id":2,"result":{"artifactUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","artifact":{"parts":[{"mediaType":"application/json","data":{"type":"final_answer","answer_phase":"delta","content":"较上周增长"}}],"lastChunk":false},"append":true,"lastChunk":false}}}

data: {"jsonrpc":"2.0","id":2,"result":{"artifactUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","artifact":{"parts":[{"mediaType":"application/json","data":{"type":"final_answer","answer_phase":"delta","content":" 8%。"}}],"lastChunk":false},"append":true,"lastChunk":false}}}

data: {"jsonrpc":"2.0","id":2,"result":{"artifactUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","artifact":{"parts":[],"lastChunk":true},"append":true,"lastChunk":true}}}

data: {"jsonrpc":"2.0","id":2,"result":{"statusUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","status":{"state":"TASK_STATE_COMPLETED","timestamp":"2026-12-10T06:31:00Z"}}}}
```

##### 查询任务 · `GetTask`

```bash
curl 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/v1' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -H 'A2A-Version: 1.0' \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":3,"method":"GetTask","params":{"id":"YOUR_TASK_ID"}}'
```

任务对象直接位于 `result`。`params.id` 是要查询的任务 ID，外层 `id` 是本次 JSON-RPC 请求的 ID。

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "result": {
    "id": "task_ef59a8d9393c46d99ce119a724389006",
    "contextId": "sales-demo",
    "status": { "state": "TASK_STATE_COMPLETED", "timestamp": "2026-12-10T06:31:00" },
    "artifacts": [
      { "parts": [{ "text": "本周销售额较上周增长 8%。" }], "lastChunk": true }
    ]
  }
}
```
