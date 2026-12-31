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

Decide who needs to use a resource and who needs to maintain it. For example, if Finance updates an expense policy and Sales only needs to look it up, give Finance **Edit** and Sales **View** on the knowledge base. Leave the other groups unchecked.

### Choose a grant scope

- **Private** keeps the resource unshared. Use this for personal information or work in progress.
- **Selected groups** lets you choose groups in the tenant. **View** lets members view and use the resource. **Edit** also allows changes within the limits of their roles. Models only offer **Can use**.
- **Everyone in this tenant** gives current and future members access to view and use the resource without granting edit access. The checked groups are a read-only preview. To share with a subset, switch to **Selected groups**.

### Default Grants

| Resource | Default when created | Where to change access |
| --- | --- | --- |
| [Model](./model-configuration#model-access) | Everyone in this tenant for both single and batch additions | Under **Grant scope**, choose everyone or selected groups. If you choose groups and leave all unchecked, only the creator and users who manage all models can use it. |
| [Knowledge base](./knowledge-configuration#set-access-permissions) | Private | Open **Access permissions** during creation or on the details page. |
| [Agent](./agent-configuration#agent-access) | All groups the creator belongs to at creation time get View. With no groups, the agent is private. | Expand **Permissions** in the agent editor. |
| [MCP service](./resource-repository/mcp-repository#edit-access) | Private | Set access at the group selection step. |
| [Skill](./resource-repository/skill-repository#edit-access) | Private | Set access at the group selection step. |
| [AIDP knowledge base](./aidp-knowledge/create#enter-basic-information-and-grant-access) | No group grants | Click **Set access**. Only group grants are available. With no groups selected, only the creator and users who manage all AIDP knowledge bases have access. |

### Grant access to groups {#grant-groups}

1. Open **Resource Management**. Find the model, knowledge base, agent, MCP service, or skill and click the **Set access** shield on its row. If you only see **View access**, contact someone who can manage grants for that resource.
2. Choose **Selected groups**. Search for the groups and select each one. Selecting a parent group does not grant access to its subgroups.
3. Set the permission on each row. For groups that need the same permission, review the group count and the number of people covered, if shown before clicking **Set permissions in bulk**. For models, each selected group gets **Can use**.
4. Click **Save**. Reopen the dialog to verify the scope and permissions. To check direct grants from the group's perspective, open **Resource Management → Groups**, select the group, and search by name under **Resources granted to this group**.

This example shows the same group selector when editing an MCP service. A bulk change applies to both checked groups and leaves the unchecked subgroup `111` unchanged.

<figure style="position: relative; margin: 16px 0">
  <img src="./assets/resource-repository/mcp-access.png" alt="Two selected groups with a child group left unchecked and the bulk View and Edit options" />
  <svg aria-hidden="true" viewBox="0 0 960 540" style="position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none" fill="none" stroke="#eb252c" stroke-width="1.7">
    <rect x="415" y="78" width="199" height="16" rx="3" />
    <rect x="415" y="96" width="537" height="161" rx="3" />
  </svg>
</figure>

::: warning Check which groups a bulk change will affect
The table shows 5 groups per page by default. You can switch to 10 or 20. With no search filter, the header checkbox selects all groups across pages, including collapsed subgroups. With a filter, it only changes the selection for matching groups.

For example, select Finance, search for Sales, then select all matches. Finance stays selected even though it is hidden. **Set permissions in bulk** now changes permissions for both Finance and the matching Sales groups. To change one group, use its row.
:::

Knowledge bases, agents, MCP services, and skills require at least one group under **Selected groups**. To revoke all group grants, choose **Private**. If a knowledge base change would remove your viewing or editing access, review the warning before confirming.

### Troubleshoot access {#check-access}

- **Only some members have access.** Check each member's direct group memberships. The highest grant applies across groups. For example, a member with View in one group and Edit in another gets Edit. Leaving a group does not remove grants from other groups.
- **A member can view but cannot edit.** Check [role permissions](#permission-catalog-and-permission-points). A role with only knowledge base viewing rights cannot edit a knowledge base even if its group has Edit. A skill editor may also lack permission to change grants.
- **The creator still has access after removing their group.** Creators retain access to their own resources. Other members of their group do not gain access through the creator. Broad management permissions also have limits. For example, a custom role with full agent scope does not gain access to other users' private agents through that scope.
- **Chat works but retrieval fails.** Check the caller's knowledge base access as described in [agent permissions](./agent-configuration#agent-access). To let colleagues select tools or skills in their own agents, [grant access to the MCP service or skill](./resource-repository/overview#access) separately.
