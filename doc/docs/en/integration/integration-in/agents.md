# Agent Integration

Nexent supports integrating third-party Agents via the **A2A (Agent-to-Agent) protocol**, enabling cross-platform multi-Agent collaboration. Through the A2A protocol, you can discover and use Agents developed on other platforms, incorporating them as collaborator Agents into your workflows.

## What is the A2A Protocol?

A2A (Agent-to-Agent) is an open protocol designed to enable interoperability between AI Agents from different platforms and technology stacks. Through the A2A protocol:

- **Standardized communication**: Unified Agent discovery and invocation mechanisms
- **Capability abstraction**: Agents can declare their capabilities without understanding each other's implementation details
- **Cross-platform collaboration**: Agents from different vendors can seamlessly collaborate

### A2A Protocol Core Concepts

| Concept | Description |
|---------|-------------|
| **Agent Card** | Metadata description file of an Agent, containing name, description, endpoint, capabilities, etc. |
| **Task** | Task entity representing a single Agent invocation |
| **Message** | Messages, supporting both synchronous and streaming modes |
| **Skill** | List of specific capabilities provided by an Agent |

## Discovering External A2A Agents

Nexent supports two methods for discovering external A2A Agents:

| Discovery Method | Use Case | Prerequisites |
|-----------------|----------|---------------|
| **URL Discovery** | When the Agent Card address is known | Agent Card URL is accessible |
| **Nacos Discovery** | Batch discover Agents registered in Nacos | Nacos service is running |

## Method 1: URL Discovery

When you know the target Agent's Agent Card address, you can use URL discovery.

### Agent Card Example

An Agent Card conforming to A2A 1.0 specification (the endpoint address is read from `supportedInterfaces` first):

```json
{
  "name": "data-analysis-agent",
  "description": "Professional data analysis assistant that can perform statistical analysis, generate charts, and interpret data trends",
  "url": "https://agent.example.com/nb/a2a/agent-123",
  "version": "1.0.0",
  "capabilities": {
    "streaming": true,
    "pushNotifications": false
  },
  "skills": [
    {
      "id": "statistical-analysis",
      "name": "Statistical Analysis",
      "description": "Perform descriptive and inferential statistics"
    },
    {
      "id": "chart-generation",
      "name": "Chart Generation",
      "description": "Generate various types of charts based on data"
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

> Backward compatibility: without `supportedInterfaces`, the system tries `endpoints` (preferring `http-streaming`/`http-polling`), then `provider.url`, then the top-level `url` field.

### Steps

1. Open the "Collaborator Agents" configuration on the **Agent Development** page
2. Click "Integrate Third-Party Agent" (or the "A2A Discovery" button) to open the "A2A Agent Discovery" dialog
3. Select the "URL Discovery" tab
4. Fill in the Agent Card URL, e.g.: `https://example.com/.well-known/agent-card.json`
5. If the target service uses a self-signed or internal-CA HTTPS certificate, uncheck "Verify SSL Certificate" (enabled by default; applies to discovery, refresh, and invocation)
6. If authentication is needed, fill in custom request headers (JSON format):

```json
{"Authorization": "Bearer <token>"}
```

7. Click the "A2A Discovery" button
8. After the system retrieves the Agent information, it is saved automatically to the "Discovered List" and the Agent details are displayed
9. In the "Discovered List", perform actions on the Agent such as "Add as Sub-Agent"

<!-- TODO(image): screenshot the "URL Discovery" tab of the "A2A Agent Discovery" dialog (Agent Card URL, Verify SSL Certificate, custom request headers); save as doc/docs/en/integration/assets/a2a-discovery-url-tab.png -->

### Notes

- Custom request headers are only used for fetching and refreshing Agent Cards, not for subsequent calls
- When rediscovering the same URL, leaving it empty will keep existing configuration, filling `{}` will clear it
- External Agent names cannot contain whitespace characters

## Method 2: Nacos Discovery

If the target Agent is registered in the Nacos service discovery platform, you can use Nacos discovery for batch integration.

### Steps

1. Open the "Collaborator Agents" configuration on the **Agent Development** page
2. Open the "A2A Agent Discovery" dialog ("Integrate Third-Party Agent" / "A2A Discovery" button)
3. Select the "Nacos Discovery" tab
4. For first-time use, configure Nacos connection info:

| Config Item | Description | Example |
|-------------|-------------|---------|
| **Config Name** | Name of this Nacos configuration | `prod-nacos` |
| **Nacos Address** | Nacos service address | `http://127.0.0.1:8848` |
| **Namespace** | Nacos namespace (default `public`) | `dev` |
| **Username/Password** | Nacos access credentials (optional) | `nacos` / `nacos` |

5. Click "Test Connection" to verify connectivity, then click "Save and Use"
6. Fill in the Agent service names to scan (multiple supported)
7. Click "Scan", and the system retrieves matching Agents from the Nacos A2A registry
8. Select the needed Agents and confirm to add them to the "Discovered List"

