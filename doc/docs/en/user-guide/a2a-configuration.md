# A2A Configuration

A2A (Agent-to-Agent) lets agents on different platforms call one another. Use the **A2A Client** to discover external agents and add them as collaborators. Use the **A2A Server** to let other platforms discover and call a published Nexent agent.

## A2A Client {#a2a-client}

Open **Agent Configuration** and select the main agent that will use the external agent. In the collaborative agents section, click **Connect a third-party agent**. If you are creating a new agent, save it before adding collaborators.

### Discover an agent by its Agent Card URL {#discover-by-url}

An Agent Card is a JSON document that describes the agent's name, skills, endpoints, protocols, and streaming capabilities. Ask the service provider for the Agent Card URL, such as `https://agent.example.com/.well-known/agent-card.json`.

1. In **A2A Agent Discovery**, select **URL Discovery** and enter the **Agent Card URL**.
2. If the card requires credentials, enter a JSON object with string keys and values in **Custom Request Headers (Optional)**, such as `{"Authorization":"Bearer <card-token>"}`. Nexent saves these headers and uses them when fetching or refreshing that card.
3. **Verify SSL certificate** is on by default. If the service uses a self-signed certificate or an internal CA that Nexent does not trust, you can turn verification off for that environment. This setting also applies to card refreshes and subsequent calls.
4. Click **A2A Discover** and check the agent name and endpoint. Click **Add to Local Agent** to associate it with the current agent.

![URL Discovery dialog with Agent Card URL and custom request headers](./assets/agent-configuration/a2a/a2a-url-discovery.png)

### Discover agents through Nacos {#discover-by-nacos}

The agent must already be registered with the Nacos A2A registry. Nexent needs access to both Nacos and the agent endpoint listed in the registry.

1. Switch to **Nacos Discovery**. Select an existing configuration from the table, or click **Add Nacos Configuration** and enter a configuration name, a Nacos address such as `http://nacos.example.com:8848`, and a namespace. The default namespace is `public`. If Nacos requires authentication, enter the Nacos username and password.
2. You can click **Test Connection** before clicking **Save and Use**.
3. Under **Agent Names**, enter a registered name and press Enter. Repeat to scan for multiple agents at once, then click **Scan**.
4. Review **Discovered Agents** and click **Add to Local Agent** for each agent you want to use.

![Nacos Discovery with connection settings, scan criteria, and results](./assets/agent-configuration/a2a/a2a-nacos-discovery.png)

### Choose a protocol and configure authentication {#client-protocol-and-auth}

In **Discovered List**, open **Protocol Settings** for the agent. The Agent Card's `supportedInterfaces` field lists the available interfaces. Nexent supports the following protocols.

| Protocol | Non-streaming | Streaming |
| --- | --- | --- |
| HTTP + JSON (REST) | `POST <interface-url>/message:send` | `POST <interface-url>/message:stream` |
| JSON-RPC | Send `SendMessage` to the interface URL | Send `SendStreamingMessage` to the same URL |

![Protocol Settings with JSON-RPC and HTTP+JSON options](./assets/agent-configuration/a2a/a2a-protocol.png)

In **Discovered List**, open **Agent Authentication** for the agent. The Agent Card's `securitySchemes` defines the type and location of each credential. `securityRequirements` lists the acceptable combinations. When multiple combinations are available, choose one and fill in every credential it requires.

![Agent Authentication dialog with X-HW-ID and Authorization fields](./assets/agent-configuration/a2a/a2a-authentication.png)

Nexent can call external subagents with no authentication, HTTP Bearer authentication (including JWTs), HTTP Basic authentication, or an API key in a request header. For API keys, `apiKeySecurityScheme.name` specifies the header name. Cards declare HTTP authentication through `httpAuthSecurityScheme`. For Bearer authentication, enter the token alone and Nexent adds the `Bearer` prefix. For Basic authentication, enter the Base64-encoded `username:password`. API keys in query parameters or cookies are available only when chatting directly with the agent from **Discovered List**.

The Nexent A2A mock provides four test profiles. The Agent Card URL follows the pattern `<mock-service-url>/<path>/.well-known/agent-card.json`.

