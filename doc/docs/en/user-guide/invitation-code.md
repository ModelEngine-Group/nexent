# Invitation Code Guide

Invitation codes manage access to the platform. By issuing codes to specific users or teams, administrators can invite them to register and join the platform. A code can assign one or more roles (including built-in roles and custom roles of the tenant), so users receive the corresponding identity and user groups right after registration. Codes support beta testing, targeted invitations, and phased rollouts, helping teams control who can join and how many users are admitted, identify user sources, and collect feedback. When the service is accessible over the public internet, requiring a code prevents unrestricted registration and helps protect model quotas and server resources. Teams can start with a small group and gradually expand access based on feedback.

Super Administrators can create Administrator, Developer, and Regular User invitation codes for a selected tenant, and can also select custom roles of that tenant. Asset Owner invitation codes can only be created by the Super Administrator. Tenant Administrators can create Developer, Regular User, or custom role invitation codes within their own tenant; whether they can create Administrator invitation codes depends on their administrator identity and invitation permissions. For a self-hosted deployment, codes are created by administrators of that deployment; you do not need to request one from the official team.

For a new self-hosted deployment, follow all four steps below. Administrators of an existing tenant can start at step 3.

## I. Sign in as the Super Administrator

Open your Nexent deployment and sign in:

- **Email**: `suadmin@nexent.com` (username login is also supported)
- **Default password**: `Nexent@123` (use the actual password if it was changed during deployment)

> **Note**: The Super Administrator signs in directly and does not need to register or enter an invitation code.

## II. Create a tenant

Open **Resource Management** in the left sidebar, click **+** next to the tenant list, enter a tenant name, and save. Select the tenant you created, or select an existing tenant.

## III. Create an invitation code

After signing in, open **Resource Management**, select the **Invitations** tab, and click **Create Invitation**. The invitation types you can create depend on your role:

- **Super Administrator**: Select a tenant to create Administrator, Developer, or Regular User invitation codes for it, and multi-select custom roles of that tenant. In the Asset Owner context, only Asset Owner invitation codes can be created.
- **Tenant Administrator**: Create Developer, Regular User, or custom role invitation codes within your own tenant; the server checks invitation permissions for Administrator-granting codes.
- **Other roles**: Can create or maintain invitations only when they have both the Resource Management entry and invitation permissions (`tenant.invite:create`, etc.); default Developers and Regular Users do not have these permissions.

The invitation type and roles together determine the identity of a newly registered account:

| Role | Description |
| --- | --- |
| **Administrator** | Manage tenant members, roles, user groups, and resources, and develop and use agents |
| **Developer** | Create and configure agents, knowledge bases, MCP services, Skills, and other resources; does not manage tenant members |
| **Regular User** | Use published agents they are granted access to and maintain their own knowledge bases |
| **Custom role** | A role created by tenant administrators, effective with its configured menus and operations |
| **Asset Owner** | Uses an independent virtual tenant to manage platform-shared assets; can only register with an Asset Owner invitation code and OAuth login |

Configure each field according to your needs:

| Field | Description |
| --- | --- |
| **Invitation type / Roles** | Multi-select built-in roles (Administrator, Developer, Regular User) and custom roles of the tenant; immutable after creation. Asset Owner invitations can only be created by the Super Administrator in the Asset Owner context |
| **Invitation Code** | Uppercase letters and digits only (input is converted to uppercase and other characters are filtered); enter a custom code or leave it blank to generate one automatically; unique on the site and case-insensitive; a duplicate check runs asynchronously on blur |
| **Capacity** | At least 1; the status becomes **Run Out** when exhausted |
| **Group Names** | Groups that users join after registration; multi-select in the group tree. The tenant default group is preselected when creating a code and can be changed. An Administrator invitation without selected groups uses the tenant default group; other invitations without selected groups use the creator's user groups |
| **Expiry Date** | Limits the validity period; blank means permanent, still limited by capacity. When editing, clearing the expiry makes the code permanent after saving |

Notes:

- When editing, only capacity, user groups, and expiry date can be changed; roles and invitation type are immutable after creation and attempts to change them are rejected
- The list shows invitation type, code, usage (including remaining times), status, groups, expiry date, and actions; statuses are **Available**, **Expired**, **Run Out**, and **Disabled**
- Read-only viewers see an empty code; invitations that grant an Administrator role show the full code only to the Super Administrator or tenant administrators
- Only user groups of the target tenant can be selected; when editing, a group that has been deleted is ignored on save
- After creating the code, copy it to register your own account, or share it with invited users together with your deployment's address

Creating invitations needs `tenant.invite:create`, editing needs `tenant.invite:edit`, deleting needs `tenant.invite:delete`, and viewing the list needs `tenant.invite:view`; these points are configured in role management and are held by tenant administrators by default.

![Super Administrator invitation code entry point](./assets/user-management/invitation-suadmin.png)

> **Note**: The deployment parameter `ENABLE_INVITATION` controls invitation registration. When disabled, only Administrator invitation codes can be created and used for registration; the registration dialog shows "Invitation registration is disabled. Contact your system administrator."

## IV. Register with an invitation code

On the same deployment, click **Register now**, fill in email, username, password, and invitation code, and complete registration. If you are still signed in as the Super Administrator, sign out first.

- **Username**: Required, 1 to 100 characters, cannot contain `@`, control characters, or special whitespace; globally unique and case-insensitive. After registration you can sign in with email or username
- **Email**: Used for sign-in and account identification
- **Password**: At least 8 characters with uppercase and lowercase letters and a digit, and no more than 1024 UTF-8 bytes
- **Invitation code**: Enter the code you received; Asset Owner invitations are entered during OAuth login and do not support email/password registration

The Super Administrator account is for administration. Use the newly registered account for everyday work.

> **Note**: If you enable **Generate tenant admin account immediately** when creating a tenant and the account is created successfully, sign in with that account directly and skip steps 3 and 4.