> The system always uses the Nacos default group `DEFAULT_GROUP`. Multiple Nacos configurations can be saved, and existing ones can be edited, deleted, and connection-tested.

<!-- TODO(image): screenshot the "Nacos Discovery" tab (config name, Nacos address, namespace, credentials, Save and Use / Test Connection buttons); save as doc/docs/en/integration/assets/a2a-discovery-nacos-tab.png -->

### Prerequisites

- Nacos service is running normally
- Target Agent is registered in the Nacos A2A registry (Nacos v3 admin API `/nacos/v3/admin/ai/a2a`) with the Agent service address in its registration
- The system automatically probes the Agent Card at well-known paths (`agent-card.json` / `agent.json`)

## Managing Discovered External Agents

In the "Discovered List", each external Agent supports the following operations:

| Operation | Description |
|-----------|-------------|
| **Refresh** | Re-fetch the latest Agent Card |
| **Protocol Settings** | Choose the call protocol: JSON-RPC (default) or HTTP + JSON |
| **Agent Authentication** | Fill in credentials according to the Agent Card's `securitySchemes`; credentials are injected into every subsequent call (except discovery and refresh) |
| **Chat** | Open a chat window to interact with the Agent in real time (doubles as a connectivity and functional test) |
| **Add as Sub-Agent** | Add the Agent to the current Agent's collaborator list |
| **Delete** | Remove the Agent from the discovered list |

Click an Agent card to view complete information: name, description, version, URL endpoint, capability list (Skills), and call protocol support. The list also shows each Agent's availability status (available/unavailable), helping you spot service issues before invocation.

<!-- TODO(image): screenshot the "Discovered List" with Agent operations (Refresh / Protocol Settings / Agent Authentication / Chat / Add as Sub-Agent / Delete); save as doc/docs/en/integration/assets/a2a-discovered-list-actions.png -->

### Supported Authentication Methods

The `securitySchemes` declared by an Agent Card support the following types; fill in the corresponding credentials under "Agent Authentication":

- HTTP authentication (`httpAuthSecurityScheme`): Bearer Token, Basic Auth, etc. (`bearerFormat: JWT` is treated as Bearer)
- API Key (`apiKeySecurityScheme`): can be placed in Header / Query / Cookie

## Setting External Agent as Collaborator

After discovering and configuring external Agents, you can set them as collaborators for the current Agent.

### Steps

1. On the **Agent Development** page, enter the "Collaborator Agents" configuration
2. Switch to the "External Agents" tab and select the target external Agent from the list
3. The Agent appears in the "Selected Collaborator Agents" list
4. Save Agent configuration

Selected external Agents are exposed to the main Agent as callable tools (distinguished by invocation name); the main Agent decides when to call them during task execution.

### Collaboration Call Example

When the main Agent needs to execute a specific task, it can call collaborator Agents:

```
User: Help me analyze this sales data and generate a weekly report

After the main Agent analyzes the task, it decides:
- Call "Data Analysis Agent" to perform statistical calculations
- Call "Chart Generation Agent" to generate visualization charts
- Synthesize results to generate the final report
```

## Example: Integrating DataAgent A2A Agent

[DataAgent](https://gitcode.com/datagallery/dataagent) is an Agent platform supporting A2A protocol. Here are the integration steps:

### 1. Deploy DataAgent

Refer to DataAgent documentation to start in A2A service mode.

> If DataAgent's Agent Card declares `securitySchemes`, configure credentials via "Agent Authentication" after adding; if authentication is not enabled at startup, no extra configuration is needed.

### 2. Get Agent Card Address

After DataAgent starts in A2A mode, its Agent Card address is:
```
http://<IP>:9999/.well-known/agent-card.json
```

### 3. Add in Nexent

1. Select "URL Discovery"
2. Fill in URL: `http://<IP>:9999/.well-known/agent-card.json`
3. Click "Discover"
4. After successful addition, configure call protocol as HTTP + JSON

### 4. Test and Use

After successful addition, you can test Agent responses, confirm normal operation, and then set it as a collaborator for use.

## FAQ

### Q: What to do if Agent discovery fails?

1. Confirm the Agent Card URL is accessible
2. Check network connectivity and firewall configuration
3. Verify the Agent service is running normally
4. Confirm authentication info is correct

### Q: How to choose the call protocol?

- **JSON-RPC**: The system default, aligned with the standard A2A invocation style
- **HTTP + JSON**: Choose when the Agent side explicitly requires REST-style calls

### Q: How to develop an A2A-compliant Agent?

See the [A2A Protocol Specification](https://a2a-protocol.org/), or refer to Nexent's implementation.

## Related Resources

- [Add External A2A Agent](../../user-guide/agent-development/a2a-external) — Detailed instructions for adding external A2A Agent
- [A2A Protocol Specification](https://a2a-protocol.org/) — Official protocol documentation
