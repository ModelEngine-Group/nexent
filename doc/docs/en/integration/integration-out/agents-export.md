# Agent Export

Nexent supports exporting complete Agent configuration in JSON or ZIP format for cross-environment migration, backup, and batch distribution. This document introduces Agent export formats, processes, and import methods.

## Overview

| Method | Description | Use Case |
|--------|-------------|----------|
| **Export configuration** | Export Agent configuration as a JSON or ZIP file (format is decided automatically based on whether skills are included) | Migrate to other Nexent deployments, backup |
| **Import configuration** | Import Agent from JSON/ZIP file | Reuse existing configuration, cross-environment migration |

## Export Agent Configuration

### Steps

1. Open the **Agent Development** page and locate the target Agent in the agent list
2. Open the Agent's action menu and click "Export"
3. The system decides the format automatically based on whether the Agent has skills, and downloads the file:
   - **JSON**: Agents without skills export as a single JSON configuration file
   - **ZIP**: Agents with skills export the configuration file plus all skill packages
4. The exported file downloads automatically (named after the Agent)

> Built-in system Agents cannot be exported.

<!-- TODO(image): screenshot the "Export" entry in the Agent action menu on the Agent Development page; save as doc/docs/en/integration/assets/agent-export-menu.png -->

### Exported File Description

#### JSON Format

The JSON uses the `ExportAndImportDataFormat` structure (excerpt below):

```json
{
  "agent_id": 42,
  "agent_info": {
    "42": {
      "agent_id": 42,
      "name": "data-analyst",
      "display_name": "Data Analyst",
      "description": "Professional data analysis Agent",
      "max_steps": 20,
      "prompt": "You are a professional data analysis assistant...",
      "enabled": true,
      "tools": [
        {
          "class_name": "KnowledgeBaseSearchTool",
          "name": "knowledge_base_search",
          "source": "local",
          "params": {"top_k": 5}
        },
        {
          "class_name": "MCPTool",
          "name": "github-tools",
          "source": "mcp",
          "usage": "github-tools",
          "params": {}
        }
      ],
      "managed_agents": [43],
      "model_ids": [1],
      "model_names": ["gpt-4"],
      "skill_names": ["csv-analyzer"]
    }
  },
  "mcp_info": [
    {"mcp_server_name": "github-tools", "mcp_url": "https://mcp.example.com/sse"}
  ]
}
```

- `agent_info` is keyed by Agent ID and contains the configuration, prompt, tools, sub-agents (`managed_agents`), models, and skill names (`skill_names`)
- Knowledge base metadata is stripped at export time; retrieval scope is determined by the importer's permissions

#### ZIP Format

Contains the `agent.json` configuration file and all skill packages (each skill is an independent ZIP):

```
data-analyst.zip
├── agent.json                 # Agent configuration (ExportAndImportDataFormat structure)
└── skills/
    ├── csv-analyzer.zip       # Skill package (SKILL.md, configuration, and scripts)
    └── report-generator.zip
```

### Use Cases

- **Cross-environment migration**: From dev environment to production
- **Backup and recovery**: Regular export as configuration backup
- **Batch distribution**: Distribute mature Agents to other tenants

## Import Agent Configuration

### Steps

1. Navigate to the **Agent Repository** (Agent Space) page
2. Click the "Import" button
3. Select a JSON or ZIP file in the dialog; the system runs an import precheck
4. Review the imported Agent preview and dependency handling options
5. Confirm to complete the import

<!-- TODO(image): screenshot the Agent Repository "Import" wizard (file selection, precheck result, preview and dependency handling options); save as doc/docs/en/integration/assets/agent-import-wizard.png -->

### Dependency Handling

The system checks Agent dependency configuration during import:

| Dependency Type | Handling Method |
|----------------|-----------------|
| **Model** | Check if enabled; if not, configure first |
| **Knowledge base** | Inherit importer permissions; retrieval scope limited by importer permissions |
| **MCP services** | Check if configured; if not, add manually |
| **Skills** | Skill packages in the ZIP are imported automatically; on skill name conflicts, the import wizard offers "Rename" or "Use existing skill" |
| **Collaborator Agents** | Check if exists; configure manually |

### Notes

- **Name conflicts**: If importing an Agent with the same name, the system prompts to modify
- **Knowledge base permissions**: Import does not inherit the original author's knowledge base permissions
- **Variable name uniqueness**: Check and ensure variable names don't conflict
- **Import result**: After a successful import, the response returns the new Agent ID and the ID mapping of internal sub-agents, so you can verify references are complete

### Two Import Methods

| Method | Description | Use Case |
|--------|-------------|----------|
| **Direct import** | Keep duplicate names; manually modify after import | Quick import with manual follow-up |
| **Regenerate** | Call LLM to rename Agent | Many name conflicts; want automatic handling |

## FAQ

### Q: Exported Agent cannot be used in new environment

1. Check if dependency configuration is complete
2. Confirm models, knowledge bases and other resources are enabled
3. Verify MCP services and Skills are configured correctly

### Q: Knowledge base retrieval results differ from original author after import

Import does not inherit the original author's knowledge base permissions; retrieval scope is limited by importer permissions. This is by design. Ensure the importer has sufficient knowledge base access permissions in the target environment.

### Q: How to choose between JSON and ZIP format?

The format is decided automatically by the system: Agents without skills export as JSON; Agents with skills export as ZIP (containing the configuration and all skill packages). No manual choice is needed — if you specifically need JSON, remove the skills first and then export.

## Related Resources

- [Agent Publishing](./agents-publish) — Publish Agent as an externally callable service
- [Agent Integration](../integration-in/agents) — Integrate third-party Agents via A2A protocol
- [Agent Configuration](../../user-guide/agent-development/agent-configuration) — Agent configuration details