| Mock agent (path) | `securityRequirements` | Values to enter in **Agent Authentication** | Authentication headers sent |
| --- | --- | --- | --- |
| `nexent_a2a_mock_basic` (`basic`) | No authentication required | None | None |
| `nexent_a2a_mock_idkey` (`idkey`) | `hwId` + `hwAppKey` | `hw-id-001` for `hwId` and `hw-key-001` for `hwAppKey` | `X-HW-ID`, `X-HW-APPKEY` |
| `nexent_a2a_mock_jwt` (`jwt`) | `hwId` + `hwBearerJwt` | `hw-id-002` for `hwId` and the `jwt` profile's test token for `hwBearerJwt` | `X-HW-ID`, `Authorization: Bearer <token>` |
| `nexent_a2a_mock_both` (`both`) | `hwId` + `hwAppKey`, or `hwId` + `hwBearerJwt` | `hw-id-003` for `hwId`. Use `hw-key-003` for the application key option or the `both` profile's test token for the JWT option. | `X-HW-ID` with either `X-HW-APPKEY` or `Authorization: Bearer <token>` |

![Authentication menu for the both mock profile with application key and Bearer JWT options](./assets/agent-configuration/a2a/a2a-authentication-both.png)

#### Agent Card authentication examples

The examples show the authentication fields and omit optional descriptions. The `basic` card omits both `securitySchemes` and `securityRequirements`. The `both` card lists two alternatives in `securityRequirements`, either of which can be used on its own.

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


### Use an external agent as a subagent {#call-as-subagent}

1. After adding the external agent, confirm that it appears among the main agent's collaborators.
2. In the main agent's prompt, describe when it should delegate to the subagent. For example, tell it to ask the weather assistant for a forecast when the user provides a city and date.
3. In **Debug**, submit a request that should trigger delegation and expand the subagent's execution record. Once the call works as expected, publish the main agent to make the collaboration available in the published version.

Jiuwen and Smolagents use the selected protocol and the Agent Card's `capabilities.streaming` value to decide how to call an external agent. A main agent can use both streaming and non-streaming collaborators.

| Runtime | The card declares streaming support | The card does not declare streaming support |
| --- | --- | --- |
| Jiuwen | Uses the Jiuwen A2A client to stream the response, updates the subagent panel as text arrives, and confirms the final answer when the stream ends | Sends a non-streaming request and displays the complete result when it arrives |
| Smolagents | Uses Nexent's A2A client to stream the response, forwards the text to the subagent panel, and confirms the final answer when the stream ends | Sends a non-streaming request and displays the complete result when it arrives |

Streaming responses arrive over SSE. When the external agent sends text in `artifactUpdate` events, the subagent panel updates as each fragment arrives. On completion, it confirms the final answer without displaying it twice. The main agent receives the complete result after the subagent call ends and uses it to continue.

![Expanded external A2A subagent call and answer on the Agent Debug page](./assets/agent-configuration/a2a/a2a-call-as-subagent.png)

## A2A Server {#a2a-server}

### Publish a Nexent agent {#publish-as-a2a}

1. Open the agent in **Agent Configuration**, expand **Advanced settings**, and select **Enable A2A**.

   ![Enable A2A checkbox under Advanced settings](./assets/agent-configuration/a2a/a2a-enable.png)

2. Finish configuring and debugging the agent. Click **Publish** in the upper-right corner, enter the version details, and confirm.
3. On the publishing page, find **A2A access** and copy the Agent Card URL. If the page shows a relative path, prepend a Northbound service address that the caller can reach. For example, a local Docker deployment uses `http://localhost:5013/api`. For calls from another machine, use a reachable gateway address.
4. Provide the caller with a Northbound API key that has permission to call this agent. The Agent Card is publicly readable. Sending messages and querying tasks require the `Authorization: Bearer <API Key>` header. External platforms use the card's `supportedInterfaces` to choose the protocol and endpoint.

The Agent Card declares the Bearer requirement through `securitySchemes` and `securityRequirements`. In another Nexent deployment, open **Agent Authentication** from **Discovered List** and enter the Northbound API key in the `nexentApiKey` field. If you already discovered the agent, refresh its Agent Card before configuring the credential.

If the Agent Card advertises `localhost` or an internal address, ask the deployment administrator to set `NORTHBOUND_EXTERNAL_URL` to a Northbound service address that callers can reach.

### Endpoints and message formats {#server-protocols}

