# Resource Management

This page explains Nexent's role system, data visibility, and resource permissions, including API key management, personal knowledge-base capacity, and common resource filters.

⚠️ **Important Note**: When deploying v1.8.0 or later for the first time, Nexent creates the `suadmin@nexent.com` super administrator account with the default password `Nexent@123` and displays it in the terminal after successful creation. Override it before the first deployment with `NEXENT_SUPER_ADMIN_PASSWORD`; an offline package launched with `--config` uses the interactively entered password instead and does not display it.

## 📋 Page Navigation

- [I. Role System](#i-role-system) - Four core roles, multi-role rules, and custom roles
- [II. Tab Access Permissions](#ii-tab-access-permissions) - System pages accessible to each role
- [III. Resource Permission Comparison](#iii-resource-permission-comparison) - Resource operation permissions, permission catalog, and resource grants
- [IV. Permission Configuration](#iv-permission-configuration) - Agents, knowledge bases, API keys, capacity, user and group management
- [V. Invitation Code Mechanism](#v-invitation-code-mechanism) - User registration and invitation process
- [VI. Practical Examples](#vi-practical-examples) - Recommendations for permission configuration

## I. Role System

Nexent adopts a Role-Based Access Control (RBAC) model, dividing user scope through the concepts of tenants and user groups:

### 1.1 What is a Tenant?

- A **Tenant** is the top-level resource isolation unit in the Nexent platform, which can be understood as an independent workspace or organizational unit

- Data between different tenants is completely isolated and invisible to each other. Each tenant can independently create agents, knowledge bases, models, MCPs, etc.

- Only the Super Administrator can manage permissions across tenants and invite tenant administrators

### 1.2 What is a User Group?

- A **User Group** is a collection of users within a tenant. User management and permission control can be achieved through user group division
- User groups support a **multi-level organization tree** with up to 5 levels. Sibling groups cannot share a name, and a name cannot contain `/`
- A user can belong to multiple user groups. When a user belongs to several groups, the highest grant among those groups applies
- Visibility of knowledge bases, agents, MCP services, Skills, models, and other resources within a tenant is controlled by **resource grants** maintained through user groups
- Parent and child groups only express organizational ownership: members of a parent group do not automatically receive grants of its child groups, and members of a child group do not inherit grants from its parent group. **Grants on parent and child groups are independent**
- Each tenant has exactly one **default user group**, created with the tenant. Administrator invitations, invitations without selected groups, and API keys without selected groups use it as the default membership

![Tenant and User Group Relationship](./assets/user-management/tenant-usergroup.png)

### 1.3 User Roles

Includes the following four core roles:

| Role                    | Responsibility Description                                                                          | Applicable Scenarios                         | Role Notes                                                                                                                                                    |
| ----------------------- | --------------------------------------------------------------------------------------------------- | -------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Super Administrator** | Can create **different tenants** and manage all tenant resources                                    | Platform operation and maintenance personnel | There is only one Super Administrator in Nexent. It is created during the first deployment, and its password can be preset through the deployment environment |
| **Administrator**       | Responsible for **intra-tenant** resource management and permission allocation                      | Department managers, tenant leaders          | A tenant can have multiple administrators, who can only be invited by the Super Administrator                                                                 |
| **Developer**           | Can create and edit agents, knowledge bases, and other resources, but has no management permissions | Developers, product managers                 | A tenant can have multiple developers who can belong to multiple user groups within the tenant, invited by administrators and the Super Administrator         |
| **Regular User**        | Can only use platform features without creation and editing permissions                             | Employees, business personnel                | A tenant can have multiple regular users who can belong to multiple user groups within the tenant, invited by administrators and the Super Administrator      |

#### 1.3.1 Super Administrator

The Super Administrator is responsible for the overall operation and maintenance of the platform. They can create tenants and participate in user permission management within each tenant, but cannot use agents.

- ✅ Can manage personnel and permissions for all tenants
- ✅ Can view platform-wide monitoring and operation data
- ❌ Cannot directly view specific business data (such as agent conversation content, knowledge base documents, etc.)
- ❌ Cannot create and use agents, knowledge bases, etc.

#### 1.3.2 Administrator

The Administrator is the highest permission role within a tenant, responsible for resource management and user management within the tenant, with full platform functionality.

- ✅ Can manage all users and user groups within the tenant
- ✅ Can view and edit all agents, knowledge bases, and MCPs within the tenant
- ❌ Cannot access data from other tenants

#### 1.3.3 Developer

The Developer is a technical role within a tenant, responsible for creating and optimizing technical resources such as agents and knowledge bases.

- ✅ Can create agents and knowledge bases and set permissions
- ⚠️ For resources created by others, authorization is required to edit
- ❌ Cannot manage users and user groups within the tenant

#### 1.3.4 Regular User

Regular Users only have permission to use agents for conversations.

- ✅ Can use authorized agents for conversations
- ✅ Can view their own usage records and personal information
- ❌ Cannot create or edit agents, knowledge bases

### 1.4 Multi-role and Special Identities

A user can hold multiple ordinary roles (for example, Administrator + Developer) and multiple custom roles at the same time. Functional permissions are the **union** of the permission points of all roles.

| Rule | Description |
| --- | --- |
| **Special identities are exclusive** | The Super Administrator cannot coexist with any other role |
| **Platform API accounts** | Hold a single role only, and only Developer, Regular User, or a custom role; cannot hold Administrator or Super Administrator |
| **Keep at least one role** | Every user needs at least one role; the last role cannot be removed through role management |
| **Administrator floor** | A tenant must keep at least one active Administrator; you cannot remove your own Administrator role; adding administrators cannot exceed the **max administrators per tenant** setting |
| **Multi-role evaluation** | Accounts with multiple roles are evaluated on the union of role permissions; for example, Developer + Administrator grants all Administrator capabilities |

### 1.5 Custom Roles

Besides built-in roles, tenant administrators and the Super Administrator can create **custom roles** for a tenant and grant menus and operations granularly. A custom role is valid only in its tenant, and users assigned the role receive the corresponding menus and permission points. For the full list of permission points, see [Permission Catalog and Permission Points](#_3-7-permission-catalog-and-permission-points).

#### Role Management

Entry: Resource Management → Roles (the tab is visible only to tenant administrators and the Super Administrator).

- **Toolbar**: role name search, refresh, column settings (tick columns to show; role name is required, with **Restore default columns**) and the primary **Create role** button; creating is disabled with the tooltip "Custom role limit reached" once the limit is reached
- **Clearing search**: clicking the clear icon, or deleting the text with Backspace until the box is empty, both drop the applied keyword, return to page 1, and re-query the list — the view never stays on stale search results
- **List**: shows role name, description, type (built-in/custom), member count, creation time, update time, and actions; clicking a role name opens the details drawer; supports filtering by type, sorting by member count/creation time/update time, and dragging column widths; pagination offers 10/20/50 page sizes, quick jump, and a "total N" summary; with 20/50 rows per page the table body scrolls independently inside the table while the toolbar and pagination stay visible, and the body scrolls back to the top after changing page, page size, search, filter, or sort; empty, filtered-empty, load-failed retry, and loading skeleton states are provided
- **Row actions**: bind users, edit, copy, and delete (icon buttons); only custom roles can be edited, bound, or deleted, while built-in roles open as a read-only details view; among built-in roles only **Developer** and **Regular User** can be copied, while Administrator cannot; every custom role can be copied, and the copy is named "original name - Copy"; when that would exceed 50 characters the original name is truncated first so the total stays within the limit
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
- **Unbinding limits**: a user must keep at least one role after unbinding, and unbinding the last role is rejected; the Super Administrator never coexists with custom roles and does not appear in a custom role's member list

## II. Tab Access Permissions

| Tab                      | Super Administrator | Administrator | Developer | Regular User |
| ------------------------ | :-----------------: | :-----------: | :-------: | :----------: |
| **Home**                 |         ✅          |      ✅       |    ✅     |      ✅      |
| **Start Chat**           |         ❌          |      ✅       |    ✅     |      ✅      |
| **Quick Setup**          |         ❌          |      ✅       |    ✅     |      ✅      |
| **Agent Space**          |         ❌          |      ✅       |    ✅     |      ❌      |
| **Agent Market**         |         ❌          |      ✅       |    ✅     |      ❌      |
| **Agent Development**    |         ❌          |      ✅       |    ✅     |      ❌      |
| **Knowledge Base**       |         ❌          |      ✅       |    ✅     |      ❌      |
| **MCP Tools**            |         ❌          |      ✅       |    ✅     |      ❌      |
| **Monitoring**           |         ✅          |      ✅       |    ✅     |      ❌      |
| **Model Management**     |         ❌          |      ✅       |    ✅     |      ❌      |
| **Memory Management**    |         ❌          |      ✅       |    ✅     |      ✅      |
| **Personal Information** |         ❌          |      ✅       |    ✅     |      ✅      |
| **Tenant Resources**     |         ✅          |      ✅       |    ❌     |      ❌      |

## III. Resource Permission Comparison

The following tables show the operation permissions of four roles for various types of resources. Among them:

- **Super Administrator**: Can manage resources for all tenants (cross-tenant)
- **Administrator/Developer/Regular User**: Can only operate resources within their own tenant

### 3.1 User and User Group Permissions

| Operation                 | Super Administrator | Administrator | Developer | Regular User |
| ------------------------- | :-----------------: | :-----------: | :-------: | :----------: |
| **View Tenant List**      |         ✅          |      ❌       |    ❌     |      ❌      |
| **Create/Delete Tenant**  |         ✅          |      ❌       |    ❌     |      ❌      |
| **View User List**        |         ✅          |      ✅       |    ❌     |      ❌      |
| **Edit User Permissions** |         ✅          |      ✅       |    ❌     |      ❌      |
| **Delete User**           |         ✅          |      ✅       |    ❌     |      ❌      |
| **Assign User Group**     |         ✅          |      ✅       |    ❌     |      ❌      |
| **View User Group List**  |         ✅          |      ✅       |    ❌     |      ❌      |
| **Create User Group**     |         ✅          |      ✅       |    ❌     |      ❌      |
| **Edit User Group**       |         ✅          |      ✅       |    ❌     |      ❌      |
| **Delete User Group**     |         ✅          |      ✅       |    ❌     |      ❌      |

### 3.2 Model Permissions

| Operation             | Super Administrator | Administrator | Developer | Regular User |
| --------------------- | :-----------------: | :-----------: | :-------: | :----------: |
| **View Model List**   |         ✅          |      ✅       |    ✅     |      ❌      |
| **Add Model**         |         ✅          |      ✅       |    ❌     |      ❌      |
| **Edit Model**        |         ✅          |      ✅       |    ❌     |      ❌      |
| **Delete Model**      |         ✅          |      ✅       |    ❌     |      ❌      |
| **Test Connectivity** |         ✅          |      ✅       |    ✅     |      ❌      |
| **Use Model**         |         ❌          |      ✅       |    ✅     |      ✅      |

> 💡 **Note**: Models are tenant-level shared resources. All user groups within the same tenant share the same model pool, with no group-level isolation. Administrators uniformly manage model configurations, while developers and regular users can only use configured models.

### 3.3 Knowledge Base Permissions

| Operation                                    | Super Administrator | Administrator |         Developer          | Regular User |
| -------------------------------------------- | :-----------------: | :-----------: | :------------------------: | :----------: |
| **View Knowledge Base List**                 |         ✅          |      ✅       | 🟡 Self-created/Authorized |      ❌      |
| **View Knowledge Base Details**              |         ❌          |      ✅       | 🟡 Self-created/Authorized |      ❌      |
| **View Knowledge Base Summary**              |         ✅          |      ✅       | 🟡 Self-created/Authorized |      ❌      |
| **Create Knowledge Base**                    |         ❌          |      ✅       |             ✅             |      ❌      |
| **Edit Knowledge Base Name and Permissions** |         ✅          |      ✅       | 🟡 Self-created/Authorized |      ❌      |
| **Edit Knowledge Base Chunks and Summary**   |         ❌          |      ✅       | 🟡 Self-created/Authorized |      ❌      |
| **Delete Knowledge Base**                    |         ✅          |      ✅       | 🟡 Self-created/Authorized |      ❌      |
| **Upload/Delete Files**                      |         ❌          |      ✅       | 🟡 Self-created/Authorized |      ❌      |

### 3.4 Agent Permissions

| Operation                 | Super Administrator | Administrator |         Developer          |          Regular User          |
| ------------------------- | :-----------------: | :-----------: | :------------------------: | :----------------------------: |
| **View Agent List**       |         ✅          |      ✅       | 🟡 Self-created/Authorized | 🟡 Authorized Published Agents |
| **View Agent Info**       |         ✅          |      ✅       | 🟡 Self-created/Authorized |               ❌               |
| **Edit Agent Config**     |         ❌          |      ✅       | 🟡 Self-created/Authorized |               ❌               |
| **Manage Agent Versions** |         ✅          |      ✅       | 🟡 Self-created/Authorized |               ❌               |
| **Delete Agent**          |         ✅          |      ✅       | 🟡 Self-created/Authorized |               ❌               |
| **Use Agent Chat**        |         ❌          |      ✅       | 🟡 Self-created/Authorized | 🟡 Authorized Published Agents |

### 3.5 MCP Permissions

| Operation            | Super Administrator | Administrator | Developer | Regular User |
| -------------------- | :-----------------: | :-----------: | :-------: | :----------: |
| **View MCP Tools**   |         ✅          |      ✅       |    ✅     |      ❌      |
| **Edit MCP Tools**   |         ✅          |      ✅       |    ❌     |      ❌      |
| **Add MCP Tools**    |         ✅          |      ✅       |    ✅     |      ❌      |
| **Delete MCP Tools** |         ✅          |      ✅       |    ❌     |      ❌      |

> 💡 **Note**: MCP tools are tenant-level shared resources. All user groups within the same tenant share the same MCP tools, with no group-level isolation. Administrators can add and manage MCP tools, while developers can only add MCP tools.

### 3.6 Skills and repository review

The Agent, MCP, and Skill repositories all adopt a "Repository / Mine / Review Center" three-tab structure:

- **Admins** can use the review centers of all three repositories to review listing applications from developers; the MCP repository review center is also open to the super administrator
- **Developers** can submit listing applications for their own agents, MCP services, and Skills, or publish them to the repositories for other tenant members to copy and use
- Review results are pushed to applicants via in-app notifications
- For detailed repository operations, see [Agent Space](./resource-repository/agent-repository), [MCP Space](./resource-repository/mcp-repository), and [Skill Space](./resource-repository/skill-repository)

### 3.7 Permission Catalog and Permission Points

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

### 3.8 Resource Grants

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
- Users with full scope and tenant administrators can edit non-private knowledge bases
- In knowledge base details you can view or modify access, maintain files and chunks, and change the name and summary; modifying access requires edit permission plus the ability to view user groups, or being the creator/editor whose source files are editable
- For a private knowledge base created by a Regular User, the creator can adjust grants through the access card; afterwards only granted users can see it, and if the creator removes themselves, the knowledge base disappears from their list

**Agent**

- If an agent is granted but references a model not granted **Can use**, an ungranted MCP service, or an ungranted Skill, using or copying the agent is restricted; editing that references an ungranted tool or Skill is rejected with a message about ungranted tools or Skills
- Platform built-in official agents carry an **Official** badge and are read-only to all users of the tenant; only the Super Administrator can manage official agent configuration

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

## IV. Permission Configuration

### 4.1 Agent Permission Settings

| Permission Level                     | Description                                                                                          | Applicable Scenario         |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------- | --------------------------- |
| **Creator Only**                     | Only the creator (and administrators) can view and edit                                              | Personal development agents |
| **Specified User Group - Read Only** | User groups specified in the agent development page can view and publish, but cannot edit or delete. | Department-specific agents  |

<div style="width:50%;">
  <img src="./assets/user-management/agent-permission.png" alt="Agent Permission Settings">
</div>

### 4.2 Knowledge Base Permission Settings

| Permission Level                     | Description                                               | Applicable Scenario         |
| ------------------------------------ | --------------------------------------------------------- | --------------------------- |
| **Private**                          | Only the creator (and administrators) can view and manage | Personal knowledge base     |
| **Specified User Group - Read Only** | Specified user groups can view but cannot edit or delete  | Department knowledge base   |
| **Specified User Group - Editable**  | Specified user groups can view and edit, delete           | Project team knowledge base |

<div style="display: flex; gap: 20px;">
  <img src="./assets/user-management/kb-permission-1.png" alt="Knowledge Base Permission Settings 1" style="width: 45%;">
  <img src="./assets/user-management/kb-permission-2.png" alt="Knowledge Base Permission Settings 2" style="width: 45%;">
</div>

Regular users' knowledge bases are always **Private**. They cannot add user groups or convert a private knowledge base into a shared one. Administrators and developers can select user groups and group permissions when creating a knowledge base.

#### Unified Access Component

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

### 4.3 API Key Management

Tenant administrators can open **Tenant Resources → API Key** to manage credentials for the current tenant. The list includes the API key, user, role, creator, creation time, last-used time, and usage count. Records without an associated email address are marked as **Virtual API Account**.

Available actions include:

- **Refresh**: Invalidates the user's current valid API key and generates a new one. The new value appears only in the success dialog, so copy it immediately to a secure credential system.
- **Delete**: Revokes all valid API keys for that user. External calls that depend on them are affected immediately.

API keys are sensitive credentials. Do not place real values in screenshots, documentation, logs, conversation Metadata, or source repositories. Mask keys and real email addresses in documentation screenshots.

### 4.4 Knowledge Base Capacity and Quotas

Nexent supports capacity controls at the platform, tenant, user, and individual knowledge-base levels. SU and ADMIN users manage platform, tenant, and personal quotas, while users with knowledge-base create or edit permissions set individual knowledge-base quotas. Platform capacity constrains the tenant quota pool, but does not replace upload-time enforcement.

| Level | Management entry | Scope |
| --- | --- | --- |
| **Platform capacity** | **System Configuration → Platform Quota Overview** | Declared platform storage, allocated capacity, actual usage, and remaining allocatable capacity across tenants |
| **Tenant quota** | **Tenant Resources → Knowledge Base → Shared Knowledge Bases** | Combined storage usage of knowledge bases in a tenant |
| **Personal quota** | **Tenant Resources → Knowledge Base → Personal Knowledge Bases** | Combined storage usage of all private knowledge bases owned by a user |
| **Knowledge-base quota** | **Storage Quota** when creating or editing a knowledge base | Storage usage of that individual knowledge base |

#### Platform Capacity

Super administrators can open [Platform Quota Overview in System Configuration](./operations/configuration#platform-quota-overview) to view platform capacity, allocated capacity, actual usage, Elasticsearch physical index usage, and remaining allocatable capacity. Click **Quota Management** to set or clear total platform capacity:

- Platform capacity cannot be lower than the current total allocated tenant quota.
- Clearing platform capacity removes the platform-wide allocation limit, but existing tenant and personal quotas remain effective.
- The allocation percentage is calculated as allocated tenant quota divided by platform capacity. It is not the actual storage utilization percentage.

#### Tenant Quotas and Warnings

Super administrators first select the target tenant under **Tenant Resources**, then open **Knowledge Base → Shared Knowledge Bases** and click **Allocate Storage**. Tenant administrators click **Quota Management** on the same page for their current tenant:

- Both GB and MB are supported. Clear the quota field and save to delete the limit and restore **Unlimited**.
- A quota cannot be lower than the tenant's current usage. When platform capacity is configured, total tenant allocations cannot exceed that capacity.
- A tenant quota set by a super administrator becomes SU-managed and read-only for tenant administrators. After the super administrator clears it, tenant administrators can manage it again.
- Capacity warnings appear at **80%** usage by default and become critical at **95%**. Tenant administrators can enable or disable warnings and adjust these thresholds in Quota Management. The warning threshold must remain below the critical threshold.
- The sum of individual knowledge-base quotas can exceed the tenant hard quota, creating **oversubscription**. The page displays a warning, but actual available capacity remains constrained by the tenant hard quota.

![Tenant quota management](./assets/resource-management/tenant-quota-allocation.png)

#### Personal Knowledge Base Quotas

After selecting a target tenant, super administrators can switch between **Shared Knowledge Bases** and **Personal Knowledge Bases** in the same way as tenant administrators. Tenant administrators work within their current tenant. The personal view provides:

- The number of users with personal knowledge bases, total knowledge-base count, total usage, and total allocated quota
- Search by username or email, sorting by usage or quota, and pagination
- Per-user details including document count, chunk count, and storage usage for each personal knowledge base
- A tenant default personal quota and an optional user-specific quota

A user-specific quota takes precedence over the tenant default. Users without a specific quota use the default, and users with neither setting are **Unlimited**. A user-specific quota cannot be lower than that user's current usage. After the default changes, affected users are checked against the new value on their next upload; existing files are not deleted automatically.

![Set the default personal knowledge-base quota](./assets/resource-management/personal-default-quota.png)

#### Usage and Quota Enforcement

Quota checks use the persistent source-file storage ledger. Elasticsearch physical index size is displayed as independent observability data. Shared knowledge bases are checked against tenant and individual knowledge-base quotas; private knowledge-base uploads also check the uploader's effective personal quota. Once a limit is reached, subsequent uploads are rejected, but existing knowledge bases and files are not deleted as a result. Lowering a quota also does not automatically remove historical data. To continue uploading, delete files that are no longer needed to release capacity, or ask an administrator to adjust the applicable quota.

### 4.5 Tenant memory settings

On the "Memory Settings" tab of Resource Management, admins can control the **tenant automatic memory** switch. This switch controls automatic memory writing and consolidation for all conversations in the tenant; when disabled, agents in the tenant no longer save and consolidate memory automatically.

- The tab appears only when the selected tenant is the admin's own tenant
- The switch is controlled by tenant admins and read-only for users
- It is enabled by default when unset

### 4.6 User Management

Administrators and the Super Administrator manage tenant members under **Resource Management → Users**; read-only identities can only view.

#### Viewing and Filtering

- The toolbar runs left to right: search box (placeholder **Search by email or username**, or **Search username** for CAS accounts), **Import users** button (shown only when the account can manage users and the current tenant is not the default tenant), multi-select role filter (placeholder **Role**, collapsing to "Role N" when multiple are selected), multi-select group filter (placeholder **User Group**, tree drop-down), and the **Clear filters** link (disabled without filters)
- The list shows username (display name preferred, falling back to username), email (falls back to username when missing), role tags (first two plus a collapsed count with a hover tooltip), group tags (unresolvable group IDs are dropped and `-` is shown when none resolve), and actions
- The list uses a compact fixed-layout table with 10 rows per page by default and 10/20/50/100 options remembered per table; the action column is hidden without management permission or in read-only mode
- Roles are shown as tags; multiple roles and custom roles display their role names; for managers the role filter options come from assignable roles, while read-only identities build them from roles already present in the list

#### Edit User

Click **Edit** in a user row to modify the user's roles and user groups:

- **Roles**: choose from assignable roles (see below); built-in roles and custom roles are shown as a multi-select, and at least one role is required
- **User groups**: multi-select in the group tree; selected groups are added and existing groups are kept
- The row **Edit** action is disabled for the Super Administrator; non-super administrators can only manage members of their own tenant
- Removing your own Administrator role is disabled with the message "You cannot remove your own administrator role"; if the tenant would have no active administrator the change is rejected with "A tenant must keep at least one active administrator"
- Adding administrators beyond the **max administrators per tenant** setting shows "The tenant has reached the maximum number of administrators"
- Assignable roles: ordinary built-in roles and custom roles of the tenant; the Super Administrator is not assignable; platform API accounts can only be assigned Developer, Regular User, or a custom role
- Concurrent role update conflicts show "Role update conflict. Refresh the list and try again."

#### Delete User

- Members other than yourself and the Super Administrator can be deleted; when management is allowed the table has a checkbox column (yourself and the Super Administrator cannot be selected), and once rows are selected a header bar shows **N selected**, **Clear selection**, and **Delete selected**; at most 500 users can be selected, otherwise "Select up to 500 users." is shown
- Before deletion the impact is shown: the count and details of personal knowledge bases to be deleted (while counting it shows "Counting personal knowledge bases…", and failures report that details are temporarily unavailable); shared knowledge bases are kept
- Users who cannot be deleted are listed with reasons (current account, user not found, not in the selected tenant, Super Administrator); the deletion does not run in that case
- A tenant can run only one user import or bulk deletion at a time; conflicts show "A user import or bulk deletion is already in progress for this tenant. Try again later."
- The row **Reset password** action is disabled for yourself and the Super Administrator; non-super administrators cannot reset Administrator passwords; **Delete** is disabled for yourself and the Super Administrator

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

Administrators and the Super Administrator maintain tenant user groups under **Resource Management → Groups**; other roles that can enter Resource Management and hold `group:view` can view the group tree, members, and resources granted to the group but cannot modify them.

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

Use the search and filter controls provided by each resource list instead of browsing page by page:

- Search users by username, email, or role.
- Search user-group selectors by group name.
- Filter knowledge bases by name, user group, and other available fields; search the personal-capacity view by user.
- Filter agents, MCP services, and skills by name, status, tag, or scope where available on the current page.

Filters only narrow resources the current account can already view. They do not expand permissions or reveal data from another tenant.

## V. Invitation Code Mechanism

Nexent platform uses an invitation code mechanism to control new user registration, ensuring platform security and controllability.

See the [Invitation Code Guide](./invitation-code.md) for first-time setup, code creation, and registration.

### 5.1 Generating Invitation Codes

- Super Administrators can go to "Tenant Resources" → "Select Tenant" → "Invitation Code"
- Administrators can go directly through "Tenant Resources" → "Invitation Code"
- Click "Create Invitation Code"
- Configure parameters: invitation type (Administrator, Developer, User), invitation code, number of uses, user groups to join, expiration time
- Copy the invitation code and distribute it to relevant personnel

![Invitation Code 1](./assets/user-management/invite-code-1.png)

<div style="width:50%;">
  <img src="./assets/user-management/invite-code-2.png" alt="Invitation Code 2">
</div>

## VI. Practical Examples

This section uses **XX City People's Hospital - Orthopedics Department** as an example to demonstrate how to build a single-department medical intelligent assistant system on the Nexent platform, as well as the workflow of each role in the system.

### 6.1 Overall Architecture Design

#### 6.1.1 Architecture Level Correspondence

In the scenario of XX City People's Hospital, the correspondence between Nexent platform levels and hospital entities is as follows:

| Level                          | Corresponding Entity                             | Description                                                               |
| ------------------------------ | ------------------------------------------------ | ------------------------------------------------------------------------- |
| **Super Administrator**        | Hospital Information Center/System Administrator | Manages multiple departments (multiple tenants) of the entire hospital    |
| **Single Tenant**              | Single Department                                | Such as: Orthopedics, Cardiology, Surgery                                 |
| **User Groups within Tenant**  | Professional groups within the department        | Such as: Orthopedics Physician Group, Nursing Group, Rehabilitation Group |
| **Members within User Groups** | Specific medical staff/patients                  | Such as: Chief Physician of Orthopedics, Charge Nurse, Inpatient          |

#### 6.1.2 Definition and Responsibilities of Each Role

| Role                    | Corresponding Personnel in Orthopedics Tenant                                  | Core Responsibilities                                                                          | Data Visibility Scope                                                              |
| ----------------------- | ------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| **Super Administrator** | Hospital Information Center Administrator                                      | Manages multiple tenants of hospital departments (Orthopedics, Cardiology, Surgery, etc.)      | Data of all tenants in the hospital                                                |
| **Administrator**       | Chief of Orthopedics                                                           | Manages all resources within the Orthopedics tenant (users, agents, knowledge bases, etc.)     | All data of this department (this tenant)                                          |
| **Developer**           | Chief Physicians and Associate Chief Physicians of Orthopedics Sub-specialties | Creates and edits clinical auxiliary agents, uploads professional materials to knowledge bases | Resources authorized within this department; self-created resources are manageable |
| **Regular User**        | Resident Physicians, Nurses, Patients                                          | Uses published agents for work assistance, information queries, health education               | Resources authorized for use within this department; view-only, no editing         |

### 6.2 Example User Work Scenarios

#### Scenario 1: Hospital Information Center Administrator (Super Administrator Role)

- **User Identity**: Hospital Information Center - System Administrator - Engineer Zhang
- **Role**: Super Administrator
- **Work Requirement**: Manage Nexent platform tenants for all departments of XX City People's Hospital, ensuring normal operation of systems in each department
- **Operation Process in Nexent Platform**:
  1. **Login to System**: Log in to Nexent platform with Super Administrator account
  2. **View Tenant List**: Go to the "Tenant Resources" tab to view tenants of all hospital departments:
     - Orthopedics Tenant
     - Cardiology Tenant
     - Surgery Tenant
     - Pediatrics Tenant
     - ... (other department tenants)
  3. **Create New Tenant** (e.g., hospital newly opened Rehabilitation Department):
     - Click "Create Tenant"
     - Fill in tenant name: "XX City People's Hospital - Rehabilitation Department"
     - Invite the Chief of Rehabilitation Department as the tenant administrator

#### Scenario 2: Chief of Orthopedics (Tenant Administrator Role)

- **User Identity**: Orthopedics - Management - Chief of Orthopedics - Director Liu
- **Role**: Administrator
- **Work Requirement**: Manage all resources within the Orthopedics tenant, create accounts and configure permissions for newly hired spine surgeons
- **Operation Process in Nexent Platform**:
  1. **Login to System**: Log in to Nexent platform with Administrator account
  2. **Enter User Management**: Click the "User Management" tab
  3. **Create New User**:
     - Click "Create Invitation Code", configure the group and developer permissions for this doctor
  4. **Assign User Groups**:
     - This doctor also needs to join the subsequently created "Spine Surgery New Group" user group, enter "User Management" to edit
  5. **Check Agent Permissions**:
     - Enter "Agent Space" to view all existing agents in Orthopedics
     - Check if the permission settings for "Spine CT Image Analysis Assistant" are correct (visible and editable to the Spine Surgery Group)
  6. **Manage Knowledge Base**:
     - Enter the "Knowledge Base" tab to check the content update status of the Orthopedics knowledge base
     - Approve new materials submitted by doctors (such as new surgical cases, research literature, etc.)

#### Scenario 3: Chief Physician of Spine Surgery (Developer Role)

- **User Identity**: Orthopedics - Spine Surgery Group - Chief Physician - Dr. Wang
- **Role**: Developer
- **Work Requirement**: Need an intelligent assistant to help analyze spine CT images and provide surgical plan recommendations
- **Operation Process in Nexent Platform**:
  1. **Login to System**: Register account and password with the hospital-assigned invitation code and log in to the corresponding development group
  2. **Enter Agent Development**: Click the "Agent Development" tab
  3. **Create New Agent**: Click "Create Agent", name it "Spine CT Image Analysis Assistant"
  4. **Configure Agent Capabilities**:
     - Select "Medical Image Analysis Model" as the base model
     - Associate "Spine Surgery Knowledge Base" as the knowledge source
     - Configure prompts to train the agent to identify disc herniation, scoliosis and other lesions
  5. **Set Permissions**:
     - Visible User Groups: Select "Spine Surgery Group"
     - Permission Level: Select "Editable" (allows doctors in the same department to modify and optimize)
  6. **Publish Agent**: Click "Publish", the agent is officially put into use
- **Accessible Data**:
  - ✅ Self-created "Spine CT Image Analysis Assistant" agent (editable, version manageable)
  - ✅ Other agents authorized for use (such as "Orthopedics Medication Assistant") (view-only)
  - ✅ Orthopedics-related knowledge bases (queryable, some can upload materials)
  - ❌ Data from other tenants (such as Cardiology) (completely isolated)

#### Scenario 4: Orthopedics Inpatient (Regular User Role)

- **User Identity**: Orthopedics - Inpatient Group - Inpatient - Mr. Zhang
- **Role**: Regular User
- **Work Requirement**: After lumbar disc surgery, wants to understand rehabilitation training methods and post-discharge precautions
- **Operation Process in Nexent Platform**:
  1. **Login to System**: Log in to the Nexent platform patient portal
  2. **Enter Patient Services**: Click the "Start Chat" tab
  3. **Select Agent**: Click "Orthopedics Rehabilitation Assistant"
  4. **Initiate Consultation**:
     - Input question: "Day 3 after lumbar disc surgery, what rehabilitation training can I do?"
     - The agent provides rehabilitation movement videos and guidance suitable for early postoperative period based on the Orthopedics Rehabilitation knowledge base
  5. **Schedule Follow-up**: Schedule a one-month post-discharge outpatient follow-up through the agent
- **Accessible Data**:
  - ✅ "Orthopedics Rehabilitation Assistant" agent (view-only)
  - ❌ Doctor's diagnostic system (no permission)
  - ❌ Other patients' data (completely isolated)

### 💡 Get Help

If you encounter any issues while using the platform:

- 📖 Check the **[FAQ](../quick-start/faq)** for detailed answers
- 💬 Join our [Discord community](https://discord.gg/tb5H3S3wyv) to connect with other users