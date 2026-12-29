# Import users from Excel

Administrators can create accounts and update existing members' roles and groups in the same workbook. To change just one member, you can also [edit the user](./users-and-permissions#edit-user) directly.

## Upload file

1. Open **Resource Management → Users**. Super Administrators must select a tenant first. Import is unavailable in the default tenant and the asset owner tenant.
2. Select **Import users → Download template**. Read the **填写说明与示例** (instructions and example) worksheet. Enter data in **Users**, starting in row 2. The example on the instructions sheet is never imported.
3. Keep the original headers and column order. Save the file as `.xlsx` and drag it into the upload area or click to browse. Each file can contain up to **500 data rows** and must be **2 MB** or smaller.

![Download template in the Upload file step](./assets/users-and-permissions/import-upload.png)

### Create or update

Nexent matches accounts by email. An unused email creates a new account. The email of an existing member in the selected tenant updates that account. Duplicate emails in the workbook and addresses already in use by another tenant are flagged as issues.

| Template column | New account | Existing account |
| --- | --- | --- |
| 用户名 (Username) | Required. Follow the [username rules](./users-and-permissions#login-and-registration-fields) | The existing username stays unchanged, even if you enter another one |
| 邮箱 (Email) | Required. Enter an unused address | Required. Enter the member's current email |
| 角色 (Roles) | Leave blank for the default User role | Leave blank to keep current roles. A populated cell replaces all roles |
| 用户组 (Groups) | Leave blank for no groups | Leave blank to keep current groups. A populated cell replaces all groups |
| 密码 (Password) | Leave blank to generate a password or follow the [password requirements](./users-and-permissions#login-and-registration-fields) | Ignored. To change the password, use [Reset password](./users-and-permissions#reset-password) |

Suppose `chen.yu@example.com` already has the User role. To add Developer while retaining User and create a second account with the default role, fill in the workbook as shown. Leave empty cells blank.

| 用户名 | 邮箱 | 角色 | 用户组 | 密码 |
| --- | --- | --- | --- | --- |
| LinQing | lin.qing@example.com | | | |
| | chen.yu@example.com | USER,DEV | | |

The first row creates an account and generates a temporary password. The second keeps the member's username, groups, and password and assigns both User and Developer. Entering only `DEV` would remove the User role.

### Enter multiple roles or groups

- **Roles**. Separate entries with commas. Enter a built-in role name or code, or the name or ID of a custom role in the selected tenant. For example, if the tenant has a custom role named Test, enter `DEV,Test` to assign Developer and Test.
- **Ambiguous role names**. Custom names are case-sensitive. Built-in codes and role IDs take precedence. Entering `ADMIN` assigns the built-in Administrator role even if a custom role has that name. Use the custom role's ID for conflicting names, names containing commas, or duplicate names.
- **Groups**. Enter unique names of existing groups in the tenant. Separate them with commas. Enclose a name containing commas or double quotes in double quotes and double any quotes inside it. For example, `"Research,Testing",Operations` assigns two groups. If a combination is ambiguous, quote each name separately.

## Review rows

Check the counts for new accounts, updates, and issues. Review each email, role, and group. No accounts have changed yet. If an intended update appears as **Create**, check the spelling of the email address and the selected tenant.

Any row with an issue blocks the entire import. In the example below, two rows share a username. Both are flagged and the valid row has not been imported either.

![Two duplicate usernames, Download rows with issues, and Upload again](./assets/users-and-permissions/import-check.png)

1. Check **Details** for the reason. Select **Download rows with issues** to review just those rows. Apply corrections to the original workbook so that valid rows are included as well.
2. Select **Upload again** and upload the complete corrected file.
3. Verify that no issues remain and check the default role on new accounts. Select **Confirm import**. In the example, each new account now has a unique username.

![Corrected preview with the default User role and Confirm import enabled](./assets/users-and-permissions/import-preview.png)

## Import results

Check the numbers of created and updated accounts and each member's roles. In this example, the first row shows Test and the second shows both Developer and Test.

![Custom role names in Import results](./assets/users-and-permissions/user-import-result.png)

- **New accounts**. Initial passwords are hidden by default. Select the eye icon to reveal a password. Hover over the question mark by the password heading to check the download window. Deliver each password privately through a secure channel and ask members to [change it at first sign-in](./users-and-permissions#change-a-temporary-password-at-sign-in).
- **Updated accounts**. Passwords stay unchanged. After closing the drawer, search by email to verify roles and groups in the user list.

::: warning Save results before closing
Select **Download** within **10 minutes** of a successful import to save the initial passwords. Each batch allows one download. Closing the drawer, reaching the time limit, or downloading the file ends access to the download. Closing the drawer does not undo the import. If a password was lost, reset it for that member.
:::

## Troubleshooting

| Problem | Action |
| --- | --- |
| Duplicate or unavailable username | Choose a distinct username for each new account. Changing capitalization alone is insufficient |
| Unknown role or group | Verify the tenant, role name, and capitalization. Use a role ID for duplicate names and a unique group name |
| Weak password | Check the length, uppercase and lowercase letters, and digits, or leave the new user's password blank to generate one |
| Preview expired or data changed | Upload the full workbook again and review the latest accounts, roles, and groups |
| Import cannot proceed | Resolve all issues, retain your own Administrator role, and check the tenant's administrator limits. If an import or bulk deletion is running in this tenant, wait for it to finish |