Agents published by Nexent use A2A 1.0 and support HTTP + JSON (REST) and JSON-RPC 2.0. The table uses `/api/nb/a2a/{endpoint_id}` as the common path prefix. Use the addresses advertised in your Agent Card.

| Operation | HTTP + JSON (REST) | JSON-RPC 2.0 |
| --- | --- | --- |
| Read the Agent Card | `GET /.well-known/agent-card.json` | Same Agent Card URL |
| Send a message and wait for the response | `POST /message:send` | `POST /v1`, method `SendMessage` |
| Send a message and receive SSE events | `POST /message:stream` | `POST /v1`, method `SendStreamingMessage` |
| Get a task by ID | `GET /tasks/{task_id}` | `POST /v1`, method `GetTask`, with `params.id` |

Published Nexent Agent Cards advertise `capabilities.streaming: true`. Clients can choose either streaming or non-streaming message delivery.

The examples use a fictional sales analysis agent. Replace the hostname, `YOUR_ENDPOINT_ID`, and `YOUR_API_KEY` with your values.

#### Read the Agent Card

```bash
curl 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/.well-known/agent-card.json'
```

The server returns `200 OK` with a JSON response. For REST, append the operation path to the REST base URL in `supportedInterfaces`. For JSON-RPC, send `POST` requests directly to the listed URL.

```json
{
  "name": "Sales Analysis Assistant",
  "description": "Summarizes sales data and analyzes trends.",
  "version": "3",
  "capabilities": { "streaming": true },
  "securitySchemes": {
    "nexentApiKey": {
      "httpAuthSecurityScheme": { "scheme": "Bearer", "bearerFormat": "Nexent API Key" }
    }
  },
  "securityRequirements": [
    { "schemes": { "nexentApiKey": { "list": [] } } }
  ],
  "defaultInputModes": ["text/plain", "application/json"],
  "defaultOutputModes": ["text/plain", "application/json"],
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
    { "id": "chat", "name": "Sales Analysis Assistant", "description": "Summarizes sales data and analyzes trends.", "tags": ["sales analysis"] }
  ]
}
```

#### HTTP + JSON（REST）

##### Send a message · `message:send`

An A2A 1.0 send-message response can contain a `message` or a `task`. In Nexent, an independent question returns a `message`. When you provide a `contextId` or non-empty `history`, Nexent creates and returns a `task`. If you provide the `taskId` of an existing task that can still be continued, Nexent uses that task.

**Request example 1 · Ask an independent question**

```bash
curl 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/message:send' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -H 'A2A-Version: 1.0' \
  -H 'Content-Type: application/json' \
  -d '{"message":{"messageId":"msg-001","role":"ROLE_USER","parts":[{"text":"Summarize sales for this week"}]}}'
```

On success, the server returns `200 OK` with a `message`. Read the full answer from `message.parts[].text`. Reuse the server-generated `contextId` for related requests.

```json
{
  "message": {
    "messageId": "msg_2811da7168084a759589d33a923086bd",
    "contextId": "sales-demo",
    "role": "ROLE_AGENT",
    "parts": [
      {"text": "Sales rose 8% from last week."}
    ]
  }
}
```

**Request example 2 · Follow up in the same context**

Suppose the agent summarized sales data in the previous turn and you now want a sentence for the weekly report. Reuse the same `contextId` to group related requests. Include the earlier messages in `history` so the agent can use them in this turn.

- `message.contextId` identifies the context. This example uses `sales-demo`.
- `history` is a Nexent request field for supplying earlier messages to the current run. In a REST request it sits alongside `message`.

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
      "parts": [{"text": "Turn the previous summary into one sentence for the weekly report."}]
    },
    "history": [
      {"role": "ROLE_USER", "parts": [{"text": "Summarize sales for this week."}]},
      {"role": "ROLE_AGENT", "parts": [{"text": "Sales rose 8% from last week."}]}
    ]
  }'
