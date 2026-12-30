# Users and Permissions

Users, user groups, custom roles, and resource grants are managed from the **Resource Management** page. For the basic role system, see [Resource Management](./resource-management).

## User Management

Open **Resource Management → Users**. If you are a Super Administrator, select a tenant on the left before opening **Users**. Tenant administrators can manage only their own tenant. With view-only access, you can see the list but cannot change accounts.

| Task | Where to start |
| --- | --- |
| Invite someone to register | [Create an invitation](./invitation-code) so the new member can choose a username and password |
| Create accounts or change roles and groups in bulk | Select **Import users** and follow [Import users from Excel](./user-import) |
| Change one member's permissions | Select [Edit](#edit-user) in the member's row |
| Help a member who forgot their password | Select [Reset password](#reset-password) |
| Remove members | [Delete one user or several users](#delete-users) |
| Update your own username or password | Open [Profile](#change-your-username-or-password) from the account menu at the bottom left |

To manage members from an external application, see the [user and tenant administration APIs](../integration/integration-out/northbound-api#user-and-tenant-administration).

### Find a user

1. Search by email or username. Use the email address for an older account that has no username.
2. Filter by role or group. Both filters accept multiple selections. In the example, `+3` represents three more groups. Open the filter to see all selections.
3. If a member is missing, select **Clear filters** and check the tenant and email address.

![Role and group filters and the Clear filters action](./assets/users-and-permissions/users-list.png)

### Edit User

1. Select **Edit** and check the email address. Members change their own username in **Profile**.
2. Select at least one role. You can combine built-in roles and the tenant's [custom roles](#custom-roles). You cannot assign Super Administrator. Platform API accounts can have only Developer, User, or custom roles.
3. Review the selected groups. Keep existing groups selected if the member still needs them. Clear any groups the member should leave.
4. Confirm and check the roles and groups in the updated list.

You cannot edit a Super Administrator or asset owner here, or remove your own Administrator role. Keep at least one active administrator in the tenant and stay within the configured administrator limit.

### Bulk Import Users (Excel)

A single file can create and update accounts. Nexent matches users by email. A blank role gives a new account the **User** role. For an existing member, a blank role or group cell preserves the corresponding assignments. A populated cell replaces the entire set.

See [Import users from Excel](./user-import) for steps and troubleshooting. Only one import or bulk deletion can run in a tenant at a time.

### Reset Password

Resetting a password ends the member's active sessions. You cannot reset your own password or a Super Administrator's password. Tenant administrators cannot reset passwords for other administrators or asset owners. For CAS or OAuth accounts without a local password, contact the enterprise identity provider.

1. Select **Reset password** in the member's row and check the email address.
2. Under **Verify identity**, enter **your own login password** and confirm. If verification expires, close the dialog and start again.
3. Under **Set password**, enter a password that meets the [password requirements](#login-and-registration-fields) or select **Generate password**. Confirm the reset.
4. The temporary password is hidden by default. Use the eye icon to reveal it or **Copy password** to copy it. Copy it before closing the dialog and send it privately to the member through a secure channel.
5. Ask the member to [change the temporary password at the next sign-in](#change-a-temporary-password-at-sign-in).

### Delete Users

::: warning Check personal knowledge bases first
Deleting an account also deletes its unshared personal knowledge bases. Shared knowledge bases are kept. Save any content you need before proceeding. If details are unavailable, cancel and retry later.
:::

| Operation | Select members | Before you confirm |
| --- | --- | --- |
| Delete one user | Select **Delete** in the user's row | Check the account and the names of any personal knowledge bases listed for deletion |
| Delete several users | Select users on the same page and choose **Delete selected** in the table header | Verify the user count and review any personal knowledge bases listed under each owner |

You can select up to 500 users at a time. Changing pages or filters clears the selection. Use **Clear selection** to start over.

You cannot delete the signed-in account, a Super Administrator, an asset owner, or the last active administrator in a tenant. If any user cannot be deleted, the entire batch is rejected. Adjust your selection and try again.

Select **Delete** to confirm. Check the success message and the refreshed list.

### Login and Registration Fields

| Field | Requirements |
| --- | --- |
| Sign-in account | Use an email address or username for local sign-in. Older accounts without a username can still use the original email and password |
| Username | Unique across all tenants, ignoring case. Use 1–100 characters. Do not include `@`, control characters, or special whitespace |
| Password | At least 8 characters with uppercase and lowercase letters and a digit. The UTF-8 limit is 1,024 bytes. For example, `abcd1234` lacks an uppercase letter |

If you received an invitation, [register with the invitation code](./invitation-code#iv-register-with-an-invitation-code). If an administrator imported your account, sign in directly.

### Change a temporary password at sign-in

Members created through Excel must change their initial password at first sign-in. Members whose password an administrator reset must do the same at their next sign-in.

1. Sign in with your email or username and the temporary password.
2. In **Change Password**, enter the temporary password under **Current Password**. Enter a different password and confirm it.
3. Select **Save** to continue. If the current password is rejected, check that you used the latest temporary password from your administrator.

### Change your username or password

Open the account menu at the bottom left and select **Profile**.

- **Username**. Select **Edit** in the basic information section or **Edit Profile** under security settings. Enter the new username and select **Save**. If it is already taken, choose another name. Check your profile and the account menu. You can now sign in with the new username or your original email address.

![The username field in Edit Profile](./assets/users-and-permissions/edit-profile.png)

- **Password**. Select **Change Password** under security settings. Enter your current password, type a different password twice, and select **Save**. If you forgot your current password, ask an administrator to reset it.

![Current Password, New Password, and Confirm Password fields](./assets/users-and-permissions/change-password.png)

## User Group Management

Entry: **Resource Management → Groups**. Administrators and the Super Administrator maintain tenant user groups; other roles holding `group:view` can view the group tree, members, and resources granted to a group but cannot modify them.

The tab shows the organization tree on the left and details on the right: the tree supports search, create, edit, move, delete, and bulk actions; selecting a group shows member statistics, the **Members** list, and **Resources granted to this group** on the right.

Parent and child groups only express organizational ownership; **their resource grants are independent**. When a user belongs to several groups, the highest grant among them applies. Each tenant has exactly one **default user group** (created with the tenant), used by administrator invitations, invitations without selected groups, and API keys without selected groups.

![Group tree and member management](./assets/users-and-permissions/groups-tree.png)

### Group Parameters

| Parameter | Rule |
| --- | --- |
| Depth | Up to **5** levels; moving carries child groups along and the resulting depth cannot exceed the limit |
| Name | Required, up to 100 characters, no `/`; unique among siblings |
| Description | Optional |
| Parent group | Optional; none means top level |
| Limit | At most **1000** groups per tenant by default (configurable via `MAX_GROUPS_PER_TENANT`) |

### Create, Move, and Delete

- **Create**: two steps — name, description, and parent group first, then optional user binding
- **Move**: choose a new parent; child groups move along; bulk move can target the top level
- **Delete**: an empty group confirms directly; a group with children or members requires **cascade deletion** — the dialog lists the child groups to delete and member bindings to unbind, and executes only after the confirmation checkbox is ticked. Bindings are counted per row (a user in several groups counts once per group); the group's resource grants end with it, while the resources themselves remain
- **Bulk actions**: bulk move and bulk delete are supported, with the same checkbox confirmation; deletion cannot be undone

### Member Management

- The member list covers direct and child-group members (name, email, roles, groups) with search, add member, and bulk remove
- Only direct members can be removed here; child-group members are read-only and must be removed in their own group
- The **Resources granted to this group** tab lists granted resources and actions, searchable by name and filterable by resource type
- After membership changes, resource access is resolved from the latest membership on the next request
## Custom Roles

### Multi-role and Special Identities

A user can hold multiple ordinary roles (for example, Administrator + Developer) and multiple custom roles at the same time. Functional permissions are the **union** of the permission points of all roles.

| Rule | Description |
| --- | --- |
| **Special identities are exclusive** | The Super Administrator cannot coexist with any other role |
| **Platform API accounts** | Hold a single role only, and only Developer, Regular User, or a custom role; cannot hold Administrator or Super Administrator |
| **Keep at least one role** | Every user needs at least one role; the last role cannot be removed through role management |
| **Administrator floor** | A tenant must keep at least one active Administrator; you cannot remove your own Administrator role; adding administrators cannot exceed the **max administrators per tenant** setting |
| **Multi-role evaluation** | Accounts with multiple roles are evaluated on the union of role permissions; for example, Developer + Administrator grants all Administrator capabilities |

### Creating and Managing Custom Roles

Besides built-in roles, tenant administrators and the Super Administrator can create **custom roles** for a tenant and grant menus and operations granularly. A custom role is valid only in its tenant, and users assigned the role receive the corresponding menus and permission points. For the full list of permission points, see [Permission Catalog and Permission Points](#permission-catalog-and-permission-points).

Entry: **Resource Management → Roles** (visible only to tenant administrators and the Super Administrator), where you create, edit, copy, and delete roles and bind users. Each tenant can create at most **50** custom roles; role names are up to 50 characters and unique within the tenant; a role with members must have them unbound before deletion.

![Role list](./assets/users-and-permissions/roles-list.png)

### Permission Rules

| Rule | Description |
| --- | --- |
| Full scope (`full_scope`) | Selects all actions of a resource; shown as checked only when every concrete action is checked; not saved on its own |
| Dependency auto-fill | Checking edit, delete, use, etc. auto-selects their dependencies; missing dependencies at save are listed and filled after confirmation |
| Dependency lock | A point depended on by other checked points stays checked and locked until the dependents are unchecked |
| Hidden menus / tabs | Hiding a menu clears all its permissions and other points that depend on them; the hidden state is saved with the role |
| Fixed menus | Workbench, Agent Chat, and Automation Tasks are visible to every role and cannot be hidden |
| Effect timing | Saving refreshes the permission cache immediately; signed-in users of the role are evaluated with the new permissions on their next request |

![Create role and configure permissions](./assets/users-and-permissions/role-create.png)

### Binding and Unbinding Users

Add users of the tenant to a role via **Bind users** in the role list. Binding is additive and existing roles stay; users who already hold the role are skipped. Click the role name or member count to view members and unbind them (custom roles only). A user must keep at least one role, so unbinding the last role is rejected.

## Permission Catalog and Permission Points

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

## Resource Grants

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

### Grant Resolution Priority

When accessing a resource, effective permission is resolved in this order:

1. **Creator** or a user holding **full scope** (`full_scope`) of the resource: gets Can edit directly
2. A **Everyone in this tenant** record exists: the action of that record applies
3. A grant matching a user's **direct user group**: the highest action applies (Can edit > Can view > Can use)
4. Otherwise: no access

> Parent and child user group relationships do not affect grant resolution; only direct user groups apply. After a user's group membership changes, access scope is resolved with the latest membership on the next request.

### Grant Entry and Interaction

| Entry | Location |
| --- | --- |
| Resource Management | The **Set access** row action in the model, knowledge base, agent, MCP service, and skill lists (knowledge bases need `kb:edit`, models need `model:edit`; models can target another tenant, other resources are limited to the current tenant) |
| Knowledge base | The **Access** section of the create panel and the details page |
| Agent | The **Permissions** step of Agent Configuration |
| MCP / Skill | Service details, skill create and details dialogs |
| AIDP knowledge base | The permissions section of the create and edit pages |

- Choose the scope first (selected groups / everyone in this tenant / private), then select groups and set actions; parent and child groups are independent and must be selected separately
- Without edit permission the grant is view-only; a save that removes your own access or downgrades it to read-only asks for a second confirmation

![Set access](./assets/users-and-permissions/resource-grant.png)

### Default Grants

| Scenario | Default grant |
| --- | --- |
| Create model | Writes **Everyone in this tenant (Can use)** when no grant is provided explicitly |
| Create agent | Without a grant payload, inherits **Can view** for all user groups of the creator; an explicit empty grant keeps it private |
| Create knowledge base | **Private** when no grant is provided; the creator can choose Selected groups or Everyone in this tenant in the **Access** section of the create panel |
| Create MCP service | Written from the create/edit form grant settings; when no grant information is provided, the existing grant is kept |
| Import Skill | No grant is attached on import, so it is private by default; set grants on create or edit |
| Create AIDP knowledge base | Private by default; only Selected groups with Can view / Can edit can be chosen |
| Platform official agent | Read-only for all users of every tenant; cannot be modified or deleted |

### Behavior of Typical Resources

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

### Access Component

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

Legacy permission settings (for reference on pre-upgrade versions):

<div style="display: flex; gap: 20px;">
  <img src="./assets/user-management/agent-permission.png" alt="Legacy agent permission settings" style="width: 45%;">
  <img src="./assets/user-management/kb-permission-1.png" alt="Legacy knowledge base permission settings" style="width: 45%;">
</div>
