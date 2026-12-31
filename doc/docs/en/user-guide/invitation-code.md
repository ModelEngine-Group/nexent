# Invitation Code Guide

Invitation codes manage access to the platform. By issuing codes to specific users or teams, administrators can invite them to register and join the platform. Administrators can also assign a role to a code so that users receive the corresponding Administrator, Developer, or Regular User role when they register, making it easier to assign permissions by responsibility. Codes support beta testing, targeted invitations, and phased rollouts, helping teams control who can join and how many users are admitted, identify user sources, and collect feedback. When the service is accessible over the public internet, requiring a code prevents unrestricted registration and helps protect model quotas and server resources. Teams can start with a small group and gradually expand access based on feedback.

Super Administrators can create Administrator, Developer, and Regular User invitation codes for a selected tenant. Tenant Administrators can create Developer and Regular User invitation codes within their own tenant. For a self-hosted deployment, codes are created by administrators of that deployment; you do not need to request one from the official team.

For a new self-hosted deployment, follow all four steps below. Administrators of an existing tenant can start at step 3.

## I. Sign in as the Super Administrator

Open your Nexent deployment and sign in:

- **Email**: `suadmin@nexent.com`
- **Default password**: `Nexent@123` (use the actual password if it was changed during deployment)

> **Note**: The Super Administrator signs in directly and does not need to register or enter an invitation code.

## II. Create a tenant

Open **Resource Management** in the left sidebar, click **+** next to the tenant list, enter a tenant name, and save. Select the tenant you created, or select an existing tenant.

## III. Create an invitation code

After signing in, open **Resource Management**, select the **Invitations** tab, and click **Create Invitation**. The invitation types you can create depend on your role:

- **Super Administrator**: Select a tenant to create Administrator, Developer, or Regular User invitation codes for it.
- **Tenant Administrator**: Create Developer and Regular User invitation codes within your own tenant. You cannot create Administrator invitation codes.

Developers and Regular Users cannot create invitation codes. The invitation type determines the new account's role:

| Role | Description |
| --- | --- |
| **Administrator** | Manage tenant members, user groups, and resources, and develop and use agents |
| **Developer** | Create and configure agents, knowledge bases, and other resources; does not manage tenant members |
| **Regular User** | Use published agents they are authorized to access and maintain their own private knowledge bases |

Configure each field according to your needs:

| Field | Description |
| --- | --- |
| **Invitation Code** | Enter a custom code using letters and numbers, or leave it blank to generate one automatically |
| **Capacity** | The total number of uses allowed; the code becomes unavailable when this limit is reached |
| **Group Names** | Groups that users join when registering with this code, affecting which resources they can access |
| **Expiry Date** | The deadline for using the code; leaving it blank sets no expiry date, but the capacity limit still applies |

After creating the code, copy it to register your own account, or share it with invited users together with your deployment's address.

![Super Administrator invitation code entry point](./assets/user-management/invitation-suadmin.png)

## IV. Register with an invitation code

1. On the site that issued the code, open the sign-in dialog and select **Register now**. Sign out first if you are still signed in as the Super Administrator.
2. Enter your email and a globally unique username, set and confirm a password, and enter the invitation code. Usernames are case-insensitive. See [Login and Registration Fields](./users-and-permissions#login-and-registration-fields).
3. Select **Register**. If you are not signed in automatically, sign in with your email or username and the password you just set.

If an administrator imported your account from Excel, sign in directly with the temporary password and [change it when prompted](./users-and-permissions#change-a-temporary-password-at-sign-in).

The Super Administrator account is for administration. Use the newly registered account for everyday work.

> **Note**: If you enable **Generate tenant admin account immediately** when creating a tenant and the account is created successfully, sign in with that account directly and skip steps 3 and 4.