```

On success, the server returns `200 OK` with a `task`. Read the answer from `task.artifacts[].parts[].text` and use `task.id` to [look up the task](#query-a2a-task).

```json
{
  "task": {
    "id": "task_bb97e18225ec4a27aab459149fe3e624",
    "contextId": "sales-demo",
    "status": {
      "state": "TASK_STATE_COMPLETED",
      "timestamp": "2026-12-10T06:29:00Z"
    },
    "artifacts": [
      {"artifactId": "answer", "parts": [{"text": "Weekly sales grew 8% week over week."}]}
    ]
  }
}
```

##### Stream a message · `message:stream`

```bash
curl -N 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/message:stream' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -H 'A2A-Version: 1.0' \
  -H 'Accept: text/event-stream' \
  -H 'Content-Type: application/json' \
  -d '{"message":{"messageId":"msg-002","contextId":"sales-demo","role":"ROLE_USER","parts":[{"text":"Summarize sales for this week"}]}}'
```

The server returns `200 OK` with `text/event-stream`. Each `data:` line contains one JSON object, with a blank line between events. A task stream starts with `task`, delivers process events and answer fragments through `artifactUpdate`, and reports completion through `statusUpdate`. If the agent replies directly with a complete message, the stream may send a single `message` and close.

- The stream includes process events by default. Read them from `parts[].data` in the `execution-events` artifact. `data.type` preserves the Nexent event type. Use `data.step_id` and `data.tool_call_id` to associate events with a step and tool call.
- Read the answer from `parts[].text` in the `answer` artifact. Use `append: false` to set its content and `append: true` to append to the same artifact.
- `lastChunk` is an optional artifact marker. Nexent forwards events as they arrive. Use the final `statusUpdate.status.state` to determine how the task ended.

[A2A 1.0 streaming responses](https://a2a-protocol.org/v1.0.0/specification/#312-send-streaming-message)

```text
data: {"task":{"id":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","status":{"state":"TASK_STATE_WORKING"}}}

data: {"artifactUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","artifact":{"artifactId":"execution-events","parts":[{"mediaType":"application/json","data":{"type":"model_output_thinking","step_id":"step-1","content":"I'll compare this week's sales with last week's."}}]},"append":false}}

data: {"artifactUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","artifact":{"artifactId":"execution-events","parts":[{"mediaType":"application/json","data":{"type":"tool","tool_name":"query_sales","step_id":"step-1","tool_call_id":"call-1","content":"Querying this week's sales data"}}]},"append":true}}

data: {"artifactUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","artifact":{"artifactId":"execution-events","parts":[{"mediaType":"application/json","data":{"type":"tool_result","tool_name":"query_sales","step_id":"step-1","tool_call_id":"call-1","content":"Sales data retrieved"}}]},"append":true}}

data: {"artifactUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","artifact":{"artifactId":"answer","parts":[{"text":"Sales"}]},"append":false}}

data: {"artifactUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","artifact":{"artifactId":"answer","parts":[{"text":" rose"}]},"append":true}}

data: {"artifactUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","artifact":{"artifactId":"answer","parts":[{"text":" 8% from last week."}]},"append":true}}

data: {"statusUpdate":{"taskId":"task_da3494e5e77b41b48de8315470ed41b0","contextId":"sales-demo","status":{"state":"TASK_STATE_COMPLETED","timestamp":"2026-12-10T06:30:00Z"}}}
```

##### Get a task · `GET /tasks/{task_id}` {#query-a2a-task}

A task is Nexent's record of a specific operation, such as rewriting the sales summary in example 2. It has a status and can store an answer for later retrieval. A `contextId` can group multiple interactions, and each task has its own `taskId`. An `artifactId` identifies an individual item of output within a task.

Query the task using the same caller identity that created it. Use `task.id` from the start of the stream or `taskId` from a subsequent event. This example uses the `task.id` returned by non-streaming example 2.

```bash
curl 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/tasks/task_bb97e18225ec4a27aab459149fe3e624' \
  -H 'Authorization: Bearer YOUR_API_KEY'
