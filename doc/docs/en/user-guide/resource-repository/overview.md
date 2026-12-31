# Find and share resources

Open **Resource Space** in the left navigation. If a colleague has already granted you access to a resource, look for it in **Agent Configuration**. Use the repository to create an agent from a listed template or install a separate copy of a shared resource.

| Goal | Where to start | Result |
| --- | --- | --- |
| Reuse an agent configuration | [Agents → Create from template](./agent-repository) | You get an agent you can configure and debug independently. To use an existing published agent, go to [Agent Chat](../start-chat). |
| Connect shared tools | [MCP → Repository](./mcp-repository) | After installation, open **Mine** to check that the service is enabled and connected. |
| Reuse a procedure | [Skills → Repository](./skill-repository#install-skill) | Find the installed copy in **Mine** and add it to an agent. |
| Track or review a request | [Review center](../resource-management#repository-review) | Find requests by name, resource type, or review status and check the details and outcome. |

## Find an existing resource

1. Choose a resource type. **Agents** shows listed templates. Under **MCP** or **Skills**, open **Repository** for listings or **Mine** for resources you can use or manage.
2. Search by name, description, or tag, or click **Filter by tags**. For agents and skills, choose **Created by me** or **Others**. For MCP, choose **Remote Link**, **Container**, or **API**.
3. Use the icons to the right of the search bar to switch between **List** and **Cards**. Click a card or the name in a row to see details. Hover over an action icon to see its name.

<figure style="position: relative; margin: 16px 0">
  <img src="../assets/resource-repository/resource-navigation.png" alt="Resource tabs, the Repository and Mine views for MCP, and the list and card controls" />
  <svg aria-hidden="true" viewBox="0 0 960 540" style="position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none" fill="none" stroke="#eb252c" stroke-width="1.7">
    <rect x="37" y="32" width="201" height="48" rx="3" />
    <rect x="916" y="81" width="36" height="22" rx="3" />
  </svg>
</figure>

If a resource is missing, clear the search and tag filters and select **All**. **Repository** and **Mine** require separate permissions. If you have access to only one view, it opens directly. Look for unlisted agent drafts in [Agent Configuration](../agent-configuration).

## Share access or offer a separate copy? {#share}

Suppose your team has configured a file generation service. Grant another group access if its members need to select the same service in their agents. Apply for listing if they need to install the service, supply their own connection details, and maintain it separately.

| Goal | Action | How to check |
| --- | --- | --- |
| Use the same MCP service or skill | Edit the resource under **Mine** and set group permissions. | A group member can look for the resource when adding tools or skills to an agent. |
| Offer a template or installable resource | Choose **Apply for listing** and track the request in **Review center**. | After approval, search the relevant repository by name. |
| Stop further distribution | Choose **Take down** if available. | Check that the listing is gone. Manage existing agents and installed skill copies separately. |

## Set access for MCP services and skills {#access}

During creation, click **Next** after configuring the resource. For an existing resource, [edit the MCP service](./mcp-repository#edit-access) or [edit the skill](./skill-repository#edit-access) to reach the group selection step. Available actions depend on your role and resource permissions.

- **Private** is suitable for testing. The creator and users who can manage all resources of this type can use it.
- **Selected groups** lets you choose **View** for groups that need to use the resource and **Edit** for groups that maintain its content or settings. Each member’s role also limits the actions they can take.
- **Everyone in this tenant** lets current and future tenant members view and use the resource without granting editing rights.

Under **Selected groups**, search for a group and set permissions per row, or check several groups and click **Set permissions in bulk**. In the example, two groups are selected. The child group `111` is unchecked and does not inherit access from its parent `21313`.

<figure style="position: relative; margin: 16px 0">
  <img src="../assets/resource-repository/mcp-access.png" alt="Two selected groups with a child group left unchecked and the bulk View and Edit options" />
  <svg aria-hidden="true" viewBox="0 0 960 540" style="position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none" fill="none" stroke="#eb252c" stroke-width="1.7">
    <rect x="415" y="78" width="199" height="16" rx="3" />
    <rect x="415" y="96" width="537" height="161" rx="3" />
  </svg>
</figure>

The header checkbox selects across pages. See [Grant access to groups](../users-and-permissions#grant-groups) for how a search affects selection and bulk changes.

**Selected groups** requires at least one group. To remove all group grants, choose **Private** and save. Reopen the resource to check the scope and each group’s permissions.
