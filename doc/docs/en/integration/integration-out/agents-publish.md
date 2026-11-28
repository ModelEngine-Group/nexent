# Agent Publishing

Nexent supports publishing Agent to external callable services. After publishing, external business systems can integrate with Agents through standardized methods. This document introduces two publishing methods:

| Publishing Method | Description | Use Case |
|-------------------|-------------|----------|
| **Normal Publishing** | Publish and call Agent via Northbound RESTful API | Deep integration with business systems, workflow automation |
| **A2A Publishing** | Publish as A2A 1.0 compliant Agent | Cross-platform Agent collaboration, external system calls via A2A protocol |

## Method 1: Normal Publishing (Northbound RESTful API)

Normal publishing means publishing Agent to the platform, allowing external business systems to communicate with the Agent through Nexent's Northbound RESTful API, supporting streaming responses, attachment uploads, and session management.

### Publish Steps

1. Navigate to **Agent Development** page, create or edit Agent
2. Complete Agent configuration and save
3. Click the "Publish" button
4. Confirm publishing (the Northbound RESTful API is open by default)
5. After publishing succeeds, the platform generates a new Agent version; before calling, generate an API key on the **Personal Info** page first (see below)

### Getting API Key

The API key is independent of publishing and is generated on the **Personal Info** page:

1. Log in to Nexent platform
2. Navigate to **Personal Info** page
3. Click **Generate API Key**
4. Copy the generated Access Key

### Call Example

```bash
curl -X POST "https://your-nexent-domain.com/api/nb/v1/chat/run" \
  -H "Authorization: Bearer your-access-key-here" \
  -H "Content-Type: application/json" \
  -d '{
    "agent_name": "general-assistant",
    "query": "Hello, please introduce yourself"
  }'
```

### API Capabilities Overview

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/nb/v1/chat/run` | POST | Start conversation (streaming response) |
| `/api/nb/v1/chat/stop/{conversation_id}` | GET | Stop conversation |
| `/api/nb/v1/chat/attachments/upload` | POST | Upload conversation attachments |
| `/api/nb/v1/conversations` | GET | List conversations |
| `/api/nb/v1/conversations/{conversation_id}` | GET | Get conversation history |
| `/api/nb/v1/generate_title` | POST | Generate conversation title |
| `/api/nb/v1/conversations/{conversation_id}/title` | PUT | Update conversation title |

> For complete API definitions, request/response examples, and error codes, see [Northbound API](./northbound-api).

### Local Development Notes

| Deployment | Path Prefix |
|------------|-------------|
| Docker deployment | Replace with `http://localhost:5013/api/nb/v1` |
| Kubernetes deployment | Replace with `http://localhost:30013/api/nb/v1` |
| Production | Replace with actual server domain name or public IP |

## Method 2: A2A Publishing

Expose a published Agent as an A2A service for external systems to discover and call via A2A 1.0 protocol.

### Publish Steps

1. Navigate to **Agent Development** page, create or edit Agent
2. Complete Agent configuration and save
3. Click the "Publish" button and complete the normal publish first
4. Enable "Publish as A2A Agent" in the A2A tab of the publish dialog
5. Once enabled, the system generates the A2A call information

<!-- TODO(image): screenshot the A2A tab of the publish dialog (the "Publish as A2A Agent" toggle); save as doc/docs/en/integration/assets/agent-publish-a2a-tab.png -->

### Getting Call Information

After successful publishing, the system displays A2A Agent call information:

| Info Item | Description |
|-----------|-------------|
| **Endpoint ID** | Unique identifier for A2A Agent |
| **Agent Card URL** | Agent discovery endpoint; external systems get Agent description via this address |
| **Protocol Version** | A2A protocol version, currently 1.0 |
| **REST Endpoint** | REST-style API endpoint |
| **JSON-RPC Endpoint** | JSON-RPC 2.0 protocol call endpoint |

<!-- TODO(image): screenshot the A2A call-info panel shown after publishing (Endpoint ID, Agent Card URL, protocol version, REST/JSON-RPC endpoints); save as doc/docs/en/integration/assets/a2a-call-info.png -->

### Call Examples

#### REST API

```bash
# Get Agent Card
GET /api/nb/a2a/{endpoint_id}/.well-known/agent-card.json

# Send synchronous message
POST /api/nb/a2a/{endpoint_id}/message:send
Content-Type: application/json

{
  "message": {
    "role": "user",
    "content": "Please help me analyze this sales data"
  }
}

# Send streaming message (SSE)
POST /api/nb/a2a/{endpoint_id}/message:stream
Content-Type: application/json

{
  "message": {
    "role": "user",
    "content": "Please help me analyze this sales data"
  }
}
```

#### JSON-RPC 2.0

```bash
POST /api/nb/a2a/{endpoint_id}/v1
Content-Type: application/json

{
  "jsonrpc": "2.0",
  "method": "SendMessage",
  "params": {
    "message": {
      "role": "user",
      "content": "Please help me analyze this sales data"
    }
  },
  "id": 1
}
```

### Local Development Notes

- **Docker deployment**: Replace path prefix `/api/nb/a2a` with `http://localhost:5013/api/nb/a2a`
- **Kubernetes deployment**: Replace path prefix `/api/nb/a2a` with `http://localhost:30013/api/nb/a2a`
- **Production**: Replace with actual server domain name or public IP address

## Authentication and Security

### Call Authentication

Both publishing methods require carrying authentication info in the request header:

```http
Authorization: Bearer {access_key}
```

The `access_key` is obtained through "Generate API Key" in **Personal Info** on the platform.

### Security Recommendations

1. **Protect API Key**: Don't hardcode in code; rotate regularly
2. **Limit access**: Only authorize trusted systems to access call endpoints
3. **Monitor logs**: Enable call log recording for auditing
4. **Data isolation**: Be careful not to send sensitive data to uncontrolled callers

## Version Management

### Publish Version

- Agents can publish multiple versions; each publish generates a new version
- Published versions cannot be modified, ensuring callers get consistent experience

### Version Update

1. Modify Agent configuration
2. Publish new version (select publishing method as needed)
3. External systems can get updates through the new Agent Card (A2A scenario)

### Agent Card Caching

- Agent Card information is cached (A2A scenario)
- Refresh interval is 1 hour
- If immediate update is needed, republish the Agent

## FAQ

### Q: Can normal publishing and A2A publishing be enabled simultaneously?

Yes. The Northbound RESTful API is open by default after publishing; enable "Publish as A2A Agent" in the A2A tab of the publish dialog to support both calling methods.

### Q: A2A call returns 401 error

Confirm the request header contains a valid `Authorization` field and `access_key` is correct.

### Q: How to update a published A2A Agent?

Republish the Agent version; updated information will be exposed through the refreshed Agent Card.

### Q: Where are the detailed Northbound API parameters?

See [Northbound API](./northbound-api) for complete API parameters, request/response examples, and error codes.

## Related Resources

- [Publish as A2A Agent](../../user-guide/agent-development/a2a-publish) — Full guide for publishing and calling A2A agents
- [Northbound API](./northbound-api) — Northbound RESTful API detailed reference
- [Agent Configuration](../../user-guide/agent-development/agent-configuration) — Agent configuration details
