# MCP Service Integration

MCP (Model Context Protocol) is the standard communication protocol for AI tools. Nexent platform supports integrating tool services conforming to MCP specifications, greatly extending the capabilities of your Agents.

## Integration Methods Overview

Nexent supports multiple MCP service integration methods:

| Method | Use Case | Prerequisites |
|--------|----------|---------------|
| **Remote URL** | Independently deployed MCP services (SSE / Streamable HTTP) | Service URL is accessible |
| **Container** | MCP services running in containers | Docker environment or image |
| **API-to-MCP** | Convert REST API to MCP tools | OpenAPI specification document |
| **Upload MCP Image** | MCP services already packaged as a Docker image (.tar file) | Admin enables the "Upload Image" feature |

## Method 1: Remote URL Integration

Suitable for independently deployed MCP services, such as MCP services provided by ModelScope.

### Steps

Open **Resource Space → MCP → Mine → Add MCP Service**, choose **Add MCP Server**, and fill in the following fields.

| Config Item | Description | Example |
|-------------|-------------|---------|
| **MCP Name** | Display name for the MCP service | `modelscope-github` |
| **Description** | Optional service description | `GitHub repository management tools` |
| **Service URL** | MCP service endpoint address (SSE or Streamable HTTP) | `https://api.modelscope.cn/mcp/sse` |
| **Custom Headers** | Additional HTTP headers (JSON format) | `{"X-API-Key": "xxx"}` |
| **Bearer Token** | Authentication token (optional) | `Bearer xxx` |
| **Verify SSL certificate** | HTTPS certificate verification toggle for the remote service, enabled by default | Checked / unchecked |

