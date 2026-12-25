# Quick Setup

::: warning Legacy Setup Flow: Consolidation Pending
This page remains available at its existing URL but is no longer a separate guide module. The homepage Quick Setup shortcut currently opens agent configuration; see [Agent Configuration](./agent-configuration). The former three-step wizard and screenshots below need review. Knowledge bases and memory are optional, depending on the task.
:::

Quick Setup provides a guided path that walks you through the recommended setup order. Follow the three steps—model management, knowledge bases, and agent development—to get the platform ready fast.

## 📋 Configuration Flow

Quick Setup is organized in the following order:

### Step 1: Model Management

Configure basic app information and connect AI models:

- **App configuration:** Set the icon, name, and description.
- **Model configuration:** Add large language models, embedding models, and vision-language models.

Learn more: [Model Management](./model-configuration.md)

### Step 2: Knowledge Base

Create knowledge bases and upload documents:

- **Create a knowledge base:** Give agents a place to search.
- **Upload files:** Support for multiple file formats.
- **Generate summaries:** Create concise knowledge-base descriptions.

Learn more: [Knowledge Base](./knowledge-configuration.md)

### Step 3: Agent Development

Create and configure agents:

- **Create an agent:** Start from scratch or import an existing configuration.
- **Configure capabilities:** Add collaborative agents and tools.
- **Describe logic:** Tell Nexent how the agent should work.

Publish agent:

- **Publish agent:** Published agents are visible to the selected user groups and appear in the Start Chat selection box. To share an agent in the resource repository, submit a listing request and pass review.
- **Version management:** Track iteration history of agents, support viewing, rolling back to historical versions, and creating new versions.

Learn more: [Agent Development](./agent-configuration.md)

## 🎯 Tips

1. **Follow the order:** Completing each step in sequence guarantees every dependency is ready.
2. **Save progress:** Click save after finishing each step.
3. **Enable knowledge search:** Add the `knowledge_base_search` tool when you want agents to use local knowledge.
4. **Test early:** After setup, run a few conversations on the chat page to confirm everything works.

## 🚀 Next Steps

After finishing Quick Setup:

1. Visit **[Agent Configuration](./agent-configuration.md)** to review and manage agents.
2. Use **[Start Chat](./start-chat)** to talk to your agents.
3. Configure **[Memory Management](./memory-configuration.md)** to give agents persistent memory.

Need help? Check the **[FAQ](../quick-start/faq.md)** or open a thread in [GitHub Discussions](https://github.com/ModelEngine-Group/nexent/discussions).