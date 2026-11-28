# Agent 导出

Nexent 支持将 Agent 智能体的完整配置以 JSON 或 ZIP 文件的形式导出，便于跨环境迁移、备份与批量分发。本文档介绍 Agent 导出的格式、流程与导入方法。

## 📋 概述

| 方式 | 说明 | 适用场景 |
|------|------|----------|
| **导出配置** | 将 Agent 配置导出为 JSON 或 ZIP 文件（格式由系统按是否包含技能自动决定） | 迁移到其他 Nexent 部署、备份 |
| **导入配置** | 从 JSON/ZIP 文件导入 Agent | 复用现有配置、跨环境迁移 |

## 📤 导出 Agent 配置

### 操作步骤

1. 进入 **智能体开发** 页面，在智能体列表中找到目标 Agent
2. 打开 Agent 的操作菜单，点击「导出」
3. 系统根据 Agent 是否配置技能自动决定格式并下载：
   - **JSON**：未包含技能时导出单个 JSON 配置文件
   - **ZIP**：包含技能时导出配置文件与全部技能包
4. 导出的文件自动下载（以 Agent 名称命名）

> 系统内置 Agent 不支持导出。

<!-- TODO(image): 截图智能体开发页 Agent 操作菜单中的「导出」入口；保存为 doc/docs/zh/integration/assets/agent-export-menu.png -->

### 导出文件说明

#### JSON 格式

JSON 为 `ExportAndImportDataFormat` 结构（以下为节选）：

```json
{
  "agent_id": 42,
  "agent_info": {
    "42": {
      "agent_id": 42,
      "name": "data-analyst",
      "display_name": "数据分析助手",
      "description": "专业的数据分析智能体",
      "max_steps": 20,
      "prompt": "你是一个专业的数据分析助手……",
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

- `agent_info` 以 Agent ID 为键，包含配置、提示词、工具、子智能体（`managed_agents`）、模型与技能名称（`skill_names`）
- 知识库元数据在导出时会被剥离，检索范围由导入方的权限决定

#### ZIP 格式

包含 `agent.json` 配置文件和全部技能包（每个技能为一个独立的 ZIP）：

```
data-analyst.zip
├── agent.json                 # Agent 配置（ExportAndImportDataFormat 结构）
└── skills/
    ├── csv-analyzer.zip       # 技能包（SKILL.md、配置与脚本）
    └── report-generator.zip
```

### 使用场景

- **跨环境迁移**：从开发环境迁移到生产环境
- **备份恢复**：定期导出作为配置备份
- **批量分发**：将成熟的 Agent 分发给其他租户

## 📥 导入 Agent 配置

### 操作步骤

1. 进入 **Agent 仓库**（智能体空间）页面
2. 点击「导入」按钮
3. 在弹出的窗口中选择 JSON 或 ZIP 文件，系统进行导入预检
4. 展示导入的 Agent 预览与依赖处理选项
5. 确认后完成导入

<!-- TODO(image): 截图 Agent 仓库「导入」向导（文件选择、预检结果、预览与依赖处理选项）；保存为 doc/docs/zh/integration/assets/agent-import-wizard.png -->

### 依赖处理

导入时系统会检查 Agent 的依赖配置：

| 依赖类型 | 处理方式 |
|----------|----------|
| **模型** | 检查是否已开通，未开通需先配置 |
| **知识库** | 继承导入者权限，检索范围受限于导入者权限 |
| **MCP 服务** | 检查是否已配置，未配置需手动添加 |
| **Skill** | ZIP 中包含技能包时自动导入；技能名称冲突时可在导入向导中选择「重命名」或「使用已有技能」 |
| **协作 Agent** | 检查是否已存在，需手动配置 |

### 注意事项

- **名称冲突**：如导入同名 Agent，系统会提示修改
- **知识库权限**：导入不会继承原作者的知识库权限
- **变量名唯一性**：检查并确保变量名不冲突
- **导入结果**：导入成功后返回新 Agent ID 及内部子智能体的 ID 映射关系，便于核对引用是否完整

### 两种导入方式

| 方式 | 说明 | 适用场景 |
|------|------|----------|
| **直接导入** | 保留重复名称，导入后需手动修改 | 快速导入，后续手动处理 |
| **重新生成** | 调用 LLM 重命名 Agent | 名称冲突较多，希望自动处理 |

## ❓ 常见问题

### Q: 导出的 Agent 在新环境无法使用

1. 检查依赖配置是否完整
2. 确认模型、知识库等资源是否已开通
3. 验证 MCP 服务和 Skill 是否已正确配置

### Q: 导入时知识库检索结果与原作者不同

导入不会继承原作者的知识库权限，检索范围受限于导入者权限。这是设计如此，请确保导入者在目标环境有足够的知识库访问权限。

### Q: JSON 和 ZIP 格式如何选择？

导出格式由系统自动决定：未配置技能的 Agent 导出为 JSON；配置了技能的 Agent 导出为 ZIP（内含配置与全部技能包）。因此无需手动选择——如确需 JSON 格式，可先移除技能再导出。

## 🔗 相关资源

- [Agent 智能体发布](./agents-publish) — 将 Agent 发布为可外部调用的服务
- [Agent 接入](../integration-in/agents) — 通过 A2A 协议接入第三方 Agent
- [智能体配置](../../user-guide/agent-development/agent-configuration) — Agent 配置详解
