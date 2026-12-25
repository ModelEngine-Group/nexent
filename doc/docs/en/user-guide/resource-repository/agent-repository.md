# Agents Tab

The **Agents** tab is the entry point in the resource repository (`/resource-space`) for browsing, reusing, and reviewing agents. You can browse agents listed by members of your tenant and **create from template** into your own agent list, view agent details, take down listed agents, and—when you hold the review permission—process listing requests in the Review Center.

> 💡 Since v2.6.1 the resource repository merges the former **Agent Repository**, **MCP Repository**, and **Skill Repository** into one page with four fixed tabs: **Agents / MCP / Skills / Review Center**. The **Agents** tab has only the repository view; there is no separate **My Agents** tab. Creating, editing, publishing agents and applying for listing all happen in **[Agent Configuration](../agent-configuration)**.

## 👥 Tabs and Permissions

Tabs in the resource repository are determined by permission points, not by role names:

| Capability | Required permission point | Notes |
|------------|---------------------------|-------|
| Open the resource repository | Menu access to `/resource-space` | Menus come from role configuration (built-in Admin, Developer, and Asset Owner have it by default) |
| See the **Agents** tab | `agent_market:view` (browse the repository) | With browse permission only, the tab shows the repository cards directly |
| See the **Review Center** tab | Any of `view` / `create` / `edit` / `audit` / `full_scope` on `agent_market`, `mcp_market`, or `skill_market` | Any market permission grants access to the Review Center |
| Approve or reject agent listing requests | `agent_market:audit` | Whether action buttons appear is decided by `allowed_actions` returned by the server |
| Take down a listed agent | `agent_market:full_scope`, or `agent_market:create` / `agent_market:edit` while being the publisher | See "Take-Down" below |

> Note: Among built-in roles, Admin holds every `agent_market` permission (including `audit` and `full_scope`); Developer holds `view` / `create` / `edit` / `delete` (**without** `audit` or `full_scope`); regular users hold only `agent_market:view` by default and have no resource repository menu. Custom roles follow the points actually selected.

The tab provides no create, import, or edit entries; use **[Agent Configuration](../agent-configuration)** for those.

---

## 📦 Repository

The **Agents** tab lists agents listed by the current tenant. Tenant members can browse them, view details, and **create from template** into their own agent list before editing.

> Agents listed in the same tenant must be created from template before editing; the copy belongs to the current user.

### Browse and Search

- Search by **agent name, description, or tags**; use **Filter by tag** for structured filtering against the tag library
- The top bar offers the **All / Created by me / Others** ownership filter (`ownership` parameter)
- Switch the layout between **cards / list** and adjust the page size
- The **Agents** tab has **no sort control** (only the Skill repository currently supports **Comprehensive / Recently published** sorting)
- Cards show icon, name, author, description, tags, tool count, main/sub-agent marker, reuse count, and listed version; list rows keep name, author, description, and actions only
- Badges such as "Official" are only rendered in legacy non-unified layouts; cards in the unified resource repository no longer render them separately (see "Official Agents" below)

### View Details

Click a card (or list row) to open the detail panel, which shows:

- **Basic information**: description, tags, author, listed version, listed time, update time, reuse count
- **Model**: models used by the agent (shows "Not recorded" when absent)
- **Related resources**: sub-agents, tools, skills, knowledge bases grouped with an expand control; "No related resources" when empty
- The footer provides **Create from template**; a **Take down** button also appears when you have the permission
- Details are read-only; to modify the agent, create from template first and edit it in Agent Configuration

### Create from Template

Click **Create from template** on a card. The system runs a dependency precheck and shows a **configuration checklist**:

1. Review the **configuration availability** percentage, plus available and pending counts
2. For abnormal items (model not activated, knowledge base not activated, MCP service not activated, Skill name conflict, tool unavailable, and so on), follow prompts such as **Activate**, or click **Refresh** to re-run the precheck; you may also continue if you accept the risk
3. Select the models for the new agent (language model and embedding model); if the tenant has no available embedding model, you are asked to configure one first
4. For duplicate knowledge bases choose **Reuse existing knowledge base** or **Create new knowledge base** for each conflict; for duplicate Skills choose **Install as new skill** (with an optional new name) or **Use local skill with the same name**
5. Click **Create from template**; the agent appears in your agent list and can be edited from **Mine**

Dependency types usually include: **Model**, **Knowledge Base**, **MCP Service**, **Skill**, and **Tool**.

### Take-Down

Repository cards (and the detail panel) expose **Take down**. After confirmation the agent is no longer visible to tenant members and can no longer be created from template. Visibility of the action follows these rules (`canTakeDownAgentListing` in the frontend):

