# MCP Tab

The **MCP** tab is the entry point in the resource repository (`/resource-space`) for browsing, managing, and reviewing MCP (Model Context Protocol) services. You can browse MCP services listed by members of your tenant and **install** them into your **Mine** view, manage services you can edit, submit listing requests, and—when you hold the review permission—process listing requests in the Review Center.

> 💡 Since v2.6.1 the resource repository merges the former **Agent Repository**, **MCP Repository**, and **Skill Repository** into one page with four fixed tabs: **Agents / MCP / Skills / Review Center**. The MCP and Skill tabs also provide a **Repository / Mine** view switch; there is no separate **My MCP** tab.

## 👥 Tabs, Views, and Permissions

Visible tabs and views in the resource repository are determined by permission points, not by role names:

| Capability | Required permission point | Notes |
|------------|---------------------------|-------|
| Open the resource repository | Menu access to `/resource-space` | Menus come from role configuration (built-in Admin, Developer, and Asset Owner have it by default) |
| See the **MCP** tab | `mcp_market:view` (browse the repository) or `mcp:view` (open Mine) | Either one suffices; with only `mcp:view`, the tab opens the **Mine** view directly |
| Switch between **Repository** and **Mine** | Both `mcp_market:view` and `mcp:view` | Without both, the view switch is hidden |
| Install a repository MCP service | `mcp_market:view` and an access grant to use the MCP service in this tenant | See "Install a Service" below |
| Add, edit, delete MCP services | `create` / `edit` / `delete` on `mcp`, or a grant on the resource | See "Access Permissions" below |
| Take down a repository MCP service | `mcp_market:delete` while being the record creator, or `mcp_market:full_scope` | `can_take_down` from the server decides whether the action appears |
| Approve or reject listing requests | `mcp_market:audit` | Action buttons are decided by `allowed_actions` from the Review Center server |

> Note: Among built-in roles, Admin holds every `mcp_market` permission (including `audit` and `full_scope`); Developer holds `view` / `create` / `edit` / `delete` (**without** `audit` or `full_scope`); regular users hold `mcp_market:view` and `mcp` create/edit/delete points by default but have no resource repository menu. Custom roles follow the points actually selected.

---

## 📦 Repository

The **Repository** view lists MCP services published (shared) in the current tenant. You can browse them, view details, and install them into the **Mine** view with one click.

### Browse and Search

- Search by **name or tags**; use **Filter by tag** for structured filtering against the tag library
- The top bar offers the **deployment type** filter: All types / Remote URL / Container / API
- Switch the layout between **cards / list** and adjust the page size
- The **MCP** tab has **no sort control** (only the Skill repository currently supports **Comprehensive / Recently published** sorting)
- Each card shows the deployment icon, name, author, deployment-type chip, description, tags (folded after 5), install count, and update time

### View Details

Click **View details** on a card to see full information about the MCP service (configuration, tool list, shared fields, and so on). In read-only mode, access is shown as a **View grant** summary; with edit permission you can enter the edit flow to change grants (see "Access Permissions" below).

### Install a Service

Click **Install** on a card to open the "Install MCP service "name"" confirmation dialog:

- Change the **service name** (rename first if a service with the same name already exists in this tenant)
- Shows the description, service URL (container port for container deployments), and related details
- Click **Install**; the system installs and configures the service and shows "MCP service installed"

Installed services show **Installed** on the card and no longer offer the install action, avoiding duplicate imports. After installation the service appears in the **Mine** view, and its tools appear in the agent tool selection according to the service's enabled state.

> MCP services in the same tenant must be installed before they can be enabled.

### Take-Down

Repository cards with `can_take_down` show **Take down** (`mcpTools.repository.offline`) in the more menu and in the card footer. After take-down the service is no longer visible to tenant members and can no longer be installed. Visibility follows the backend `_has_mcp_listing_manage_permission`:

- Super admins can always take down
- Other users must be in the same tenant as the listing record, hold `mcp_market:delete`, and be the record creator (matching `user_id`) or hold `mcp_market:full_scope`

> The old "admin take-down" wording is inaccurate: a user with only `mcp_market:delete` and no full-scope management can take down only their own listings; take-down is isolated by tenant.

---

## 🧑 Mine

The **Mine** view manages MCP services you can access, including services you created, services granted by other members, and services installed from the repository. It is a view under the **MCP** tab, not a separate tab.

### Adding a Service

Click **Add MCP service** to open a two-step dialog: **MCP configuration** (basic information and connection) → **Select user groups** (resource grants).

