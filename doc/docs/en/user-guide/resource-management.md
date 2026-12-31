# Resource Management

This page explains Nexent's role system, data visibility, and resource permissions, including API key management, personal knowledge-base capacity, and common resource filters. For managing users, user groups, custom roles, and resource grants, see [Users and Permissions](./users-and-permissions).

⚠️ **Important Note**: When deploying v1.8.0 or later for the first time, Nexent creates the `suadmin@nexent.com` super administrator account with the default password `Nexent@123` and displays it in the terminal after successful creation. Override it before the first deployment with `NEXENT_SUPER_ADMIN_PASSWORD`; an offline package launched with `--config` uses the interactively entered password instead and does not display it.

## 📋 Page Navigation

- [I. Role System](#i-role-system) - Definitions and responsibilities of four core roles
- [II. Tab Access Permissions](#ii-tab-access-permissions) - System pages accessible to each role
- [III. Resource Permission Comparison](#iii-resource-permission-comparison) - Detailed operation permissions for various resources
- [IV. Permission Configuration](#iv-permission-configuration) - Agent and knowledge-base permissions, API keys, and capacity management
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
- A user can belong to multiple user groups
- The visibility of resources such as knowledge bases and agents within a tenant is controlled through user groups

![Tenant and User Group Relationship](./assets/user-management/tenant-usergroup.png)

### 1.3 User Roles

Includes the following four core roles:

| Role                    | Responsibility Description                                                                          | Applicable Scenarios                         | Role Notes                                                                                                                                                    |
| ----------------------- | --------------------------------------------------------------------------------------------------- | -------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Super Administrator** | Can create **different tenants** and manage all tenant resources                                    | Platform operation and maintenance personnel | There is only one Super Administrator in Nexent. It is created during the first deployment, and its password can be preset through the deployment environment |
| **Administrator**       | Responsible for **intra-tenant** resource management and permission allocation                      | Department managers, tenant leaders          | A tenant can have multiple administrators, who can only be invited by the Super Administrator                                                                 |
| **Developer**           | Can create and edit agents, knowledge bases, and other resources, but has no management permissions | Developers, product managers                 | A tenant can have multiple developers who can belong to multiple user groups within the tenant, invited by administrators and the Super Administrator         |
| **Regular User**        | Use published agents and manage personal knowledge bases | Employees, business personnel                | A tenant can have multiple regular users who can belong to multiple user groups within the tenant, invited by administrators and the Super Administrator      |

#### 1.3.1 Super Administrator

The Super Administrator is responsible for the overall operation and maintenance of the platform. They can create tenants and participate in user permission management within each tenant, but cannot use agents.

- ✅ Can manage personnel and permissions for all tenants
- ✅ Can view platform-wide monitoring and operation data
- ❌ Cannot directly view specific business data (such as agent conversation content, knowledge base documents, etc.)
- ❌ Cannot create and use agents, knowledge bases, etc.

#### 1.3.2 Administrator

Administrators manage resources and users within their tenant.

- ✅ Can manage all users and user groups within the tenant
- ✅ Can manage agents, shared knowledge bases, and MCP services within the tenant
- ❌ Cannot access data from other tenants

#### 1.3.3 Developer

The Developer is a technical role within a tenant, responsible for creating and optimizing technical resources such as agents and knowledge bases.

- ✅ Can create agents and knowledge bases and set permissions
- ⚠️ For resources created by others, authorization is required to edit
- ❌ Cannot manage users and user groups within the tenant

#### 1.3.4 Regular User

Regular users can chat with published agents they have access to and maintain their own knowledge bases.

- ✅ Can use authorized agents for conversations
- ✅ Can view their own usage records and personal information
- ✅ Can create personal knowledge bases and view shared knowledge bases they have access to
- ❌ Cannot create or edit agents

## II. Tab Access Permissions

| Tab                      | Super Administrator | Administrator | Developer | Regular User |
| ------------------------ | :-----------------: | :-----------: | :-------: | :----------: |
| **Home**                 |         ✅          |      ✅       |    ✅     |      ✅      |
| **Agent Chat**           |         ❌          |      ✅       |    ✅     |      ✅      |
| **Quick Setup**          |         ❌          |      ✅       |    ✅     |      ✅      |
| **[Resource Space](#repository-review)**          |         ❌          |      ✅       |    ✅     |      ❌      |
| **Agent Development**    |         ❌          |      ✅       |    ✅     |      ❌      |
| **Knowledge Base**       |         ❌          |      ✅       |    ✅     |      ✅      |
| **Monitoring**           |         ✅          |      ✅       |    ✅     |      ❌      |
| **Model Management**     |         ❌          |      ✅       |    ✅     |      ❌      |
| **Memory Management**    |         ❌          |      ✅       |    ✅     |      ✅      |
| **Personal Information** |         ❌          |      ✅       |    ✅     |      ✅      |
| **Tenant Resources**     |         ✅          |      ✅       |    ❌     |      ❌      |

## III. Resource Permission Comparison

The tables show which actions each built-in role supports. Also check the [grant on the specific resource](./users-and-permissions#resource-grants). For example, a developer with only **View** on an agent cannot edit that agent.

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

> New models are available to the tenant by default. Administrators can [limit model use to selected groups](./model-configuration#model-access). Members of the same tenant may see different choices.

### 3.3 Knowledge Base Permissions

| Operation                                    | Super Administrator | Administrator |         Developer          | Regular User |
| -------------------------------------------- | :-----------------: | :-----------: | :------------------------: | :----------: |
| **View Knowledge Base List**                 |         ✅          |      ✅       | 🟡 Self-created/Authorized |      🟡 Own or shared |
| **View Knowledge Base Details**              |         ❌          |      ✅       | 🟡 Self-created/Authorized |      🟡 Own or shared |
| **View Knowledge Base Summary**              |         ✅          |      ✅       | 🟡 Self-created/Authorized |      🟡 Own or shared |
| **Create Knowledge Base**                    |         ❌          |      ✅       |             ✅             |      🟡 Private by default |
| **Edit Knowledge Base Name and Permissions** |         ✅          |      ✅       | 🟡 Self-created/Authorized |      🟡 Own editable knowledge bases |
| **Edit Knowledge Base Chunks and Summary**   |         ❌          |      ✅       | 🟡 Self-created/Authorized |      🟡 Own private knowledge bases |
| **Delete Knowledge Base**                    |         ✅          |      ✅       | 🟡 Self-created/Authorized |      🟡 Own private knowledge bases |
| **Upload/Delete Files**                      |         ❌          |      ✅       | 🟡 Self-created/Authorized |      🟡 Own private knowledge bases |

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

In **Resource Space → MCP**, your role determines which actions you can perform. Each service has its own access settings. Groups in the same tenant can have different permissions.

| Situation | What to check |
| --- | --- |
| A listed service is visible but its tools are missing when configuring an agent | Look for an available service in **Mine**. If it is already connected, ask the manager to check [service access](./resource-repository/mcp-repository#edit-access). |
| You can use a service but cannot edit it | Check your role’s MCP editing permission and your access to that service. **View** alone does not let you change settings. |
| Group members can use the service but others cannot install it | Group access and listing are separate. To make the service installable, [apply for listing](./resource-repository/mcp-repository#list-mcp) and check the review result. |

### 3.6 Track and review listing requests {#repository-review}

Open **Resource Space → Review center**. Search by name or filter by resource type and review status. This page shows requests you can view for [agents](./resource-repository/agent-repository), [MCP services](./resource-repository/mcp-repository), and [skills](./resource-repository/skill-repository).

![Filter requests by resource type and review status](./assets/resource-repository/review-filter.png)

| Status | What the applicant can do next |
| --- | --- |
| Pending | Select the name to check the details. To cancel your own request, select **Withdraw** in the **Actions** column and confirm. |
| Approved | Select **View details** to check the request. To remove a listing you have permission to manage, find it in the corresponding repository category, select **Take down**, and confirm. |
| Rejected | Read the review comments, edit the resource, and submit a revised request. |

Withdrawing removes the request from the review list. Any published version stays available, and you can submit a new request. You cannot withdraw an approved or rejected request.

![Withdraw a pending request from the Actions column](./assets/resource-repository/review-withdraw.png)

After you take down a listing, it disappears from the repository. The review stays **Approved** and its details remain available.

**Approving or rejecting a request** requires review permission for that resource type. Open a pending request, check the details, select **Approve** or **Reject**, add an optional comment, and confirm. If the request has changed or another reviewer has processed it, check its latest status before taking further action.

Viewing a request does not grant review permission. If only **View details** is available, check the request status and your review permission for that resource type. For a missing tab, check your permissions and tab visibility settings. See [Find and share resources](./resource-repository/overview) for the available views.

## IV. Permission Configuration

In **Resource Management**, click the **Set access** shield on the row for a model, knowledge base, agent, MCP service, or skill. See [Resource Grants](./users-and-permissions#resource-grants) for defaults, selection across pages, and revoking access.

### 4.1 Agent Permission Settings

New agents grant **View** to the creator's groups by default. To let another group use an agent, select that group under [Permissions](./agent-configuration#agent-access) and check that the agent is published. Give **Edit** to groups that also maintain the draft.

### 4.2 Knowledge Base Permission Settings

New knowledge bases are **Private** by default. To share documents, open [Access permissions](./knowledge-configuration#set-access-permissions) and choose **Selected groups** or **Everyone in this tenant**. Creators keep access even if they only grant access to other groups. Other editors should check whether a change will remove their own access.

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

### 4.6 Filter and Locate Resources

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
| **Super Administrator** | Hospital Information Center Administrator | Manages tenants for hospital departments | Administrative information across tenants, excluding personal knowledge base documents |
| **Administrator** | Chief of Orthopedics | Manages members and resources in the Orthopedics tenant | Members, agents, and shared knowledge bases in this tenant |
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
  2. **Invite the doctor**. [Create an invitation](./invitation-code) under **Resource Management → Invitations**. Select Developer and the initial group.
  3. **Verify registration**. After the doctor registers, search by email or username under **Resource Management → Users**.
  4. **Assign groups**. Select [Edit](./users-and-permissions#edit-user), keep the existing group selected, add Spine Surgery New Group, and confirm.
  5. **Check Agent Permissions**:
     - Open **Resource Space → Agents** to find shared Orthopedics templates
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
  5. **Set permissions**
     - Under **Permissions**, choose **Selected groups**, check Spine Surgery Group, and choose **Edit** so doctors with editing rights can maintain the agent together.
     - In the Spine Surgery Knowledge Base, open **Access permissions** and grant the group **View** so its members can retrieve documents in chat.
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