- **Official agents can never be taken down** (the action is hidden whenever `is_official` is true)
- The actor's tenant matches the listing's publisher tenant (`publisher_tenant_id` equals the current user's tenant); super admins are not restricted by tenant
- And one of the following holds:
  - The actor holds `agent_market:full_scope` (the admin menu permission in the UI)
  - The actor holds `agent_market:create` or `agent_market:edit`, is the publisher (`is_publisher` is true), and the listing is currently listed (`shared`)

> The old "admin take-down" wording is no longer accurate: take-down is **isolated by tenant**. The creator (holding `agent_market:create/edit` and being the publisher) or a user with `agent_market:full_scope` can take an agent down; ordinary admins cannot take down other tenants' or official agents.

### Official Agents

Official agents are maintained by the platform and cover industry scenarios such as education, finance, government, human resources, legal, marketing, and healthcare (e.g., Intelligent Teaching Assistant, Financial Report Generation Assistant, Lung CT Diagnosis Assistant). They appear in the repository too, need no application, and are ready to **create from template**; official agents can only be maintained on the super-admin official resources page, and tenant admins cannot take them down.

---

## 🧑 My Agents and Listing Requests

The **Agents** tab in the resource repository has **no "Mine" view**. My agents, listing requests, and review progress are handled as follows:

- View and edit agents you can access in **[Agent Configuration](../agent-configuration)**
- In the "..." menu at the top-right of an agent card in the Agent Configuration list:
  - **Apply for listing**: shown only when the resource repository is accessible, the agent is not read-only, the published version number is greater than 0, and the latest request is not "Pending review". It opens the **Apply for listing** dialog where you fill in an icon, up to 5 tags, and a listing note before **Submit request**
  - **Review center**: shown when the agent has a listing record (`latest_review`); it opens the Review Center tab and focuses the matching request (`/resource-space?tab=review&reviewId=...`)
  - **Evaluate**: shown when a version is published and the `/evaluation` menu is available; it opens agent evaluation
  - **Usage and sharing**: shown when you can access the usage guide
- Review results (approved / rejected) arrive via **in-app notifications**; selecting a notification opens the matching request

### Apply for Listing

1. Open the "..." menu of the agent in the Agent Configuration list and choose **Apply for listing**
2. Upload an agent icon (no larger than 2 MB) or use the default icon
3. Optionally select up to 5 tags (each tag has a length limit) and fill in the listing note
4. Click **Submit request**; success shows "Listing request submitted"
5. An agent cannot be resubmitted while a request is "Pending review"; after rejection you can revise and resubmit (submitting again sets the request back to "Pending review")

### Check Request Status

Choose **Review center** in the "..." menu of Agent Configuration; the page opens the Review Center focused on that request, which lists its review status, submitted time, listing note, and review comments. Users with review permission can process it there; other users can only view requests they submitted.

---

## ✅ Review Center

The **Review Center** tab handles listing requests for agents, MCP services, and Skills. It is **not visible to admins only**:

- Visibility: any of `view`, `create`, `edit`, `audit`, `full_scope` on any market (`agent_market` / `mcp_market` / `skill_market`)
- Data scope: users without the matching `*_market:audit` or `*_market:full_scope` see only their own requests; super admins see MCP requests across tenants; other users are isolated by `tenant_id`
- Actions: the server returns executable actions in `allowed_actions`—currently `approve` / `reject` only when the request is "Pending review" and the actor holds `${resource_type}_market:audit`; the frontend renders only server-allowed actions

### List and Filters

- Columns: name (with version tag), type (Agent / MCP / Skill), review status (Pending review / Approved / Rejected), submitter, submitted time, listing note, actions
- Search by resource name and filter by **resource type** and **review status**
- **The tab no longer shows a pending-count badge**
- Rows not "Pending review" offer only **View details**; "Pending review" rows offer **Approve** and **Reject** when the actor has review permission

### Request Details

**View details** opens a dialog showing:

- Type, review status, submitter, submitted time, listed time, description, listing note, review comments
- Submission type (Initial listing / Version update)
- Agent: agent snapshot and configuration information (including sub-agents)
- MCP: shared fields, private fields (values not shown), and masked sensitive fields
- Skill: readme, file list and count (with "Showing the first N of M files" when over the preview limit), and preview restrictions for archived versions

### Review Actions

1. **Approve**: opens "Approve this request?" with the text "Approve "name" and list it in the repository?", plus an optional review comment (at most 1000 characters)
2. **Reject**: opens "Reject this request?" with the text "Reject "name"? The submitter can revise and resubmit after rejection.", plus an optional review comment
3. Success shows "Review completed"; the result is pushed to the submitter via in-app notification
4. If the request was already handled or changed when you submit, the page warns "The request has been updated or processed; refer to the latest content" or "Submission was not confirmed; latest status loaded, please confirm and retry", with a **View and confirm the latest request** action to reload

---

## 🚀 Next Steps

After browsing or reviewing agents in the Agents tab, you can:

1. Interact with agents in **[Agent Chat](../start-chat)**
2. Continue creating or iterating agents in **[Agent Configuration](../agent-configuration)** and submit listing requests
3. Configure **[Memory Configuration](../memory-configuration)** to improve agent memory

If you run into any issues, check the **[FAQ](../../quick-start/faq)** or ask in [GitHub Discussions](https://github.com/ModelEngine-Group/nexent/discussions).
