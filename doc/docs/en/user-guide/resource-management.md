# Resource Management

This page explains Nexent's role system, menu and tab access scope, resource grant model, and how to manage users, user groups, roles, and invitation codes. API credentials, knowledge base capacity quotas, and common filtering methods are also covered here.

⚠️ **Important Note**: When deploying v1.8.0 or later for the first time, Nexent creates the `suadmin@nexent.com` super administrator account with the default password `Nexent@123` and displays it in the terminal after successful creation. Override it before the first deployment with `NEXENT_SUPER_ADMIN_PASSWORD`; an offline package launched with `--config` uses the interactively entered password instead and does not display it.

## 📋 Page Navigation

- [I. Role System](#i-role-system) - Six built-in roles, multi-role rules, and custom roles
- [II. Menu and Tab Access](#ii-menu-and-tab-access) - System pages, Resource Management layout, and a UI reference for each tab
- [III. Resource Permission and Grant Model](#iii-resource-permission-and-grant-model) - Permission points, grant scopes, and resolution rules
- [IV. Configuration and Management](#iv-configuration-and-management) - Agent and knowledge base access, API keys, capacity and quotas, memory settings
- [V. Invitation Code Mechanism](#v-invitation-code-mechanism) - User registration and invitation flow
- [VI. Practical Examples](#vi-practical-examples) - Recommendations for permission configuration

## I. Role System

Nexent adopts a Role-Based Access Control (RBAC) model. On top of tenant isolation, roles, user groups, and resource grants together determine what a user can see and do.

- **Roles** determine permission points (menus, tabs, and operations such as view, create, edit, delete, use, and audit) and the configurable scope of resource grants in the UI;
- **User groups** determine who receives a resource grant, as well as group-scoped capabilities such as knowledge base editing and tags;
- **Resource grants** determine which user groups can access a knowledge base, agent, MCP service, Skill, model, or AIDP knowledge base, and to what extent.

### 1.1 What is a Tenant?

- A **Tenant** is the top-level resource isolation unit in the Nexent platform, which can be understood as an independent workspace or organizational unit
- Data between different tenants is completely isolated and invisible to each other. Each tenant can independently create agents, knowledge bases, models, MCP services, etc.
- Only the Super Administrator can manage across tenants, create tenants, and invite tenant administrators
- Asset Owners use a dedicated virtual tenant to keep platform-shared assets. The default tenant and the asset owner tenant do not allow user import and are not managed by tenant administrators

### 1.2 What is a User Group?

- A **User Group** is a collection of users within a tenant. User management and permission control can be achieved through user group division
- User groups support a **multi-level organization tree** with up to 5 levels. Sibling groups cannot share a name, and a name cannot contain `/`
- A user can belong to multiple user groups. When a user belongs to several groups, the highest grant among those groups applies
- Visibility of knowledge bases, agents, MCP services, Skills, models, and other resources within a tenant is controlled by **resource grants** maintained through user groups
- Parent and child groups only express organizational ownership: members of a parent group do not automatically receive grants of its child groups, and members of a child group do not inherit grants from its parent group. **Grants on parent and child groups are independent**
- Each tenant has exactly one **default user group**, created with the tenant. Administrator invitations, invitations without selected groups, and API keys without selected groups use it as the default membership

![Tenant and User Group Relationship](./assets/user-management/tenant-usergroup.png)

### 1.3 Six Built-in Roles

Nexent includes the following six built-in roles:

| Role | Responsibility | Scenarios | Notes |
| --- | --- | --- | --- |
| **Super Administrator** | Manages roles, users, user groups, invitations, and system configuration of **all tenants** | Platform operations staff | Highest platform privilege, created on first deployment, password can be preset via deployment environment variables; cannot coexist with ordinary or custom roles |
| **Administrator** | Manages members, roles, user groups, and resources **within a tenant** | Department managers, tenant owners | A tenant can have multiple administrators; invited by the Super Administrator, or assigned directly on the Users tab by an Administrator or Super Administrator |
| **Developer** | Creates and edits agents, knowledge bases, MCP services, Skills, etc. | Developers, product managers | Can belong to multiple user groups; invited by Administrators and the Super Administrator, or assigned directly on the Users tab |
| **Regular User** | Uses granted resources and maintains their own private knowledge bases | Employees, business users | Can belong to multiple user groups; invited by Administrators and the Super Administrator, or assigned directly on the Users tab |
| **Operations** | Views monitoring and runtime status, refreshes operations data | Platform operations, on-call staff | Shown as **运维人员 (Operations staff)** in the fixed role list of System Configuration; can only access the Operations dashboard, Observability center, and read-only resource management of the own tenant |
| **Asset Owner** | Manages platform-shared assets in the asset owner tenant | Platform asset owners | Uses an independent virtual tenant, must log in with OAuth and register with an asset owner invitation code; cannot coexist with any other role |

#### 1.3.1 Super Administrator

The Super Administrator is responsible for overall platform operations and can manage roles, users, user groups, and system configuration of all tenants.

- ✅ Can manage users, user groups, roles, and invitations of all tenants
- ✅ Can enter **Resource Management** and **Asset Administrator Resource Management** to maintain all tenants and the asset owner tenant
- ✅ Can enter **Operations dashboard** and **Observability center** to view platform data, and maintain branding, platform quotas, and system parameters in **System configuration**
- ✅ Can enable or disable the management entry for official agents and manage Asset Owner accounts
- ❌ Cannot view specific business data (such as agent conversations or knowledge base documents)

#### 1.3.2 Administrator

The Administrator is the highest privilege role within a tenant, responsible for members, roles, user groups, and resources inside the tenant.

- ✅ Can manage users, user groups, custom roles, invitations, and API keys of the own tenant
- ✅ Can view and edit all agents, knowledge bases, MCP services, and Skills in the tenant and manage their grants
- ✅ Can review listing applications of agents, MCP services, and Skills
- ✅ Can manage the tenant tag library, knowledge base capacity quotas, tenant memory settings, and resource configuration (resource denylist)
- ❌ Cannot access data from other tenants
- ❌ Cannot enter **System configuration**; **Observability center** is visible only to Operations and the Super Administrator

> The Administrator's built-in permissions cover every point in the permission catalog. See [Permission catalog](#31-permission-catalog-and-permission-points) for the full list.

#### 1.3.3 Developer

The Developer is the technical role within a tenant, responsible for creating and improving agents, knowledge bases, and other technical resources.

- ✅ Can create agents, knowledge bases, MCP services, and Skills and set their grants
- ✅ Can access Knowledge Base Configuration, Agent Configuration, Memory Configuration, Agent Evaluation, and Resource Space; Model Configuration is not open to Developers, but they can bind models granted **Can use** while editing an agent
- ⚠️ For resources created by others, **Can edit** must be granted before editing
- ❌ Cannot manage users, user groups, roles, or invitations of the tenant; cannot review listing applications; cannot enter **Resource Management**

#### 1.3.4 Regular User

Regular Users mainly use granted resources and can also create and maintain their own knowledge bases.

- ✅ Can chat with granted agents and use models granted **Can use**
- ✅ Can create knowledge bases, maintain their own knowledge bases, and manage knowledge base access
- ✅ Can view shared knowledge bases granted to them
- ✅ Can open the **Personal information** page to maintain their own profile
- ❌ Cannot create or edit agents; cannot enter **Agent Configuration**, **Model Configuration**, **Agent Evaluation**, **Resource Space**, or **Resource Management**

#### 1.3.5 Operations

The Operations role focuses on platform runtime status, with permissions centered on observability and operations data.

- ✅ Can enter **Operations dashboard** to view runtime metrics of the own tenant and refresh monitoring data
- ✅ Can enter **Observability center** to view execution trajectories
- ✅ Can enter **Resource Management** in **read-only mode** to view lists of users, user groups, models, agents, MCP services, Skills, tags, invitations, and API keys of the own tenant
- ❌ Cannot create, edit, or delete any resource, user, role, or invitation
- ❌ Cannot enter **System configuration**, which is open only to the Super Administrator

> When a user holds only the Operations role, visiting `/` after login automatically redirects to **Operations dashboard**, and the Resource Management page shows **Read-only mode**.

#### 1.3.6 Asset Owner

The Asset Owner manages the platform-shared asset owner tenant for scenarios that require centrally maintained public assets.

- ✅ Can manage models, knowledge bases, agents, MCP services, Skills, evaluation, and the tag library in the asset owner tenant
- ✅ Can submit MCP service listing applications and manage their grants
- ⚠️ Uses an independent virtual tenant; accounts must log in with OAuth and register with an asset owner invitation code. Email/password registration is not supported
- ❌ Cannot enter **Resource Management** or **Asset Administrator Resource Management** (the latter is visible only to the Super Administrator)
- ❌ Cannot coexist with ordinary or custom roles, and cannot be assigned other roles

### 1.4 Multi-role and Special Identities

A user can hold multiple ordinary roles (for example, Administrator + Developer) and multiple custom roles at the same time. Functional permissions are the **union** of the permission points of all roles.

| Rule | Description |
| --- | --- |
| **Special identities are exclusive** | The Super Administrator and the Asset Owner cannot coexist with any other role, nor with each other |
| **Platform API accounts** | Hold a single role only, and only Developer, Regular User, or a custom role; cannot hold Administrator, Operations, Super Administrator, or Asset Owner |
| **Keep at least one role** | Every user needs at least one role; the last role cannot be removed through role management |
| **Administrator floor** | A tenant must keep at least one active Administrator; you cannot remove your own Administrator role; adding administrators cannot exceed the **max administrators per tenant** setting |
| **Multi-role evaluation** | Accounts with multiple roles are evaluated on the union of role permissions; for example, Developer + Administrator grants all Administrator capabilities |

### 1.5 Custom Roles

Besides built-in roles, tenant administrators and the Super Administrator can create **custom roles** for a tenant and grant menus and operations granularly. A custom role is valid only in its tenant, and users assigned the role receive the corresponding menus and permission points.

#### Role Management

Entry: Resource Management → Roles (the tab is visible only to tenant administrators and the Super Administrator; Operations can enter Resource Management but cannot see the Roles tab).

- **Toolbar**: role name search, refresh, column settings (tick columns to show; role name is required, with **Restore default columns**) and the primary **Create role** button; creating is disabled with the tooltip "Custom role limit reached" once the limit is reached
- **Clearing search**: clicking the clear icon, or deleting the text with Backspace until the box is empty, both drop the applied keyword, return to page 1, and re-query the list — the view never stays on stale search results
- **List**: shows role name, description, type (built-in/custom), member count, creation time, update time, and actions; clicking a role name opens the details drawer; supports filtering by type, sorting by member count/creation time/update time, and dragging column widths; pagination offers 10/20/50 page sizes, quick jump, and a "total N" summary; with 20/50 rows per page the table body scrolls independently inside the table while the toolbar and pagination stay visible, and the body scrolls back to the top after changing page, page size, search, filter, or sort; empty, filtered-empty, load-failed retry, and loading skeleton states are provided
- **Row actions**: bind users, edit, copy, and delete (icon buttons); only custom roles can be edited, bound, or deleted, while built-in roles open as a read-only details view; among built-in roles only **Developer** and **Regular User** can be copied, while Administrator and Operations cannot; every custom role can be copied, and the copy is named "original name - Copy"; when that would exceed 50 characters the original name is truncated first so the total stays within the limit
- **Create a role (two steps)**: the drawer is titled **Create role** with a step bar **Create role → Bind users**. Step 1 enters the role name (required, up to 50 characters, with a character counter) and optional description (up to 200 characters) and configures permissions; you cannot move to step 2 until the name passes validation, and step-bar navigation is subject to the same validation; step 2 optionally binds users, which can also be done later on the Users tab or from the role list
- **Edit and view**: edit and details share one drawer layout with controls disabled in details; the drawer shows the member count, which opens the member list of the role; the role name cannot be empty, cannot exceed 50 characters, cannot contain `<`, `>`, or control characters, and must be unique within the tenant
- **Limit**: Each tenant can create at most **50** custom roles; creating is disabled after the limit is reached
- **Delete**: A role with members cannot be deleted; unbind members first. A second confirmation appears before deletion, which cannot be undone

#### Permission Editor

The permission editor inside the role drawer groups permissions by menu: the permission catalog is on the left and the **menu preview** is on the right. Each menu is a card in the catalog, and each card is a **resource × action** matrix: resources of the menu as rows and actions such as view, create, edit, delete, use, audit, and full scope as columns; hover any permission point to see its description.

| Element | Description |
| --- | --- |
| **Full scope (`full_scope`)** | A pure UI select-all toggle: it reads as checked only while every concrete action of the resource is selected and is not stored by itself; it never locks a dependency and does not change the checked state of other permission points |
| **Automatic dependency completion** | Selecting edit, delete, use, and similar actions automatically adds their dependencies and highlights what changed; if dependencies are still missing on save, a **Missing dependencies** confirmation lists them, and **Complete and save** adds them and saves |
| **Dependency protection** | A permission point required by another selected permission stays checked and locked, with the tooltip "This permission is required by …; remove those permissions first" |
| **Hidden menus / tabs** | Hiding a menu clears every permission under it and also clears permissions that depend on them (the message reports how many were cleared); permissions under a hidden menu or tab cannot be selected and the tooltip asks you to restore the menu in the preview first; hidden state is saved with the role |
| **Menu preview** | Fixed on the right; shows the menus and tabs the role will see after login; Workbench, Agent Chat, and Automation Tasks are fixed menus visible to every role and cannot be hidden |
| **Eye button** | Every menu and tab has an eye button (tooltip hide menu / show menu; tabs can be hidden individually); hidden rows are dimmed with a **Menu hidden** badge, and tab rows show **Tab hidden** |
| **Shared permission refresh** | Saving refreshes the permission cache immediately; logged-in users of the role are evaluated with the new permissions on their next request |

#### Binding and Unbinding Users

- **Bind users**: the **Bind users** drawer (titled **Bind users · role name**, 880 wide) lets you search, filter by user group, and page through users of the tenant; the footer shows the selected count and a **Bind** button; the hint says "Selected users receive this role; their existing roles stay. You can also change this later from the Users tab." Binding results are reported in three ways: if any user fails, it warns "N users could not be bound; check and try again"; users who already hold the role are skipped — when all are skipped it warns "N users already have this role and were skipped", and when some were bound it warns "Bound N users; M users already had this role and were skipped"; when everything succeeds it reports success. After binding, the role's member list opens automatically
- **Member list**: click a role name or member count to open the **Member list** drawer (titled **role name · Members**, 880 wide) with columns for username, email, user groups, current roles, and actions; it supports search, filtering by user group, and pagination with a "total N" footer; only custom roles show the unbind icon (built-in roles have no action column); the empty state hints to add members via **Bind users**
- **Unbinding limits**: a user must keep at least one role after unbinding, and unbinding the last role is rejected; special identities such as the Super Administrator and Asset Owner never coexist with custom roles, so they do not appear in a custom role's member list

## II. Menu and Tab Access

Nexent entries are determined by roles, deployment switches, and page grants together. The table below lists the navigation entries visible to built-in roles by default; actual visibility still depends on account permissions and deployment configuration.

### 2.1 Left Navigation

| Entry | Page | Access condition (built-in role defaults) |
| --- | --- | --- |
| **Workbench** | `/workbench` | Fixed for all roles; requires the workbench to be enabled in deployment |
| **Home Page** | `/` | Roles whose menu permissions include `/` (Super Administrator, Administrator, Developer, Regular User, Asset Owner); Operations-only users visiting `/` are redirected to **Operations dashboard**; when the system parameter disables the home page, the menu entry is hidden |
| **Agent Chat** | `/newchat` | Fixed for all roles |
| **Automation Tasks** | `/agent-tasks` | Fixed for all roles |
| **Model Configuration** | `/models` | Administrator, Asset Owner |
| **Knowledge Base Configuration** | `/knowledges` | Administrator, Developer, Regular User, Asset Owner |
| **Ontologies** | `/knowledges/ontology` | Shown only when AIDP mode is enabled and **Knowledge Base Configuration** is accessible |
| **Agent Configuration** | `/agents` | Administrator, Developer, Asset Owner |
| **Memory Configuration** | `/memory` | Administrator, Developer, Regular User |
| **Agent Evaluation** | `/evaluation` | Administrator, Developer, Asset Owner |
| **Resource Space** | `/resource-space` | Administrator, Developer, Asset Owner (tabs depend on resource repository permission points) |
| **Operations dashboard** | `/ops/dashboard` | Operations, Super Administrator |
| **Observability center** | `/observability` | Operations, Super Administrator |
| **Resource Management** | `/resource-manage` | Super Administrator, Administrator, Operations (read-only) |
| **Asset Administrator Resource Management** | `/owner-manage` | Super Administrator only |
| **System configuration** | `/ops/configuration` (alias `/system-config`) | Super Administrator only |

> The Super Administrator's menu entries also come from the role menu configuration rather than automatically including every menu: the initial seed mainly grants Home, Resource Management, Asset Administrator Resource Management, System configuration, Operations dashboard, and Observability center, plus the Ontologies menu entry (which is shown only when **Knowledge Base Configuration** is also accessible). Development pages such as Model Configuration and Agent Configuration are not in the seed menu. Runtime API permission points are still fully allowed for the Super Administrator; adjust the role menu seed if more menus are needed.

> **Resource Space** contains four tabs: Agents, MCP, Skills, and Review Center. Tab visibility and the **Repository / Mine** views inside are determined by the `agent_market`, `mcp_market`, `skill_market`, `mcp`, and `skill` permission points.

### 2.2 Resource Management Page and Tabs

The Resource Management page (`/resource-manage`) is titled **Tenant Resource Management** with the subtitle **Manage tenants, users, groups and resources**. Tabs are shown by permission in a fixed order: Users → Roles → Groups → Models → Knowledge Base → Agents → Resource configuration → Memory Settings → MCP → Skills → Tags → Invitations → API Key.

#### Page Layout

| Area | Description |
| --- | --- |
| **Tenant sidebar** | Only the Super Administrator sees the 300px-wide **Tenants** card list on the left: a `+` button beside the title creates a tenant, hovering a card shows edit and delete buttons, and the list has pagination at the bottom (hidden when there is a single page). The Super Administrator selects a tenant before viewing tabs and data |
| **Tenant title** | After a tenant is selected, the right panel shows the tenant name at the top; click to rename inline (Enter saves, Esc cancels, blur saves); the rename entry is hidden in read-only mode for Operations |
| **Read-only banner** | Operations users see the banner **Read-only mode** at the top; `readOnly` is passed to each tab, hiding create, edit, and delete actions and the action column |
| **No tenant selected** | Shows the empty state **Please select a tenant**; when a tenant is selected but no tab is visible, it shows **No permission** |
| **Other roles** | Tenant administrators and ordinary members are positioned in their own tenant and do not see the tenant sidebar |
| **Hidden tabs** | When a custom role hides a resource tab, the API filters the tab out; if all tabs under a route are hidden, that route is removed from accessible routes |

#### Create, Edit, and Delete Tenants (Super Administrator)

- **Create Tenant**: fill in the tenant name; enabling **Generate tenant admin account immediately** reveals admin email, password, and confirmation (with password strength validation), and the temporary invitation code is deleted automatically after successful registration; enabling **Auto-install official skills** lets you tick skills to install, each showing **Installable / Installing / Installed / Resource missing**
- **Edit Tenant**: only the tenant name can be changed
- **Delete Tenant**: the confirmation dialog warns that the action cannot be undone and lists users to be deleted (email and roles, first 5 shown) plus a note that all models, knowledge bases, agents, user groups, and other resources are deleted as well; if refreshing the tenant list fails after deletion only a manual refresh is suggested, and a tenant that no longer exists is treated as already deleted

#### Tab Overview

| Tab | Visibility | Description |
| --- | --- | --- |
| **Users** | Hold `user:view` | View, edit, delete, import, and reset passwords |
| **Roles** | Tenant administrator or Super Administrator | Manage custom roles and bind members |
| **Groups** | Hold `group:view` | Organization tree, members, and resources granted to the group |
| **Models** | Hold `model:view` | Model list, connectivity check, and grants |
| **Knowledge Base** | AIDP mode disabled and holding `kb:view` | Shared knowledge base list and personal knowledge base capacity |
| **Agents** | Hold `agent:view` | Agent list, versions, and grants |
| **Resource configuration** | Administrator of the own tenant | Maintain the tenant resource denylist |
| **Memory Settings** | Selected tenant is the own tenant and holding `mem.tenant:view` | Tenant automatic memory switch |
| **MCP** | Hold `mcp:view` or `mcp_market:view` | Remote servers, containers, and OpenAPI services |
| **Skills** | Hold `skill:view` or `skill_market:view` | Skill list, source filter, and official skill installation |
| **Tags** | Hold `tag_library:view` | Tag library management (own tenant only) |
| **Invitations** | Invitation registration enabled and holding `tenant.invite:view` | Invitation list and creation |
| **API Key** | Hold `api_key:view` | View, refresh, and revoke tenant API credentials |

#### Common Table Interactions

- Lists default to 10 rows per page with 10/20/50/100 options, and the selected page size is remembered per table; changing the page size returns to the first page
- The Roles tab offers 10/20/50 page sizes with quick jump and a "total N" summary; the group **Members** panel, role member drawer, and similar lists also show total counts
- Switching to the **Groups** tab re-reads the group tree and member counts so changes made on the **Users** tab are reflected immediately

### 2.3 Tab UI Reference

#### Users

- **Toolbar**: search box (placeholder **Search by email or username**, or **Search username** for CAS accounts) → **Import users** button (shown only when the account can manage users and the tenant is neither the default nor the asset owner tenant) → multi-select role filter (placeholder **Role**, collapses to "Role N" when multiple are selected) → multi-select group filter (placeholder **User Group**, tree drop-down) → **Clear filters** link button
- **List**: username (display name preferred, falling back to username), email (falls back to username when missing), roles (up to two tags plus `+N` with a hover tooltip), user groups (tags resolved from `group_ids`; unresolved IDs are dropped and `-` is shown when none resolve), and actions (edit, reset password, delete); the action column is hidden without management permission or in read-only mode
- **Selection and bulk delete**: users who can manage see a checkbox column (yourself, the Super Administrator, and the Asset Owner cannot be selected); once rows are selected a header bar shows **N selected**, **Clear selection**, and **Delete selected**; up to 500 users can be selected at a time, otherwise it warns "Select up to 500 users."; a tenant can run only one import or bulk deletion at a time
- **Dialogs**: edit user (multi-select roles + group tree multi-select), delete confirmation (shows the count and details of personal knowledge bases to be deleted while shared knowledge bases are kept; undeletable users are listed with reasons and the deletion does not run), reset password (two steps: verify identity → set password), import users (three-step drawer: upload file → check content → confirm import)

#### Roles

The toolbar, list, two-step create drawer, permission matrix, and menu preview are described in [1.5 Custom Roles](#15-custom-roles). The list supports column settings and column width dragging; empty, filtered-empty, load-failed, and loading states show an empty view, a retry entry, or skeletons respectively.

#### Groups

- **Layout**: the **Group structure** card on the left (title shows the count) and the details panel of the selected group on the right; the top toolbar has a search box (placeholder **Search group name**), a refresh button, and the primary **Create New Group** button
- **Tree**: nodes show a group icon, direct member count, deduplicated member count including child groups (hover for details), a level tag **Level N**, and the full path; row actions are new child group, edit, move, and delete; a **Bulk actions** toggle sits at the top right of the tree
- **Bulk mode**: clicking **Bulk actions** shows the hint "Tick groups to move or delete them; hold the handle left of a name to drag it to a new level.", displays checkboxes and drag handles on nodes, turns blank space into a drop target for the top level, and provides **Move**, **Delete**, and **Clear selection** in the action bar; click **Done** to exit. Browsing mode only allows selecting nodes and the usual node actions
- **Details panel**: group name and description (shows **No Description** when empty; description editable), statistics (total including child groups, direct members, subgroup members, child group count), and the tabs **Members N** and **Resources granted to this group**
- **Members panel**: search box (placeholder **Search email or name**) with **Reset**, a bulk remove toggle, and **Add member**; in bulk mode it shows the selected count plus **Remove member**, **Clear selection**, and **Done**; columns include member name (draggable width), email, roles, groups, and actions (remove); members from child groups are read-only with a tooltip to remove them in their own group; the footer shows "N people" and reports partial load failures for child group members separately
- **Dialogs and drawers**: creating a group uses a two-step drawer (**Create Group → Bind users**, with parent group selection, user search, pagination, and selected count); also edit group, move group (shows current location and moves child groups together), delete group (empty groups confirm directly; non-empty groups unfold the cascade impact and require a confirmation checkbox), bulk move (can move to the top level), and bulk delete (shows selected count, total including child groups, and member bindings, requiring a confirmation checkbox)

#### Models

- **Top**: the model capacity coverage card appears for users with `model:edit` when LLM/VLM models lack output capacity configuration, linking to management; **+ Add Model** appears at the top right when the user has `model:create` and is not read-only
- **List**: grant scope (`all` shows **Everyone in this tenant**, group grants show group names, no groups shows **No groups granted**, otherwise `—`), name (a yellow warning icon appears next to models without output capacity, with the tooltip "Output token cap is not enforced for this model. Click to fill capacity values now." and a click to edit), type, status (Available / Unavailable / Detecting / Not detected), source, and actions
- **Actions**: health check (spinner icon; success reports connectivity is normal), edit, set access (shown with `model:edit`, saving via `updateManageTenantModel`; model grants can target an explicit tenant), and delete (confirm **Delete model?**, cannot be undone); there is no search or filter toolbar

#### Knowledge Base

- **Top**: a segmented control switches between **Shared Knowledge Bases** and **Personal Knowledge Bases**; the personal view shows the personal knowledge base capacity board ([4.4 Knowledge Base Capacity and Quotas](#44-knowledge-base-capacity-and-quotas))
- **Shared toolbar**: search box (placeholder **Search knowledge base name**), multi-select group filter (placeholder **Filter by group**), tenant usage bar (used / hard quota with percentage; shown with `kb:full_scope` and clickable to open the quota dialog); the primary button on the right is **Allocate Storage** for the Super Administrator and **Quota Management** for tenant administrators
- **List**: name (truncated with a hover tooltip), knowledge source (tag), in-group permission (legacy field shown as Editable / Read Only / Private / Read Only (Default)), documents, chunks, storage, ES physical index, process source, user groups (tags resolved from `group_ids`, **No groups** when empty), updated time, and actions
- **Storage and inline quota**: administrators click the storage cell to edit a knowledge base's soft quota inline (number input + GB/MB switch + ✓ / ✗ save and cancel); without a quota it shows **Unlimited**, with a quota it shows a usage bar and "usage / quota"; non-admin roles see the actual size read-only
- **Actions**: edit, set access (shown when `permission !== "READ_ONLY"`, with a second confirmation before changing access), summary overview (dialog showing the knowledge base summary, with a no-summary message), and delete (previews affected agent bindings and conversation impact before confirming; other deletes are disabled while loading); external-source knowledge bases show **External knowledge base - operation disabled** in the action column

#### Agents

- **Toolbar**: search box (placeholder **Search agent name**), multi-select status drop-down (Unpublished / Available / Unavailable, placeholder **Filter by status**), multi-select group filter (placeholder **Filter by group**); the Super Administrator sees **Manage official agents** on the right
- **List**: name (bold, `displayName`), code name (`agent.name`), bound models (primary and secondary models joined by commas), user groups (tags, empty placeholder when none), version, status, and actions
- **Version column**: published agents show a published-version drop-down (versions loaded on demand, defaulting to the current or highest version); unpublished agents show **No published version**
- **Status column**: Unpublished uses a grey tag with a clock icon, Available a green tag, and Unavailable a red tag with a tooltip listing the localized reasons
- **Actions**: view (read-only dialog showing name, description, and system prompt, with fullscreen for description and prompt), set access (shown only when `permission === "EDIT"`, saving via `updateAgentInfo`), and delete (second confirmation)

#### MCP

- **Top**: the primary **Add MCP service** button at the top right (hidden in read-only mode) opens an 800-wide dialog with tab forms:
  - **Add MCP Server** (remote): server name, server URL (sse and streamable-http supported), custom headers (JSON), Authorization Token, and SSL certificate verification (enabled by default; uncheck for self-signed or internal CA certificates)
  - **Add Containerized MCP Service**: MCP server configuration JSON, service name, port
  - **Upload MCP Image** (tab shown only when the deployment enables `ENABLE_UPLOAD_IMAGE`, off by default): choose a `.tar` image file, port, service name (optional, auto-generated when empty), Authorization Token
  - **API to MCP**: service name, service URL, OpenAPI JSON configuration
- **Three tables on the same tab** (stacked top to bottom):
  1. **Configured MCP Servers**: name, URL, enabled state (Enabled / Disabled; hovering a disabled tag prompts to contact the administrator), status (Available / Unavailable, with a loading icon while a health check runs), and actions: health check (spinner icon), view tools (disabled with a hint to check availability first when the service is unavailable), edit, set access (shown when `permission === "EDIT"` and `mcp_id > 0`, saving via `updateMcpToolService`), and delete confirmation
  2. **Running Containerized MCP Services**: name, container ID, port, status, and actions (view logs, delete confirmation)
  3. **Converted MCP Services**: service name, description, and actions (delete confirmation)
- When read-only or the current tenant does not allow operations (`actionsLocked`), row actions are disabled uniformly

#### Skills

- **Toolbar**: search box (placeholder **Search skill name**) and multi-select source filter (placeholder **Filter by source**; options are built from distinct sources in the data); outside read-only mode, the primary **Install Official Skills** button on the right opens the **Install Official Skills** dialog listing installable skills and their status
- **List**: name, description (truncated with a hover tooltip), source (tag; `official` is blue), tags, updated time (hover for the full timestamp, `—` when empty), and actions (added only outside read-only mode)
- **Actions**: outside read-only mode the action column shows **Set access** only when `permission === "EDIT"` and `skill_id > 0` (saving via `updateSkillById`); skill parameters are filled in the Skills panel of agent configuration

#### Tags

- Manageable only when the selected tenant is the signed-in tenant; otherwise the message "Tag management is available for your signed-in tenant. Please select that tenant." is shown
- The left side is the tag type navigation (libraries from the tag library API with an icon and definition count selected by `bucket_key`, such as `default_resource` and `knowledge_content`, with the first selected by default); the right side is the tag definition management panel; management is controlled by `tag_library:edit`, `tag_library:create`, and `tag_library:delete`; load failures can be retried and an empty library shows an empty state

#### Memory Settings

- A single card: the **Tenant automatic memory** title and the hint "Controls automatic memory for all conversations in this tenant." on the left, and a switch on the right; the switch is disabled when the server reports it is not editable, shows a loading state while saving, reports save failures, and shows "Could not load the tenant memory setting." when loading fails

#### Invitations

- **List**: invitation code (plain text with a copy button when the viewer can edit, `—` when read-only), invitation type (multiple role tags, compatible with legacy `code_type` mapping), usage (dashboard progress + "Remaining N times"), expiry time (**No expiry** when absent), user groups (tags; unresolved IDs are dropped and **No groups** is shown when none resolve), status (Available / Expired / Used up / Disabled), and actions (edit, delete confirmation)
- **Multi-tenant view**: when no tenant is fixed, invitations are grouped by tenant in collapsible panels with independent pagination per group; asset owner invitations form their own group
- **Create / edit dialog**: see [5.1 Generating Invitation Codes](#51-generating-invitation-codes)

#### API Key

- **List**: API Key (`—` when read-only), owner (email or username; **Virtual API Account** when missing), owner role (tag), creator (email/username), created time, last-used time (**Never used** when empty), total uses, and actions
- **Actions**: the action column appears only outside read-only mode and contains refresh and revoke icon buttons; both open a confirmation dialog stating "This action affects all active API Keys owned by this user."; after a successful refresh the new API Key is shown in a success dialog; the page has no create entry (API users are created in bulk through the northbound endpoint `/nb/v1/api-users/batch`; see the note below)

#### Resource configuration

- Shows the hint "Manage this tenant's restrictions. Platform exclusions cannot be removed." and a settings table (setting, description, excluded resources, actions) with **Reload** on failure; **View details** opens the **Resource exclusions** drawer with three tabs — local tools, MCP, and Skills — where the MCP tab contains MCP services and their tools; it supports search, expanding by service, parent-child selection, an **Excluded only** switch, and saving; blocked resources keep their bindings and show "This resource has been blocked by an administrator. Once removed, it cannot be added again."; on a save conflict it shows "Save failed or the configuration changed. Retry, or reload to discard unsaved changes."

### 2.4 Other Pages Shown by Permission

| Page | Access condition |
| --- | --- |
| **Personal information** (`/users`) | Available to every signed-in user to maintain their own username, email, password, and other basic information |
| **Share pages** (`/share/...`) | Every signed-in user can open share links; Operations-only users are excluded |
| **Required password change** (`/change-password`) | Users whose password was reset or who must change an initial password are forced to this page |

## III. Resource Permission and Grant Model

Nexent permissions have two layers: **role permission points** determine which pages and operations a user can access; **resource grants** determine which user groups can access a specific resource and to what extent. Both must be satisfied to access a resource.

### 3.1 Permission Catalog and Permission Points

The permission catalog consists of actions, permission points, and menus:

- **7 actions**: view, create, edit, delete, use, audit, full_scope
- **15 resource types** (73 permission points in total): model, knowledge base, agent, memory, evaluation, agent market, MCP market, MCP service, skill market, skill, user management, API key, user group, invitation, tag library

`full_scope` means "select all permissions of the resource (all actions and tenant-wide scope)" and is equivalent to all operations and full data scope on that resource in access resolution.

| Resource type | Menu | Available permission points |
| --- | --- | --- |
| Model `model` | Model Configuration | View, use, create, edit, delete, full scope |
| Knowledge base `kb` | Knowledge Base Configuration | View, create, edit, delete, full scope |
| Agent `agent` | Agent Configuration | View, create, edit, delete, full scope |
| Memory `mem.tenant` | Memory Configuration | View, create, edit, delete, full scope |
| Evaluation `evaluation` | Agent Evaluation | View, create, edit, delete, full scope |
| Agent market `agent_market` | Resource Space | View, create, edit, delete, audit, full scope |
| MCP market `mcp_market` | Resource Space | View, create, edit, delete, audit, full scope |
| MCP service `mcp` | Resource Space | View, create, edit, delete, full scope |
| Skill market `skill_market` | Resource Space | View, create, edit, delete, audit, full scope |
| Skill `skill` | Resource Space | View, create, edit, delete, full scope |
| User management `user` | Resource Management | View, full scope |
| API key `api_key` | Resource Management | View, create, edit, delete, full scope |
| User group `group` | Resource Management | View, full scope |
| Invitation `tenant.invite` | Resource Management | View, create, edit, delete, full scope |
| Tag library `tag_library` | Resource Management | View, create, edit, delete, full scope |

Dependencies between permission points:

- Create, edit, delete, and full scope depend on **view** of the same resource
- **Create** and **edit** of agent, knowledge base, and evaluation depend on **use** of model
- **Create** and **edit** of agent market, MCP market, and skill market depend on **view** of agent, MCP service, and skill respectively

### 3.2 Resource Grants

Knowledge bases, agents, MCP services, Skills, models, and AIDP knowledge bases record grants in `resource_grant_t`. Each record contains a **grant scope** and an **action**:

| Concept | Value | Description |
| --- | --- | --- |
| **Grant scope** | Private | No grant to other members; only the creator and users with full scope can use it. In the UI this means "no grant record is saved" |
| **Grant scope** | Selected groups | Grants selected user groups, each with its own action; parent and child groups are independent and must be selected separately |
| **Grant scope** | Everyone in this tenant | Every member of the tenant, including future members, receives the grant; user group membership is no longer distinguished |
| **Action (knowledge base / agent / MCP / Skill / AIDP knowledge base)** | Can view (view), Can edit (edit) | View is for viewing and chat use; edit is for modification, configuration, deletion, and other writes |
| **Action (model)** | Can use (use) | Model drop-downs are filtered by grant; only granted models can be selected |

Grant form options by resource:

| Resource | Available scopes | Available actions | Default |
| --- | --- | --- | --- |
| Knowledge base, agent, MCP service, Skill | Selected groups, Everyone in this tenant | Can view, Can edit | Private by default; without a grant only the creator and users with full scope can use it |
| Model | Selected groups, Everyone in this tenant | Can use | New models default to Everyone in this tenant (Can use) |
| AIDP knowledge base | Selected groups only | Can view, Can edit | Private by default; without a grant only the creator and users with full scope can use it |

#### Grant Resolution Priority

When accessing a resource, effective permission is resolved in this order:

1. **Creator** or a user holding **full scope** (`full_scope`) of the resource: gets Can edit directly
2. A **Everyone in this tenant** record exists: the action of that record applies
3. A grant matching a user's **direct user group**: the highest action applies (Can edit > Can view > Can use)
4. Otherwise: no access

> Parent and child user group relationships do not affect grant resolution; only direct user groups apply. After a user's group membership changes, access scope is resolved with the latest membership on the next request.

#### Grant Entry and Interaction

- **Entries inside Resource Management**: the shield **Set access** icon button (`ResourceGrantAction`) in the action column of the model, knowledge base, agent, MCP service, and skill lists. The button renders only when all of the following hold: a tenant is selected and the resource ID is valid; non-model resources belong to the current tenant; knowledge bases require `kb:edit` and models require `model:edit`; it is disabled in read-only mode or when the tenant does not allow operations. Model grants can target an explicit tenant; other resources are limited to the current tenant
- **Other entries**: the **Access grants** card on knowledge base details; the **Permissions** step when editing an agent; MCP service details and the Skill create/details dialog; the grant field in the AIDP knowledge base create/edit page
- **Grant dialog**: choose the scope first (Selected groups / Everyone in this tenant / Private), then select user groups in the group tree and set **Can view / Can edit** or **Can use**; supports searching groups, bulk permission assignment, and expanding groups to show covered member counts; parent and child groups are independent and must be selected separately ("Parent groups and subgroups have independent permissions. Select each group and set its permissions separately.")
- **Read-only view**: without edit permission the button becomes **View access**; for Skills the server must also return the can-manage-grants flag, otherwise the grant field is read-only
- **Save and confirmation**: saving refreshes the grant cache; changing knowledge base access may show a second confirmation (for example, making it private, downgrading to read-only, or revoking your own access), and only submits after confirmation
- **Lost access**: if access is already gone when opening knowledge base details, the page shows "You no longer have access to this knowledge base"

#### Default Grants

| Scenario | Default grant |
| --- | --- |
| Create model | Writes **Everyone in this tenant (Can use)** when no grant is provided explicitly |
| Create agent | Without a grant payload, inherits **Can view** for all user groups of the creator; an explicit empty grant keeps it private |
| Create knowledge base | **Private** when no grant is provided; the creator can choose Selected groups or Everyone in this tenant in the **Access** section of the create panel |
| Create MCP service | Written from the create/edit form grant settings; when no grant information is provided, the existing grant is kept |
| Import Skill | No grant is attached on import, so it is private by default; set grants on create or edit |
| Create AIDP knowledge base | Private by default; only Selected groups with Can view / Can edit can be chosen |
| Platform official agent | Read-only for all users of every tenant; cannot be modified or deleted |

#### Behavior of Typical Resources

**Knowledge base**

- Visible only to users holding `kb:view` who can access the knowledge base; a user granted **Can edit** on someone else's knowledge base but whose role lacks `kb:edit` (for example a custom role with view only) gets read-only access at most
- Users with full scope, tenant administrators, and Asset Owners can edit non-private knowledge bases; non-Asset-Owner accounts in the asset owner tenant get read-only access to knowledge bases created by others
- In knowledge base details you can view or modify access, maintain files and chunks, and change the name and summary; modifying access requires edit permission plus the ability to view user groups, or being the creator/editor whose source files are editable
- For a private knowledge base created by a Regular User, the creator can adjust grants through the access card; afterwards only granted users can see it, and if the creator removes themselves, the knowledge base disappears from their list

**Agent**

- If an agent is granted but references a model not granted **Can use**, an ungranted MCP service, or an ungranted Skill, using or copying the agent is restricted; editing that references an ungranted tool or Skill is rejected with a message about ungranted tools or Skills
- Platform built-in official agents carry an **Official** badge and are read-only to all users of the tenant; only the Super Administrator can manage official agent configuration
- Agents in the asset owner tenant are forced read-only for non-Asset-Owner accounts, and prompt content is hidden

**Model**

- Model selection lists are filtered by grant: the creator and users with full model scope always have access; other users can only select models granted **Can use**
- Models default to Everyone in this tenant, so members of the same tenant can use newly created models by default

**MCP service and Skill**

- Visibility and edit rights of MCP services and Skills are resolved from resource grants (creator, full scope, Everyone in this tenant, selected groups)
- MCP service grants also determine whether its tools can be configured for agents; Skills show **View access** when the grant field is read-only
- Installing or copying a Skill from the repository makes it owned by the current user; existing personal copies are not affected when the repository listing is taken down

**AIDP knowledge base**

- Only Selected groups grants are supported; Everyone in this tenant is not available
- The creator and users with full scope of the AIDP knowledge base can edit directly; other users are resolved from `aidp_kb` grant records as Can view / Can edit
- When permission checks fail, the frontend returns corresponding error messages for unauthorized delete, update, and other requests

### 3.3 Resource Space and Review Permissions

Resource Space (`/resource-space`) provides four tabs: Agents, MCP, Skills, and Review Center, and supports switching between **Repository** and **Mine** views (shown when the account can both browse the repository and open its own resources).

| Tab / Capability | Required permission |
| --- | --- |
| Browse Agents / MCP / Skills in **Repository** | Corresponding `agent_market:view`, `mcp_market:view`, `skill_market:view` |
| Open **Mine** for MCP and Skills | Corresponding `mcp:view` or `skill:view` (only MCP and Skills provide this view) |
| Enter the **Review Center** tab | Any view, create, edit, audit, or full scope permission point of any `*_market` |
| Approve or reject listing applications | Corresponding `*_market:audit` (built-in Administrator has it, Developer does not; whether the UI shows the action comes from `allowed_actions` returned by the server) |
| Delete listing records | Corresponding `*_market:delete` |

- The Review Center lists pending, approved, and rejected applications, supports filtering by resource type and review status, and shows application details, submission time, and review comments; review results are pushed to the applicant via in-app notification
- Developers can submit listing applications for agents, MCP services, and Skills, and track their own applications
- After a repository resource is taken down, it is no longer visible to tenant members; installed copies are unaffected

### 3.4 Built-in Role Permission and Menu Summary

The table below shows built-in role permissions and menus from the initial seed (as verified against a local database); migrations and custom roles may cause slight differences in effective values.

| Role | Permission point summary | Visible menus |
| --- | --- | --- |
| **Super Administrator SU** | Holds all permission points and system-reserved permissions (`ops.dashboard:*`, `ops.configuration:*`) at runtime | Home, Ontologies, Observability center, Asset Administrator Resource Management, Resource Management, System configuration, Operations dashboard (plus Workbench, Agent Chat, Automation Tasks fixed for all roles) |
| **Administrator ADMIN** | Model, knowledge base, agent, memory, evaluation, MCP, Skill, tag library, invitation, API key, three markets: view/create/edit/delete/full scope (the three markets also have audit); user and user group: view + full scope | Home, Agent Chat, Workbench, Automation Tasks, Model Configuration, Knowledge Base Configuration, Ontologies, Agent Configuration, Memory Configuration, Agent Evaluation, Resource Space, Resource Management |
| **Developer DEV** | Model view/use; knowledge base, agent, evaluation, MCP, Skill view/create/edit/delete; three markets view/create/edit/delete (no audit); tag library view; user and user group view | Home, Agent Chat, Workbench, Automation Tasks, Knowledge Base Configuration, Ontologies, Agent Configuration, Memory Configuration, Agent Evaluation, Resource Space (no Model Configuration, no Resource Management) |
| **Regular User USER** | Model view/use; knowledge base view/create/edit/delete; agent view; agent market view; MCP view/create/edit/delete; MCP market view/create/edit/delete; skill view; tag library view; user and user group view | Home, Agent Chat, Workbench, Automation Tasks, Knowledge Base Configuration, Ontologies, Memory Configuration |
| **Operations OPS** | Agent, model, MCP, skill, tag library, user, API key, user group, invitation view; operations dashboard read/write; resource inventory view | Operations dashboard, Observability center, Resource Management (plus Workbench, Agent Chat, Automation Tasks fixed for all roles; visiting Home redirects to Operations dashboard) |
| **Asset Owner ASSET_OWNER** | Model, knowledge base, agent, MCP, Skill, evaluation: view/create/edit/delete/full scope (memory view/edit only); agent market and skill market view; MCP market view/create/edit/delete; tag library view/create/edit/delete; user and user group view | Home, Agent Chat, Workbench, Automation Tasks, Model Configuration, Knowledge Base Configuration, Ontologies, Agent Configuration, Agent Evaluation, Resource Space (no Memory Configuration, no Resource Management) |

> Some Administrator and Operations capabilities come from built-in system logic (such as the Operations dashboard, System configuration, and existing operations endpoints). The table reflects visible configuration in the permission and menu tables; both are shown in role details.

### 3.5 User and Resource Permission Comparison

The following table lists default capabilities of built-in roles for common operations. **By grant** means a resource grant is also required; **—** means the capability is not available by default. Permission points are reachable only when the role also has the corresponding menu entry. For example, Regular User holds some MCP and Skill permission points but has no Resource Space or Resource Management menu by default, so those entries are unreachable from the menu.

| Operation | Super Administrator | Administrator | Developer | Regular User | Operations | Asset Owner |
| --- | :---: | :---: | :---: | :---: | :---: | :---: |
| View tenant list / create or delete tenants | ✅ | — | — | — | — | — |
| Enter **Resource Management** | ✅ | ✅ | — | — | ✅ (read-only) | — |
| View user list | ✅ | ✅ | — (personal profile page only) | — (personal profile page only) | ✅ (read-only) | — |
| Edit user roles and user groups | ✅ | ✅ | — | — | — | — |
| Import users in bulk (Excel) | ✅ | ✅ (except default tenant and asset owner tenant) | — | — | — | — |
| Delete users | ✅ | ✅ (cannot delete self, Super Administrator, Asset Owner) | — | — | — | — |
| Reset user passwords | ✅ | ✅ (cannot reset Super Administrator) | — | — | — | — |
| View / create / move / delete user groups | ✅ | ✅ | — (view permission point only) | — (view permission point only) | ✅ (read-only) | — |
| Manage custom roles | ✅ | ✅ (own tenant only) | — | — | — | — |
| Enter **Model Configuration** | — (not in seed menu; permission points still allow API access) | ✅ | — | — | ✅ (Resource Management tab read-only) | ✅ |
| Create / edit / delete models | ✅ | ✅ | — | — | — | ✅ |
| Use models | By grant | By grant | By grant | By grant | — | By grant |
| Create / edit / delete knowledge bases | ✅ | ✅ | ✅ | Create and manage own knowledge bases; can edit those granted **Can edit** | — | ✅ |
| Create / edit / delete agents | ✅ | ✅ | ✅ | — | — | ✅ |
| Create / edit / delete MCP services | ✅ | ✅ | ✅ | — (no menu entry by default) | — | ✅ |
| Create / edit / delete Skills | ✅ | ✅ | ✅ | — (view permission point only) | — | ✅ |
| Enter **Resource Space** | — (not in seed menu) | ✅ | ✅ | — | — | ✅ |
| Enter Review Center and review listing applications | — (not in seed menu) | ✅ (holds audit of all three markets) | Needs market permission to enter Review Center; no audit | — | — | Can only submit MCP listing applications; no audit |
| Manage tenant invitations | ✅ | ✅ | — | — | ✅ (read-only) | — |
| Manage API keys | ✅ | ✅ | — | — | ✅ (read-only) | — |
| Enter System configuration | ✅ | — | — | — | — | — |
| Enter Operations dashboard / Observability center | ✅ | — | — | — | ✅ | — |
| Enter Asset Administrator Resource Management | ✅ | — | — | — | — | — |

> This table is a summary; fine-grained operations follow permission points in role management, and whether a specific resource is visible or editable also depends on resource grants. For example, after an Administrator or Developer creates a resource, they must grant it to user groups via **Set access** before others can see it. The Super Administrator is allowed all permission points at runtime, but menus still come from role menu configuration (the initial seed has no Resource Space entry, for example).

## IV. Configuration and Management

### 4.1 Agent and Knowledge Base Access Settings

Agent and knowledge base access use the unified **Access** component, split into **grant scope** and **action**:

| Grant scope | Available actions | Description |
| --- | --- | --- |
| **Private** | — | Only the creator and users with full scope can use it; no grant to other members |
| **Selected groups** | Can view, Can edit | Grants selected user groups; parent and child groups are independent, select and set each separately; when no group is selected, choose another scope |
| **Everyone in this tenant** | Can view (no edit) | All current and future members of the tenant can view and use it; does not grant edit |
| **Everyone in this tenant** (models) | Can use | All current and future members of the tenant can use the model |

- Agents: choose the scope in the **Permissions** step of Agent Configuration; adjust it from the **Set access** button in the Agent row actions under Resource Management → Agents
- Knowledge bases: set it in the **Access** section of the create panel; adjust it in Resource Management → Knowledge Base or in the **Access grants** card on knowledge base details
- On save, if the change makes you lose access or downgrade to read-only, a second confirmation appears and the change is submitted only after confirmation
- The system records how many users a grant covers

> The legacy **In-group permission** (Private / Read-only / Editable) and **User group** fields have been replaced by the new grant model; existing knowledge base grants were converted during upgrade.

### 4.2 API Key Management

The Super Administrator and tenant administrators can view API credentials of the current tenant under **Resource Management → API Key**; read-only identities holding `api_key:view` (such as Operations) see a masked list in which the API Key column shows `—`.

The list includes the API Key (`—` for read-only viewers), owner (email or username; records without an account are marked **Virtual API Account**), owner role, creator (email/username), created time, last-used time (**Never used** when unused), and total uses.

Supported actions (all require `api_key:create` and appear in the action column only outside read-only mode):

- **Refresh**: opens a confirmation **Refresh this user's API Key?**, invalidates the user's existing valid API key, and generates a new one; the new value appears only in the success dialog and should be copied to a secure credential system immediately
- **Revoke**: opens a confirmation **Delete this user's API Key?** and revokes all valid API keys of the user; external calls that depend on them are affected immediately
- Both confirmations state "This action affects all active API Keys owned by this user."; the page has no create entry, and API users and keys are created through the northbound endpoint `/nb/v1/api-users/batch` (see the [Backend API Reference](../backend/api-reference))

> Refreshing or revoking an API key requires the **Create** permission point; **Edit** or **Delete** alone is not enough, while read-only viewing relies on `api_key:view`.

API keys are sensitive credentials. Do not place real values in screenshots, documentation, logs, conversation metadata, or source repositories; mask keys and real email addresses in documentation screenshots.

### 4.3 Resource Configuration (Resource Denylist)

Tenant administrators maintain resource usage restrictions (the resource denylist) for the tenant under **Resource Management → Resource configuration**. The page shows the hint "Manage this tenant's restrictions. Platform exclusions cannot be removed." and a settings table (setting, description, excluded resources, actions); **View details** opens the **Resource exclusions** drawer.

- **Scope**: the drawer provides local tools, MCP, and Skills tabs (the MCP tab contains MCP services and their tools) with search by name or description; MCP services can be expanded to their tools with parent-child selection, and there is an **Excluded only** switch
- **Effect**: blocked resources do not appear in configuration pickers and are not recommended by NL2Agent; resources blocked at the platform level cannot be unblocked by tenants, while tenant exclusions are retained and take effect again after the global exclusion is removed
- **Blocked resources**: keep their existing bindings and show "This resource has been blocked by an administrator. Once removed, it cannot be added again."; a whole service can be excluded (**Excluded by service**)
- **Save**: changes take effect immediately; if the configuration was updated by someone else, the page shows "Save failed or the configuration changed. Retry, or reload to discard unsaved changes." and reloading discards unsaved changes

### 4.4 Knowledge Base Capacity and Quotas

Nexent supports capacity controls at the platform, tenant, personal, and individual knowledge-base levels. Platform, tenant, and personal quotas are managed by SU or ADMIN; individual knowledge-base quotas can be filled in when creating a knowledge base, and users with `kb:full_scope` can also edit them inline in the shared knowledge base list. Platform capacity constrains allocatable tenant quotas, but does not replace upload-time enforcement.

| Level | Management entry | Scope |
| --- | --- | --- |
| **Platform capacity** | **System configuration → Platform Quota Overview** | Declared platform storage, allocated, used, and remaining allocatable capacity across tenants |
| **Tenant quota** | **Resource Management → Knowledge Base → Shared Knowledge Bases** | Combined storage usage of knowledge bases in a tenant |
| **Personal quota** | **Resource Management → Knowledge Base → Personal Knowledge Bases** | Combined storage usage of all private knowledge bases of a user |
| **Knowledge-base quota** | The **Storage** column under **Resource Management → Knowledge Base → Shared Knowledge Bases**, or **Storage quota** when creating or editing a knowledge base | Storage usage of that knowledge base |

#### Platform Capacity

Super administrators can open [Platform Quota Overview in System configuration](./operations/configuration#platform-quota-overview) to view platform capacity, allocated capacity, actual usage, Elasticsearch physical index, and remaining allocatable capacity. Click **Quota Management** to set or clear platform capacity:

- Platform capacity cannot be lower than the current total allocated tenant quota.
- Clearing platform capacity removes the platform-wide allocation limit, but existing tenant and personal quotas remain effective.
- The allocation ratio is calculated as allocated tenant quota divided by platform capacity; it is not the actual storage utilization.

#### Tenant Quotas and Warnings

Super administrators first select the target tenant in **Resource Management**, then open **Knowledge Base → Shared Knowledge Bases** and click **Allocate Storage**; tenant administrators click **Quota Management** on the same page for their current tenant. The **Tenant Usage** progress bar in the toolbar also shows used / hard quota with a percentage (changing color at thresholds) and opens the same quota dialog when clicked:

- Both GB and MB are supported. Clear the quota and save to delete the limit and restore **Unlimited**.
- A quota cannot be lower than the tenant's current usage; when platform capacity is set, the total allocated quota of all tenants cannot exceed that capacity.
- A tenant quota set by a super administrator becomes SU-managed and is temporarily view-only for tenant administrators; after the super administrator clears it, tenant administrators can manage it again.
- Capacity warnings appear by default at **80%** usage and become critical at **95%**. Tenant administrators can enable or disable warnings and adjust thresholds in quota management; the warning threshold must be lower than the critical threshold.
- The sum of individual knowledge-base quotas can exceed the tenant hard quota, creating **oversubscription**; the page shows a warning, but actual available capacity remains limited by the tenant hard quota.

**Per-knowledge-base quota (inline)**: users with `kb:full_scope` can click the **Storage** cell in the shared knowledge base list to edit it: enter a value, switch between GB and MB, then click ✓ to save or ✗ to cancel. Without a quota the cell shows **Unlimited**; with a quota it shows a usage bar and "usage / quota". Non-admin roles see the actual size read-only.

![Tenant quota management](./assets/resource-management/tenant-quota-allocation.png)

#### Personal Knowledge Base Quotas

After selecting the target tenant, super administrators can switch between **Shared Knowledge Bases** and **Personal Knowledge Bases** just like tenant administrators. Tenant administrators operate within the current tenant. The personal view provides:

- Number of users with personal knowledge bases, total knowledge base count, total usage, and total allocated quota
- Search by username or email, sorting by usage, quota, and other fields, and pagination
- Expand a user to view document count, chunk count, and storage usage of each personal knowledge base
- Set a tenant default personal quota, or an individual quota for a user

An individual quota takes precedence over the tenant default; without an individual quota the default applies; when neither is set the quota is **Unlimited**. An individual quota cannot be lower than the user's current usage. After the default changes, affected users are checked against the new value on their next upload; existing files are not deleted automatically.

![Set the default personal knowledge base quota](./assets/resource-management/personal-default-quota.png)

#### Usage and Limit Handling

Quota checks use the persisted source-file storage ledger; Elasticsearch physical index size is shown as independent observability information. All uploads are constrained by the tenant hard quota; private knowledge base uploads additionally check the uploader's effective personal quota and the knowledge base's own quota. A shared knowledge base's own soft quota is for display and warnings only and is not enforced at upload time (the create panel notes that shared knowledge base quotas are advisory). Once a limit is reached, subsequent uploads are rejected, but historical knowledge bases and files are not deleted as a result; lowering a quota also does not automatically clean up historical data. To continue uploading, delete unneeded files to release capacity, or ask an administrator to adjust the quota at the applicable level.

### 4.5 Tenant Memory Settings

Administrators can control the **tenant automatic memory** switch on the **Memory Settings** tab of Resource Management. The tab is a single card: **Tenant automatic memory** with the hint "Controls automatic memory for all conversations in this tenant." on the left and a switch on the right. The switch controls automatic memory writing and memory consolidation for all conversations in the tenant; when disabled, agents in the tenant no longer save or consolidate memory automatically.

- The tab appears only when the selected tenant is the administrator's own tenant and the user holds `mem.tenant:view`
- The switch is modified by tenant administrators; it is disabled when the server reports it is not editable, and read-only for ordinary users
- Saving shows a loading state and reports failures; loading failures show "Could not load the tenant memory setting."
- Enabled by default when unset

### 4.6 User Management

Administrators and the Super Administrator manage tenant members under **Resource Management → Users**; Operations can only view.

#### Viewing and Filtering

- The toolbar runs left to right: search box (placeholder **Search by email or username**, or **Search username** for CAS accounts), **Import users** button (shown only when the account can manage users and the current tenant is neither the default nor the asset owner tenant), multi-select role filter (placeholder **Role**, collapsing to "Role N" when multiple are selected), multi-select group filter (placeholder **User Group**, tree drop-down), and the **Clear filters** link (disabled without filters)
- The list shows username (display name preferred, falling back to username), email (falls back to username when missing), role tags (first two plus a collapsed count with a hover tooltip), group tags (unresolvable group IDs are dropped and `-` is shown when none resolve), and actions
- The list uses a compact fixed-layout table with 10 rows per page by default and 10/20/50/100 options remembered per table; the action column is hidden without management permission or in read-only mode
- Roles are shown as tags; multiple roles and custom roles display their role names; for managers the role filter options come from assignable roles, while read-only identities build them from roles already present in the list

#### Edit User

Click **Edit** in a user row to modify the user's roles and user groups:

- **Roles**: choose from assignable roles (see below); built-in roles and custom roles are shown as a multi-select, and at least one role is required
- **User groups**: multi-select in the group tree; selected groups are added and existing groups are kept
- The row **Edit** action is disabled for the Super Administrator and Asset Owner; non-super administrators can only manage members of their own tenant
- Removing your own Administrator role is disabled with the message "You cannot remove your own administrator role"; if the tenant would have no active administrator the change is rejected with "A tenant must keep at least one active administrator"
- Adding administrators beyond the **max administrators per tenant** setting shows "The tenant has reached the maximum number of administrators"
- Assignable roles: ordinary built-in roles (Administrator, Developer, Regular User, Operations) and custom roles of the tenant; the Super Administrator and Asset Owner are not assignable; platform API accounts can only be assigned Developer, Regular User, or a custom role
- Concurrent role update conflicts show "Role update conflict. Refresh the list and try again."

#### Delete User

- Members other than yourself, the Super Administrator, and the Asset Owner can be deleted; when management is allowed the table has a checkbox column (yourself, the Super Administrator, and the Asset Owner cannot be selected), and once rows are selected a header bar shows **N selected**, **Clear selection**, and **Delete selected**; at most 500 users can be selected, otherwise "Select up to 500 users." is shown
- Before deletion the impact is shown: the count and details of personal knowledge bases to be deleted (while counting it shows "Counting personal knowledge bases…", and failures report that details are temporarily unavailable); shared knowledge bases are kept
- Users who cannot be deleted are listed with reasons (current account, user not found, not in the selected tenant, Super Administrator, Asset Owner); the deletion does not run in that case
- A tenant can run only one user import or bulk deletion at a time; conflicts show "A user import or bulk deletion is already in progress for this tenant. Try again later."
- The row **Reset password** action is disabled for yourself, the Super Administrator, and the Asset Owner; non-super administrators cannot reset Administrator or Asset Owner passwords; **Delete** is disabled for yourself, the Super Administrator, and the Asset Owner

#### Reset Password

Administrators click **Reset password** in a user row:

1. **Verify administrator identity**: enter your own login password; a wrong password prompts to retry
2. **Set a new password**: enter manually or click **Generate** and copy it (if the clipboard is unavailable, copy manually)

- After reset, existing sessions of the user end and they must change the temporary password at next login
- Enterprise login accounts have no local password and cannot have their password reset
- After verification expires, close the dialog and start again

#### Bulk Import Users (Excel)

Click **Import users**, download the template, fill in the `.xlsx` file, and upload it through three steps: upload file → check content → confirm import:

- **Limits**: `.xlsx` only, up to **500 rows** per import, file no larger than **2 MB** (uncompressed no larger than 16 MB); one import at a time per tenant
- **Template columns**: username, email, role, user group, password; headers must match the template
- **Username**: required for new users, at most 100 characters, cannot contain `@` or special whitespace; kept unchanged on update
- **Email**: required; the system uses email to decide create or update; must be unique within the file
- **Role**: built-in role name/code or custom role ID of the tenant (starting with `R`), comma-separated for multiple; empty means Regular User for new users and keeps existing roles on update
- **User group**: existing user groups with unique names in the tenant, comma-separated; wrap a name containing commas or double quotes in double quotes and double inner quotes
- **Password**: optional for new users (randomly generated when empty); manually entered passwords need at least 8 characters with uppercase, lowercase, and digits, and no more than 1024 UTF-8 bytes; ignored on update
- **Check result**: shows counts of new, updated, and invalid rows; if any row is invalid, fix and re-upload; the whole batch imports only when all rows pass
- **Invalid reasons**: such as invalid email format, duplicate email in the file, email already used by another tenant or account, invalid username, unsupported role, duplicate or unquoted group name, weak password, cannot remove own Administrator role, etc.
- **Batch validation**: after import the tenant must keep at least one built-in Administrator and cannot exceed the administrator limit; check results expire when data changes and must be checked again
- **Import result**: shows new and updated counts; initial passwords are shown only in this result and can be downloaded once within 10 minutes; they are invalid after closing the dialog

#### Login and Registration Fields

- Login supports **email or username**; usernames are globally unique and case-insensitive
- Registration requires email, username, password, and invitation code; the username must be 1 to 100 characters and cannot contain `@`, control characters, or special whitespace
- Passwords need at least 8 characters with uppercase letters, lowercase letters, and digits, and no more than 1024 UTF-8 bytes

### 4.7 User Group Management

Administrators and the Super Administrator maintain tenant user groups under **Resource Management → Groups**; other roles that can enter Resource Management and hold `group:view` (such as Developer and Regular User) can view the group tree, members, and resources granted to the group but cannot modify them.

The tab uses a **left organization tree + right details** layout: the **Group structure** card on the left (title shows the count) and the details panel of the selected group on the right; the top toolbar contains a search box (placeholder **Search group name**), a refresh button, and the primary **Create New Group** button.

#### Group Tree and Hierarchy

- The left side shows the **Group structure** tree with up to **5 levels**; supports creating top-level and child groups, editing names and descriptions, moving, deleting, and bulk operations
- Sibling group names cannot repeat; a name cannot contain `/` and cannot exceed 100 characters; each tenant has at most 1000 user groups by default (configurable via `MAX_GROUPS_PER_TENANT` in System Configuration)
- Nodes show a group icon, direct member count, deduplicated member count including child groups (tooltip "Deduplicated member count including child groups"), a **Level N** tag, and the full path (Location); row actions are new child group, edit, move, and delete
- **Bulk actions mode**: click **Bulk actions** at the top right of the tree to enter edit mode; a hint bar appears with "Tick groups to move or delete them; hold the handle left of a name to drag it to a new level."; nodes show checkboxes and drag handles, blank space becomes the drop target for the top level, and the action bar provides **Move**, **Delete**, and **Clear selection** together with the selected count; click **Done** to exit. Browsing mode only allows selecting nodes and the usual node actions, with no checkboxes or drag handles
- In edit mode, hold the handle to the left of a name to drag a group to a new level; or use **Move** to select a new parent group, which moves child groups together; bulk move offers **Move to top level (no parent group)** and lists the groups that could not be moved

#### Create and Edit Groups

- **Create New Group**: a two-step drawer with the step bar **Create Group → Bind users**. Step 1 enters name, optional description, and optional parent group; step 2 optionally binds users with search, pagination, and a selected count
- **Edit Group**: a dialog to change the name and description
- **Move Group**: the dialog shows the current location and lets you pick a new parent group (the group being moved is disabled), with the hint "Select a new parent group. Its child groups will move together with it."
- **Delete Group**: a confirmation dialog opens. An empty group shows a plain **Delete** button; a group with child groups or members unfolds the cascade impact (child groups to delete and member bindings to unbind), the button becomes **Cascade delete**, and it stays disabled until "I understand this will also delete N child groups and unbind M member bindings" is ticked. If a plain delete is refused because someone joined the group after the dialog opened, the dialog switches in place to the cascade confirmation and refetches the impact. The impact is re-verified right before execution and a changed scope requires ticking the checkbox again; member bindings are counted per row, so a user in several groups counts once per group; after deletion the group's access to resources ends, while the resources themselves remain
- **Bulk delete**: shows the number of selected groups, total groups including child groups, and member bindings to be removed; a confirmation checkbox is required before deletion, which cannot be undone
- The deletion impact comes from a server preview; if the preview fails the page notes that the figures are local estimates, and a changed scope asks for confirmation again

#### Details Panel and Member Management

- **Overview**: group name and description (**No Description** when empty; hover to edit), statistics including total members with child groups, direct members, subgroup members, and child group count
- **Members tab**: titled **Members N**; shows direct members, child group members, and the deduplicated total including child groups
- The members panel toolbar has a search box (placeholder **Search email or name**) with **Reset**, a bulk remove toggle, and **Add member**; in bulk mode it shows the selected count plus **Remove member**, **Clear selection**, and **Done**
- Columns are member name (draggable width), email, roles, groups, and actions (remove); direct members can be removed while child group members are read-only with a tooltip to remove them in their own group; the footer shows "N people", and partial failures loading child group members are reported separately as an incomplete list
- **Add member**: a dialog that selects target groups (searchable) and searches users, showing the selected user count before confirming
- **Resources granted to this group tab**: lists resources of all types granted to the group with their actions; supports searching by resource name and filtering by resource type (knowledge base, AIDP knowledge base, agent, MCP, skill, model)
- After adding or removing members or creating child groups, resource access is resolved from the latest membership on the next request; switching back to the **Groups** tab from another tab re-reads the tree and member counts

### 4.8 Filter and Locate Resources

Use the search and filter controls provided by each list instead of browsing page by page:

| Tab | Search | Filter |
| --- | --- | --- |
| Users | Email or username | Roles (multi-select), user groups (multi-select, tree) |
| Roles | Role name | Type (built-in/custom) |
| Groups | Group name | — (left tree search + right member "Search email or name") |
| Models | — | — (no search or filter toolbar) |
| Knowledge Base (shared) | Knowledge base name | User group |
| Knowledge Base (personal capacity) | User or email | — |
| Agents | Agent name | Status (unpublished/available/unavailable), user group |
| MCP | — | — |
| Skills | Skill name | Source (derived from distinct sources in the data) |
| Invitations | — | Grouped by tenant in the multi-tenant view |

- Group selectors support searching by name; the group tree supports searching by name
- Resource Space supports filtering by ownership (all / created by me / others) or deployment (all / remote link / container / API)

Filters only narrow the resources the current account can already view; they never expand permissions or reveal data from another tenant.

## V. Invitation Code Mechanism

Nexent uses invitation codes to control new user registration. An invitation can assign one or more roles (including custom roles of the tenant); after registration, users receive the roles and join the selected user groups.

For first-time setup of invitation codes and account registration, see the [Invitation Code Guide](./invitation-code.md).

### 5.1 Generating Invitation Codes

- The Super Administrator enters **Resource Management** → selects a tenant → **Invitations**
- Administrators open **Resource Management** → **Invitations** in their own tenant
- Click **Create Invitation** at the top right to open a 600-wide dialog and configure:
  - **Invitation type (roles)**: multi-select built-in roles (Administrator, Developer, Regular User) and custom roles of the tenant, required; asset owner invitations can only be created by the Super Administrator and are offered only in the asset owner context
  - **Invitation code**: optional; empty generates one; only uppercase letters and digits are allowed (input is converted to uppercase and other characters are filtered), and a duplicate check runs asynchronously on blur; must be unique on the site
  - **Usable times**: number input, at least 1; the code becomes unusable when exhausted
  - **User groups**: multi-select in the group tree (shown outside the asset owner invitation context); an administrator invitation without selected groups uses the tenant default user group; if loading the default group fails the dialog says you can select manually
  - **Expiry time**: date picker with past dates disabled; empty means permanent, still limited by the usable times; when editing, clearing the expiry and saving makes it permanent, and the dialog notes "Clear the expiry date and save to remove the time limit."
- Editing an invitation only shows usable times, user groups, and expiry time; roles and invitation type are immutable after creation
- The **Invitations** list shows: code (plain text with a copy button when the viewer can edit, `—` when read-only), invitation type (multiple role tags, compatible with legacy `code_type` mapping), usage (dashboard progress + "Remaining N times"), expiry time (**No expiry** when absent), user groups (tags; unresolved IDs dropped and **No groups** when none resolve), status (Available / Expired / Used up / Disabled with icon tags), and actions (edit, delete confirmation); invitations that grant an administrator role are visible only to the Super Administrator or tenant administrators; the action column is hidden without edit or delete permission
- When no tenant is fixed (multi-tenant view), invitations are grouped by tenant in collapsible panels with independent pagination per group and a "Tenant: name" header; asset owner invitations form their own group titled **Asset Owner Invitations**

> Deployments can control invitation registration with `ENABLE_INVITATION`; when disabled, only administrator invitations can be created and used for registration.

## VI. Practical Examples

This section uses **XX City People's Hospital - Orthopedics Department** as an example to demonstrate how to build a single-department medical intelligent assistant system on the Nexent platform, as well as the workflow of each role in the system.

### 6.1 Overall Architecture Design

#### 6.1.1 Architecture Level Correspondence

In the scenario of XX City People's Hospital, the correspondence between Nexent platform levels and hospital entities is as follows:

| Level | Corresponding Entity | Description |
| --- | --- | --- |
| **Super Administrator** | Hospital Information Center/System Administrator | Manages multiple departments (multiple tenants) of the entire hospital |
| **Single Tenant** | Single Department | Such as: Orthopedics, Cardiology, Surgery |
| **User Groups within Tenant** | Professional groups within the department | Such as: Orthopedics Physician Group, Nursing Group, Rehabilitation Group |
| **Members within User Groups** | Specific medical staff/patients | Such as: Chief Physician of Orthopedics, Charge Nurse, Inpatient |

#### 6.1.2 Definition and Responsibilities of Each Role

| Role | Corresponding Personnel in Orthopedics Tenant | Core Responsibilities | Data Visibility Scope |
| --- | --- | --- | --- |
| **Super Administrator** | Hospital Information Center Administrator | Manages multiple tenants of hospital departments (Orthopedics, Cardiology, Surgery, etc.) | Data of all tenants in the hospital |
| **Administrator** | Chief of Orthopedics | Manages all resources within the Orthopedics tenant (users, roles, groups, agents, knowledge bases, etc.) | All data of this department (this tenant) |
| **Developer** | Chief Physicians and Associate Chief Physicians of Orthopedics Sub-specialties | Creates and edits clinical auxiliary agents, uploads professional materials to knowledge bases | Resources granted within this department; self-created resources are manageable |
| **Regular User** | Resident Physicians, Nurses, Patients | Uses published agents for work assistance, information queries, health education | Resources granted within this department; can create and manage own knowledge bases |

### 6.2 User Scenarios

#### Scenario 1: Hospital Information Center Administrator (Super Administrator Role)

- **User Identity**: Hospital Information Center - System Administrator - Engineer Zhang
- **Role**: Super Administrator
- **Work Requirement**: Manage Nexent platform tenants for all departments of XX City People's Hospital, ensuring normal operation of systems in each department
- **Operation Process in Nexent Platform**:
  1. **Login to System**: Log in to Nexent platform with Super Administrator account
  2. **View Tenant List**: Enter **Resource Management** to view tenants of all hospital departments:
     - Orthopedics Tenant
     - Cardiology Tenant
     - Surgery Tenant
     - Pediatrics Tenant
     - ... (other department tenants)
  3. **Create New Tenant** (e.g., hospital newly opened Rehabilitation Department):
     - Click **Create tenant**
     - Fill in tenant name: "XX City People's Hospital - Rehabilitation Department"
     - Invite the Chief of Rehabilitation Department as the tenant administrator

#### Scenario 2: Chief of Orthopedics (Tenant Administrator Role)

- **User Identity**: Orthopedics - Management - Chief of Orthopedics - Director Liu
- **Role**: Administrator
- **Work Requirement**: Manage all resources within the Orthopedics tenant, create accounts and configure permissions for newly hired spine surgeons
- **Operation Process in Nexent Platform**:
  1. **Login to System**: Log in to Nexent platform with Administrator account
  2. **Enter User Management**: Click **Resource Management** → **Users** tab
  3. **Create New User**:
     - Click **Create Invitation** and configure the Developer role and user groups for this doctor; or upload a filled Excel file with **Import users**
  4. **Assign User Groups**:
     - Edit the doctor's user groups on the **Users** tab so they also join the newly created "Spine Surgery New Group"
  5. **Check Agent Permissions**:
     - Enter the **Agents** tab to view all existing agents in Orthopedics
     - Open **Set access** for "Spine CT Image Analysis Assistant", confirm the scope is **Selected groups**, and set **Can edit** for the Spine Surgery Group
  6. **Manage Knowledge Base**:
     - Enter the **Knowledge Base** tab to view content updates of the Orthopedics knowledge base
     - Approve new materials submitted by doctors (such as new surgical cases and research literature)

#### Scenario 3: Chief Physician of Spine Surgery (Developer Role)

- **User Identity**: Orthopedics - Spine Surgery Group - Chief Physician - Dr. Wang
- **Role**: Developer
- **Work Requirement**: Need an intelligent assistant to help analyze spine CT images and provide surgical plan recommendations
- **Operation Process in Nexent Platform**:
  1. **Login to System**: Register and log in with the invitation code assigned by the hospital, joining the corresponding group
  2. **Enter Agent Development**: Open **Agent Configuration**
  3. **Create New Agent**: Click **Create agent**, name it "Spine CT Image Analysis Assistant"
  4. **Configure Agent Capabilities**:
     - Select "Medical Image Analysis Model" as the base model (only models granted **Can use** can be selected)
     - Associate "Spine Surgery Knowledge Base" as the knowledge source
     - Configure prompts to identify disc herniation, scoliosis, and other lesions
  5. **Set Access**:
     - Grant scope: **Selected groups**, select "Spine Surgery Group"
     - Action: **Can edit** (allows doctors in the same department to modify and improve)
  6. **Publish Agent**: Click **Publish** to put the agent into use
- **Accessible Data**:
  - ✅ Self-created "Spine CT Image Analysis Assistant" agent (editable, versions manageable)
  - ✅ Other agents granted for use (such as "Orthopedics Medication Assistant") (Can view only)
  - ✅ Orthopedics-related knowledge bases (can query; some allow upload of materials)
  - ❌ Data from other tenants (such as Cardiology) (completely isolated)

#### Scenario 4: Orthopedics Inpatient (Regular User Role)

- **User Identity**: Orthopedics - Inpatient Group - Inpatient - Mr. Zhang
- **Role**: Regular User
- **Work Requirement**: After lumbar disc surgery, wants to understand rehabilitation training and post-discharge precautions
- **Operation Process in Nexent Platform**:
  1. **Login to System**: Log in to the Nexent platform patient portal
  2. **Enter Patient Services**: Click **Agent Chat**
  3. **Select Agent**: Click "Orthopedics Rehabilitation Assistant"
  4. **Initiate Consultation**:
     - Input question: "Day 3 after lumbar disc surgery, what rehabilitation training can I do?"
     - The agent provides early-stage rehabilitation videos and guidance based on the Orthopedics Rehabilitation knowledge base
  5. **Schedule Follow-up**: Book a one-month post-discharge outpatient follow-up through the agent
- **Accessible Data**:
  - ✅ "Orthopedics Rehabilitation Assistant" agent (Can view only)
  - ❌ Doctor's diagnostic system (no permission)
  - ❌ Other patients' data (completely isolated)

### Get Help

If you encounter any issues while using the platform:

- 📖 Check the **[FAQ](../quick-start/faq)** for detailed answers
- 💬 Join our [Discord community](https://discord.gg/tb5H3S3wyv) to connect with other users
- 🆘 Contact technical support for professional help