#### Custom Add

Multiple deployment types are supported:

| Deployment Type | Use Case | Key Configuration |
|-----------------|----------|-------------------|
| **Remote URL** | An independently deployed MCP service (HTTP / SSE) | Service URL, Authorization Token, custom request headers |
| **Container** | An MCP service running as a container | Container configuration JSON (mcpServers), container port |
| **API** | An HTTP API described by an OpenAPI spec | Service URL, OpenAPI JSON (required, format auto-validated) |
| **Local image upload** | An existing Docker image (.tar file) | Upload .tar image file, container port |

> Local image upload is only shown after an administrator enables **Upload Image** in the deployment.

#### Uploading an Image on Kubernetes

1. Publish the MCP image to a registry the cluster nodes can access, or preload it under the same image reference on every node eligible to run MCP Pods.
2. Run `sha256sum image.tar` on the exact `.tar` file users will upload. Add the mapping to the Nexent deployment's `.env` and update the deployment so the Config service reads it.

   ```dotenv
   ENABLE_UPLOAD_IMAGE=true
   NEXENT_MCP_KUBERNETES_PRELOADED_IMAGES='{"<tar file SHA-256 as 64 lowercase hex digits>":"registry.example.com/mcp/echo:1.0"}'
   ```

3. Choose the same `.tar` file under **Local image upload** and submit it. Nexent looks up the image reference by archive hash and uses that reference to create the Pod. Register a new mapping if a new export produces a different hash.

If you configure `nexent-common.envFiles.rootData` directly in Helm, provide the JSON value encoded as Base64, as required for Helm environment-file data. Use a registry digest in the image reference to pin which version runs.

#### Port Notes

Port behavior is automatically determined by how Nexent itself is deployed:

- **Docker / Kubernetes deployment**: Container ports use a unified default port, automatically allocated and locked by the system, and cannot be modified. Multiple MCP services can reuse the same port without conflicting.
- **Local deployment**: The port is set by the user. A **Recommended Port** button fetches an available port with one click, and port occupancy is automatically detected.

#### Importing from an External MCP Market

Browse the community-maintained external MCP market, choose **Remote** or **Container** as the integration method, fill in the required environment variable parameters, and import with one click.

### Service Card Statuses

Each card shows runtime and listing statuses:

| Indicator | Description |
|-----------|-------------|
| **Enabled** | Whether the service is enabled; tools from a disabled service no longer appear in the agent tool selection |
| **Under review** | The listing request is pending review |
| **Listed** | Currently shared in the repository (the card carries a Hub marker) |
| **Rejected** | The listing request was not approved; you can revise and resubmit |

### Common Operations

In the service card or detail dialog, you can:

- **Edit**: change the name, description, service URL, Authorization Token, custom request headers, and tags; the edit dialog is also split into **Basic information / Connection** and **Access permissions** steps
- **Enable / Disable**: control the service state with a toggle
- **Connectivity check**: run a connection test (only for services you own) to verify the MCP service connection status
- **View tool list**: view all tools provided by the service and edit tool display text (see below)
- **Container management**: view container logs and the configuration JSON used at creation time (containerized services)
- **More actions**:
  - **Apply for listing / Submit version update**: submit the service to the repository for review (only remote URL and container deployments can be listed)
  - **View review progress**: view the request status, cancel the listing request, or take the service down
  - **Take down online version** (listed services): opens "Take down the online version?", after which the service no longer appears in the repository
  - **Delete**: delete the service; containerized services also have their container resources cleaned up

### Access Permissions

MCP service access uses the unified **resource grant** UI (`ResourceGrantField` / `ResourceGrantTable`, resource type `mcp`), replacing the old "check user groups and user permissions" sharing configuration:

- **Grant scope**: Private (default, only you can use it) / Specific user groups / Tenant public
- **Specific user groups**: set **Can view** or **Can edit** per user group; parent and child groups are independent and must be checked separately (**Include descendant groups** helps batch-select)
- **Tenant public**: all tenant members can view and use it, without edit permission
- **Private by default**: without a grant, only the creator and users who can manage all MCP services can use the service, and their tools are the only ones those users can configure
- Grant entry points: the **Select user groups** second step when adding a service, or the **Access permissions** step when editing; read-only views show the current summary via **View grant**

### Editing Tool Display Text

In the "View tool list" dialog, you can edit a tool's display name and description inline: click the text or the adjacent edit button to enter edit mode, the input prefills the current value, Save or Cancel commits or discards, and pressing `Esc` discards the edit.