Click **Test connection**. If the test fails, [check the message and troubleshoot the connection](../../user-guide/resource-repository/mcp-repository#connection-errors). Once connected, click **Next** if prompted, select the user groups that need access, and confirm. If you see **Save and Add**, click it to save directly.

![Choose Add MCP Server and test the connection](../../user-guide/assets/resource-repository/mcp-add.png)

::: details Compare three connection test results

These examples use a local test service. Enter your own MCP endpoint in **Service URL**.

**Incorrect path**. A URL ending in `/mcp` can still point to the wrong endpoint. Check the entire path.

![A protocol or path mismatch appears when the MCP endpoint is missing](../assets/mcp-connection-path.png)

**Connection timeout**. The service did not respond in time. Check network connectivity and service load.

![A timeout message appears when the service takes too long to respond](../assets/mcp-connection-timeout.png)

**Successful connection**. After correcting the settings, click **Test connection** again and look for **Connection successful**.

![The corrected service URL produces a successful connection message](../assets/mcp-connection-success.png)
:::

After adding the service, click **Health Check** on its card in **Mine** to check whether Nexent can retrieve the tool list.

### SSL Certificate Verification

If the remote MCP service uses an HTTPS certificate signed by a self-signed or internal CA, uncheck "Verify SSL Certificate". This option is enabled by default and applies to service discovery, health checks, and Agent runtime invocation; it can be changed later in the service detail/edit dialog.

### Example: Integrate ModelScope GitHub MCP

ModelScope provides rich MCP services. Here's how to integrate the GitHub MCP:

1. Visit [ModelScope MCP Market](https://modelscope.cn/mcp) to find GitHub MCP
2. Get the service SSE endpoint address
3. Fill in configuration in Nexent:

```json
{
  "name": "modelscope-github",
  "url": "https://api.modelscope.cn/mcp/servers/github",
  "headers": {}
}
```

4. After passing the test, you can use it

## Method 2: Container Integration

Suitable for MCP services running as Docker containers, such as services deployed via npx.

### Steps

1. Navigate to **MCP Repository** → **My MCP** page
2. Click "Add MCP Service"
3. In the dialog, switch to the "Add Containerized MCP Service" tab
4. Fill in container configuration JSON:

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

5. Fill in container port number
6. Click "Save", and the system will automatically start the container and configure it

### Port Explanation

Port behavior is determined automatically by how Nexent itself is deployed:

- **Docker/Kubernetes deployment**: The container port is a unified default port, allocated and locked automatically by the system
- **Local deployment**: The port is set by the user; click "Suggested Port" to get an available port in one click, and the system automatically detects port usage

## Method 3: API-to-MCP

This is a powerful feature provided by Nexent that can quickly convert existing REST APIs into MCP tools without writing MCP Server code.

### Use Cases

- Enterprise already has REST API interfaces and wants to quickly give Agents the ability to call them
- Third-party services provide HTTP APIs but have no MCP adapter
- Rapid prototyping that needs to quickly expose API capabilities to Agents

### Steps

These steps apply to the [MCP Repository](../../user-guide/resource-repository/mcp-repository). You can also import an API from **MCP Configuration** on the **Agent Development** page.

1. Open **MCP → Mine → Add MCP Service** and select **Add via API**.
2. Enter the following settings.

| Config Item | Description | Example |
|-------------|-------------|---------|
| **MCP Name** | Display name for MCP service | `company-crm-api` |
| **Server URL** | Base address of the API service | `https://api.example.com` |
| **JSON Configuration** | OpenAPI 3.x specification in JSON | (Paste JSON) |
| **Custom Headers** | HTTP headers attached when calling the API (JSON format) | `{"Authorization": "Bearer xxx"}` |

3. Click **Save and Add**. If you see **Next**, click it, select the user groups, and click **Confirm**. After registration, find the new service in **Mine**.

### OpenAPI Specification Support

The conversion feature supports the following OpenAPI 3.x features:

- HTTP methods: GET/POST/PUT/DELETE
- Path, Query, and Header parameters
- Request Body (JSON format)
- Authentication: provided via "Custom Headers" (e.g. `Authorization: Bearer ...`, `X-API-Key: ...`)

### Example: Convert Internal Ticket System to MCP

Suppose you have a ticket system with the following OpenAPI definition:

```json
{
  "openapi": "3.0.0",
  "info": {"title": "Ticket System", "version": "1.0.0"},
  "paths": {
    "/tickets": {
      "get": {
        "operationId": "list_tickets",
        "summary": "Get ticket list",
        "parameters": [
          {"name": "status", "in": "query", "schema": {"type": "string"}}
        ],
        "responses": {"200": {"description": "Ticket list"}}
      },
      "post": {
        "operationId": "create_ticket",
        "summary": "Create ticket",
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
        },
        "responses": {"201": {"description": "Ticket created"}}
      }
    }
  }
}
```

After conversion to MCP, Agents can call these interfaces through natural language, such as "Query all pending tickets".

## Method 4: Upload MCP Image

If a third party provides a packaged Docker image (.tar file), you can upload the image directly to deploy it as an MCP service:

1. In the "Add MCP Service" dialog, switch to the "Upload MCP Image" tab
2. Upload the `.tar` image file and fill in the port number
3. After submission, the system automatically creates the container and registers the service

> This feature is disabled by default; an administrator must enable "Upload Image" (`ENABLE_UPLOAD_IMAGE`) in the deployment configuration. For Kubernetes deployments, the image must be published to a cluster-accessible registry in advance, and the digest-to-reference mapping registered in `.env`. See [MCP Repository](../../user-guide/resource-repository/mcp-repository) for details.

## Managing Integrated MCP Services

### Viewing Service Status

Each service card displays the following status:

| Status | Description |
|--------|-------------|
| **Enabled** | Whether the service is enabled; disabled tools won't appear in Agent tool selection |
| **Under Review** | Application pending admin review |
| **Published** | Shared in repository with same tenant |
| **Rejected** | Publication application not approved |

> The status label shown in the UI for rejected applications is "Rejected" (已驳回).

### Common Operations

- **Edit**: Modify service configuration
- **Health Check**: Test service connection status
- **Apply to Publish**: Share service with same tenant members
- **Delete**: Remove service (container services will clean up containers simultaneously)

## Using MCP Tools in Agents

### Assigning to Agents

1. Navigate to **Agent Development** page
2. In "Select Agent's Tools", switch to **MCP** tab
3. Find the added MCP service and expand to view tool list
4. Select needed tools and configure necessary parameters
5. Save Agent configuration

### Tool Testing

When assigning tools, you can click the "Test" button on the tool card to verify functionality:

1. Fill in test parameters
2. Click "Execute Test"
3. View returned results

## Best Practices

### Security Recommendations

1. **Protect authentication info**: Use the platform's key management feature, avoid storing Tokens in plain text in configuration
2. **Principle of least privilege**: Only apply for minimum permissions required by the service
3. **Regular rotation**: Regularly change API Keys and other authentication info

### Performance Recommendations

1. **Service availability**: Ensure MCP services are stable and reliable to avoid slowing down Agent responses
2. **Timeout settings**: Set reasonable timeout for time-consuming operations
3. **Error handling**: Use tool testing to discover and handle issues in advance

### Maintenance Recommendations

1. **Version management**: Follow MCP service updates and upgrade to stable versions in a timely manner
2. **Log monitoring**: Monitor service call logs and handle anomalies promptly
3. **Dependency management**: Record service dependencies for troubleshooting

## FAQ

### Q: What to do if MCP service connection fails?

For an address or path error, compare the full URL with the endpoint from the service provider. For a timeout, check the network and whether the service is responding. See [Troubleshoot an MCP connection](../../user-guide/resource-repository/mcp-repository#connection-errors) for other messages and how to retry.

### Q: How do I configure authentication for API-to-MCP?

Pass authentication information via "Custom Headers", for example:

```json
{"Authorization": "Bearer xxx"}
```

When using an API Key header:

```json
{"X-API-Key": "xxx"}
```

### Q: How to develop my own MCP service?

See [MCP Tool Development](../../backend/tools/mcp) documentation.

## Related Resources

- [MCP Repository](../../user-guide/resource-repository/mcp-repository) — Browse, install, and manage MCP services
- [Agent Configuration](../../user-guide/agent-configuration) — Use MCP tools in Agents
- [MCP Tool Development](../../backend/tools/mcp) — Develop custom MCP services
- [MCP Ecosystem](../../mcp-ecosystem/overview) — Learn more about MCP ecosystem
