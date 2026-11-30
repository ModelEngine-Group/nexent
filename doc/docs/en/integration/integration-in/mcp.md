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

1. Navigate to **MCP Repository** → **My MCP** page
2. Click "Add MCP Service"
3. In the dialog, switch to the "Add MCP Server" tab
4. Fill in service configuration:

| Config Item | Description | Example |
|-------------|-------------|---------|
| **Service Name** | Display name for the MCP service | `modelscope-github` |
| **Service URL** | MCP service endpoint address (SSE or Streamable HTTP) | `https://api.modelscope.cn/mcp/sse` |
| **Authorization Token** | Authentication token (if needed) | `Bearer xxx` |
| **Custom Headers** | Additional HTTP headers (JSON format) | `{"X-API-Key": "xxx"}` |
| **Verify SSL Certificate** | HTTPS certificate verification toggle for the remote service, enabled by default | Checked / unchecked |

5. Click "Connectivity Test" to confirm the service is accessible
6. Click "Save" to complete the addition

<!-- TODO(image): screenshot the "Add MCP Server" tab of the "Add MCP Service" dialog, showing the full form including the "Verify SSL Certificate" checkbox; save as doc/docs/en/integration/assets/mcp-add-remote-form.png -->

> "Connectivity Test" performs a quick handshake validation before saving; after saving, you can run "Connectivity Test" again on the service card, which fully fetches the service's tool list. The form also supports a description and tags, and lets you add the service to a group with in-group permissions.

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

<!-- TODO(image): screenshot the "Add Containerized MCP Service" tab showing the container config JSON and port fields; save as doc/docs/en/integration/assets/mcp-add-container-form.png -->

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

There are two entry points: **MCP Repository** → **My MCP** → click "Add MCP Service" and switch to the "API to MCP" tab; or open "MCP Configuration" on the **Agent Development** page.

1. Select the "API to MCP" tab
2. Fill in configuration:

| Config Item | Description | Example |
|-------------|-------------|---------|
| **Service Name** | Display name for MCP service | `company-crm-api` |
| **OpenAPI JSON Config** | JSON content of OpenAPI 3.x specification | (Paste JSON) |
| **Service URL** | Base address of the API service | `https://api.example.com` |
| **Custom Headers** | HTTP headers attached when calling the API (JSON format) | `{"Authorization": "Bearer xxx"}` |

3. Click "Add" to complete conversion

<!-- TODO(image): screenshot the "API to MCP" tab form (service name, OpenAPI JSON config, service URL, custom headers); save as doc/docs/en/integration/assets/mcp-add-openapi-form.png -->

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
        "summary": "Get ticket list",
        "parameters": [
          {"name": "status", "in": "query", "schema": {"type": "string"}}
        ]
      },
      "post": {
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
        }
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

<!-- TODO(image): screenshot the "Upload MCP Image" tab (.tar upload and port fields); save as doc/docs/en/integration/assets/mcp-upload-image.png -->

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

<!-- TODO(image): screenshot a "My MCP" service card showing Enabled/Under Review/Published/Rejected status badges and common action buttons; save as doc/docs/en/integration/assets/mcp-service-card-status.png -->

### Common Operations

- **Edit**: Modify service configuration
- **Connectivity Test**: Test service connection status
- **Apply to Publish**: Share service with same tenant members
- **Delete**: Remove service (container services will clean up containers simultaneously)

## Using MCP Tools in Agents

### Assigning to Agents

1. Open the agent you want to edit and go to **Configuration**.
2. Under **Tools**, click **Add a tool** and switch to **MCP Service**.
3. Expand the connected service and select the tools you need.
4. Fill in the required parameters, confirm the selection, and check the agent's tool list. For details, see [Add MCP tools](../../user-guide/local-tools/index.md#configure-mcp-tools).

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

1. Check if the service URL is accessible
2. Confirm network connectivity and firewall configuration
3. Verify authentication info is correct
4. Check if the service is running normally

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