- **Permission**: The edit entry appears only when you have edit permission on the tool's MCP service. The current logic still uses the MCP service's legacy permission fields (service creator, `ADMIN` / `ASSET_OWNER` / `SU` roles, public MCP with unrestricted groups, or an `EDIT` role in your user group) and will be unified with the resource grant model later. API-type tools imported from an OpenAPI specification do not support display-text editing.
- **Unregistered tools**: Tools seen by a live scan but not yet registered have no editable registry row, so the edit entry is disabled; refresh the tool list before editing.
- **Display vs. model isolation**: Display text only affects the UI and never changes the tool description or prompt seen by the model. When no display text is set, the UI falls back to the raw tool name and English description; switching the UI language requires no new request.
- **Validation and failure handling**: Names are limited to 100 characters and descriptions to 500; whitespace-only input clears the field. On save failure the original value is kept and you can retry.

### Applying to List

1. In the more menu of a service card in the **Mine** view, click **Apply for listing** (or **Submit version update** for a listed service after changes)
2. In the dialog, choose the **configuration fields to share** (service URL, Authorization Token, custom request headers; container configuration for container deployments). Checked fields are shared to the repository
3. Optionally fill in the **listing note**
4. Click **Apply for listing** or **Submit version update** and wait for review

> At least one shared configuration field must be checked; otherwise the dialog warns "No shared configuration selected". **API-type and local-image MCP services cannot be listed**; only remote URL and container deployments are supported. API services show "API MCP services are not supported for listing yet; only remote URL and container deployments are currently supported."

### Viewing Review Progress

Click **View review progress** in the more menu to open the **Review status** dialog:

- Current status: Under review / Listed / Rejected, with an explanation
- Submitted time, listing note, or review comments (if any)

Depending on the status, you can also:

- **Cancel listing request**: withdraw a pending or rejected request
- **Take down**: withdraw a listed service from the repository (you can also use **Take down online version** in the card menu)

Review results (approved / rejected) are pushed to the applicant via **in-app notifications**; selecting the notification opens the review status dialog of the corresponding service directly.

---

## ✅ Review Center

The **Review Center** tab handles listing requests for agents, MCP services, and Skills. It is **not visible to admins only**:

- Visibility: any of `view`, `create`, `edit`, `audit`, `full_scope` on any market (`agent_market` / `mcp_market` / `skill_market`)
- Data scope: users without the matching `*_market:audit` or `*_market:full_scope` see only their own requests; super admins see MCP requests across tenants; other users are isolated by `tenant_id`
- Actions: the server returns executable actions in `allowed_actions`, returning `approve` / `reject` only when the request is "Pending review" and the actor holds `mcp_market:audit`

### List and Filters

- Columns: name (with version tag), type (Agent / MCP / Skill), review status (Pending review / Approved / Rejected), submitter, submitted time, listing note, actions
- Search by resource name and filter by **resource type** and **review status**
- **The tab no longer shows a pending-count badge**
- Rows not "Pending review" offer only **View details**; "Pending review" rows offer **Approve** and **Reject** when the actor has review permission

### Request Details

The details dialog for an MCP request shows the type, review status, submitter, submitted time, listed time, description, listing note, review comments, plus shared fields, private fields (values not shown), and masked sensitive fields.

### Review Actions

1. **Approve**: opens "Approve this request?" with the text "Approve "name" and list it in the repository?", plus an optional review comment (at most 1000 characters)
2. **Reject**: opens "Reject this request?" with the text "Reject "name"? The submitter can revise and resubmit after rejection.", plus an optional review comment
3. Success shows "Review completed"; the result is pushed to the submitter via in-app notification
4. If the request was already handled or changed when you submit, the page warns "The request has been updated or processed; refer to the latest content" or "Submission was not confirmed; latest status loaded, please confirm and retry", with a **View and confirm the latest request** action to reload

---

## 🚀 Next Steps

After managing MCP services in the MCP tab, you can:

1. Configure MCP tools for your agents in **[Agent Configuration](../agent-configuration)**
2. Experience agents calling MCP tools in **[Agent Chat](../start-chat)**
3. Continue browsing the **[Skills tab](./skill-repository)** to learn how skills and MCP work together

If you encounter any issues while using Nexent, please refer to our **[FAQ](../../quick-start/faq)** or ask for support in [GitHub Discussions](https://github.com/ModelEngine-Group/nexent/discussions).