```

The A2A 1.0 REST response returns the `Task` object directly. Read the current state from `status` and the saved answer from `artifacts[].parts[].text`.

```json
{
  "id": "task_bb97e18225ec4a27aab459149fe3e624",
  "contextId": "sales-demo",
  "status": {
    "state": "TASK_STATE_COMPLETED",
    "timestamp": "2026-12-10T06:29:00Z"
  },
  "artifacts": [
    {"artifactId": "answer", "parts": [{"text": "Weekly sales grew 8% week over week."}]}
  ]
}
```

If the agent is waiting for more input, put the existing task ID in `message.taskId` on the next message to continue that task. After completion, you can ask a new question in the same context by reusing `contextId` and supplying `history` as needed.

#### JSON-RPC 2.0

Send requests to the JSON-RPC URL in the Agent Card. Put the A2A message in `params`. The `id` matches each request with its response.

##### Send a message · `SendMessage`

```bash
curl 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/v1' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -H 'A2A-Version: 1.0' \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"SendMessage","params":{"message":{"messageId":"msg-003","role":"ROLE_USER","parts":[{"text":"Summarize sales for this week"}]}}}'
```

`SendMessage` returns `result.message` or `result.task`. This example returns `result.message`, and the answer is in `result.message.parts[].text`. JSON-RPC method errors appear in `error`.

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "message": {
      "messageId": "msg_4641837bb25746df85271a2995d88640",
      "contextId": "sales-demo",
      "role": "ROLE_AGENT",
      "parts": [
        {"text": "Sales rose 8% from last week."}
      ]
    }
  }
}
```

##### Stream a message · `SendStreamingMessage`

```bash
curl -N 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/v1' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -H 'A2A-Version: 1.0' \
  -H 'Accept: text/event-stream' \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":2,"method":"SendStreamingMessage","params":{"message":{"messageId":"msg-004","contextId":"sales-demo","role":"ROLE_USER","parts":[{"text":"Summarize sales for this week"}]}}}'
```

The response uses `text/event-stream`. Each event carries the same JSON-RPC request ID and wraps the A2A event in `result`. Read the process data and answer separately by `artifactId`.

```text
data: {"jsonrpc":"2.0","id":2,"result":{"task":{"id":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","status":{"state":"TASK_STATE_WORKING"}}}}

data: {"jsonrpc":"2.0","id":2,"result":{"artifactUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","artifact":{"artifactId":"execution-events","parts":[{"mediaType":"application/json","data":{"type":"model_output_thinking","step_id":"step-1","content":"I'll compare this week's sales with last week's."}}]},"append":false}}}

data: {"jsonrpc":"2.0","id":2,"result":{"artifactUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","artifact":{"artifactId":"execution-events","parts":[{"mediaType":"application/json","data":{"type":"tool","tool_name":"query_sales","step_id":"step-1","tool_call_id":"call-1","content":"Querying this week's sales data"}}]},"append":true}}}

data: {"jsonrpc":"2.0","id":2,"result":{"artifactUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","artifact":{"artifactId":"execution-events","parts":[{"mediaType":"application/json","data":{"type":"tool_result","tool_name":"query_sales","step_id":"step-1","tool_call_id":"call-1","content":"Sales data retrieved"}}]},"append":true}}}

data: {"jsonrpc":"2.0","id":2,"result":{"artifactUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","artifact":{"artifactId":"answer","parts":[{"text":"Sales"}]},"append":false}}}

data: {"jsonrpc":"2.0","id":2,"result":{"artifactUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","artifact":{"artifactId":"answer","parts":[{"text":" rose"}]},"append":true}}}

data: {"jsonrpc":"2.0","id":2,"result":{"artifactUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","artifact":{"artifactId":"answer","parts":[{"text":" 8% from last week."}]},"append":true}}}

data: {"jsonrpc":"2.0","id":2,"result":{"statusUpdate":{"taskId":"task_ef59a8d9393c46d99ce119a724389006","contextId":"sales-demo","status":{"state":"TASK_STATE_COMPLETED","timestamp":"2026-12-10T06:31:00Z"}}}}
```

##### Get a task · `GetTask`

```bash
curl 'https://nexent.example.com/api/nb/a2a/YOUR_ENDPOINT_ID/v1' \
  -H 'Authorization: Bearer YOUR_API_KEY' \
  -H 'A2A-Version: 1.0' \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":3,"method":"GetTask","params":{"id":"task_ef59a8d9393c46d99ce119a724389006"}}'
```

The task object is directly under `result`. `params.id` identifies the task to retrieve. The top-level `id` identifies this JSON-RPC request.

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "result": {
    "id": "task_ef59a8d9393c46d99ce119a724389006",
    "contextId": "sales-demo",
    "status": {
      "state": "TASK_STATE_COMPLETED",
      "timestamp": "2026-12-10T06:31:00Z"
    },
    "artifacts": [
      {"artifactId": "answer", "parts": [{"text": "Sales rose 8% from last week."}]}
    ]
  }
}
```
