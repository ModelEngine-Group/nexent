# Agent Repository

Open **Resource Space → Agents** to create an agent from a shared template. To use a published agent directly, open [Agent Chat](../start-chat).

## Find a template

1. Choose **All**, **Created by me**, or **Others**. Search by name, description, or tag, or use **Filter by tags**.
2. Open a card to check the agent's role, model, tools, and related resources. Check that the template fits the task and that you have access to its dependencies.

![Select the Agents tab in the resource repository](../assets/resource-repository/repository-tabs.png)

Can't find an agent you just created? Only listed templates appear here. Open [Agent Configuration](../agent-configuration) to edit your new draft, debug the agent, or publish a version.

## Create an agent from a template

In **Cards** view, click **Create from template** in the upper-right corner of the template card. In **List** view, click the template name to open its details, then click **Create from template**.

![Create from template on the agent card](../assets/resource-repository/template-entry.png)

Check the required resources in the panel on the right. Expand any pending items to see what needs attention, then click **Refresh** after resolving them. Click **Create from template** at the bottom to confirm.

![Review the required tools in the side panel and confirm creation](../assets/resource-repository/template-drawer.png)

| Issue | Action |
| --- | --- |
| Unavailable model, knowledge base, MCP service, or tool | Check that the resource is connected and your account can use it. |
| Duplicate skill name | Install the template skill under the suggested new name, or use the existing local skill if it performs the same task. |
| Knowledge base name conflict in an official template | Choose **Reuse existing knowledge base** or **Create a new knowledge base** for each conflict. Check the contents and permissions before reusing a knowledge base. |
| Model selection required for an official template | Select a language model. If creating a knowledge base, also select an embedding model. If none is available, see [Model Configuration](../model-configuration). |

Some warnings allow you to continue, but the affected capabilities may fail. After creation, open the new agent in **Agent Configuration**, check its resources, and [debug and publish it](../agent-configuration#debug-and-publish). Test a question that requires the relevant tool or knowledge base. Expand the execution details to see which resources the agent used.

## Share an agent as a template

1. Publish the version you want to share in **Agent Configuration**. Publishing lets authorized users chat with the agent. Listing lets others create agents from its configuration.
2. Open the **…** menu on the agent card and select **Apply to list**.

   ![Open the agent card menu in Agent Configuration and choose Apply to list](../assets/resource-repository/apply-listing.png)

3. Upload an agent icon, add optional tags and a listing note, and submit the request.
4. Find the agent by name in the [Review center](../resource-management#repository-review). Once approved, members with access can create agents from the template.

Users with delisting permission can take down a template. Members can no longer create agents from a delisted template. The platform manages official templates.

If colleagues only need to chat with the existing agent, check its access settings and publication status in **Agent Configuration**. To let them retrieve content from a private knowledge base, [grant knowledge base access](../knowledge-configuration#set-access-permissions) separately.
