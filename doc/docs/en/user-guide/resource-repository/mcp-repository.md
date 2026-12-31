# MCP Repository

An MCP service exposes operations from another system as tools for an agent. Open **Resource Space → MCP**. Install a shared service from **Repository**, or open **Mine** to add a service using a URL, container configuration, or OpenAPI specification.

## Install a shared service

1. In **Repository**, search by name, description, or tag. Filter by **Remote Link**, **Container**, or **API**.
2. Open the service to inspect its deployment type, tools, and shared settings. Click **Install**, supply any missing address, credentials, or deployment parameters, and confirm.
3. Find the service in **Mine** and check its enabled and connection states. If the repository shows **Installed**, check the existing configuration in **Mine**.

## Add your own MCP service

Open **MCP → Mine → Add MCP Service**. Choose the option that matches what you have.

| Option | What to prepare |
| --- | --- |
| Add MCP Server | A service URL reachable from Nexent and any required custom headers or bearer token. |
| Add Containerized MCP | Container startup configuration and required environment variables. Port settings depend on the deployment. |
| Add via API | A service URL and an OpenAPI JSON specification for generating tools. |

For a remote service, enter its name, description, URL, and any required credentials. Click **Test connection**. This test does not save the configuration. If the test fails, [check the connection settings](#connection-errors).

After a successful test, click **Next** if prompted, choose **Private**, **Selected groups**, or **Everyone in this tenant**, and confirm. If you see **Save and Add**, click it to save directly.

![Choose Add MCP Server and test the connection](../assets/resource-repository/mcp-add.png)

### Resolve an OpenAPI registration failure

If **Add via API** reports “OpenAPI service registration failed,” the form stays open with your entries. No service is added, and existing services stay unchanged. If you are on **Select User Groups**, click **Back**. Compare **JSON Configuration** with the [ticket system example](../../integration/integration-in/mcp#example-convert-internal-ticket-system-to-mcp), correct the OpenAPI definition, and submit again.

![The error message and retained OpenAPI JSON when adding a service](../assets/resource-repository/mcp-openapi-add-error.png)

When you edit a service added via API, changing its name, URL, custom headers, or OpenAPI definition triggers registration again. If registration fails, the previous configuration stays in effect. Correct the entry in the editor and save again. Changes to the description, tags, or permissions alone do not trigger registration.

![The editor keeps the submitted JSON when registration fails](../assets/resource-repository/mcp-openapi-edit-error.png)

### Change access to an existing service {#edit-access}

1. Open **Resource Space → MCP → Mine**. Click **…** in the upper-right corner of the service card and choose **Edit**. In list view, use the actions menu on the corresponding row.
2. To change only access, leave the connection settings as they are and click **Next** to open **Select User Groups**.
3. [Set the scope and group permissions](./overview#access), click **Save Changes**, then reopen the service to check the saved permissions.

<figure style="position: relative; margin: 16px 0">
  <img src="../assets/resource-repository/mcp-actions.png" alt="More actions on a service under Mine, including Edit, Disable, Apply for listing, and Delete" />
  <svg aria-hidden="true" viewBox="0 0 960 540" style="position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none" fill="none" stroke="#eb252c" stroke-width="1.7">
    <rect x="415" y="109" width="70" height="82" rx="3" />
    <rect x="275" y="188" width="55" height="14" rx="3" />
  </svg>
</figure>

Use **Edit** to change the current service. To let others install a separate service, choose [Apply for listing](#list-mcp).

### Troubleshoot an MCP connection {#connection-errors}

When adding a service, change the settings and click **Test connection** to retry. For an existing service, save your changes first. In **Mine**, click **Health Check** or the current connection status on the service card and confirm that the status changes to **Connected**.

| Message | What to check |
| --- | --- |
| Invalid service URL | Enter the full URL, including `http://` or `https://` and a hostname. |
| Service address unreachable | Verify the domain or IP address. Check that Nexent can resolve the domain and reach the host from its network. |
| Connection refused | Check the port number and confirm the MCP service is running and listening on that port. |
| Protocol or path mismatch | Verify the full endpoint path with the service provider. Examples include `/mcp` and `/sse`. |
| Connection timed out | The service did not respond in time. Check network latency and service load, then retry when the service recovers. |
| Authentication failed | Check that the bearer token is valid and that custom header names and values match the service requirements. |

If you only see **Connection failed**, check the URL, credentials, and certificate, and confirm that the service is running. If you have read-only access, ask someone with edit access to check the settings.

### Container ports and image uploads

Local image upload (`.tar`) is available only when enabled for your deployment. For Kubernetes, ask the deployment administrator to complete the following setup first.

#### Uploading an image on Kubernetes

1. Publish the MCP image to a registry the cluster nodes can access, or preload it under the same image reference on every node eligible to run MCP Pods.
2. Run `sha256sum image.tar` on the exact `.tar` file users will upload. Add the mapping to the Nexent deployment's `.env` and update the deployment so the Config service reads it.

   ```dotenv
   ENABLE_UPLOAD_IMAGE=true
   NEXENT_MCP_KUBERNETES_PRELOADED_IMAGES='{"<tar file SHA-256 as 64 lowercase hex digits>":"registry.example.com/mcp/echo:1.0"}'
   ```

3. Choose the same `.tar` file under **Local Image Upload** and submit it. Nexent looks up the image reference by archive hash and uses that reference to create the Pod. Register a new mapping if a new export produces a different hash.

If you configure `nexent-common.envFiles.rootData` directly in Helm, provide the JSON value encoded as Base64, as required for Helm environment-file data. Use a registry digest in the image reference to pin which version runs.

#### Port Notes

Port behavior is automatically determined by how Nexent itself is deployed:

- **Docker / Kubernetes deployment**: Container ports use a unified default port, automatically allocated and locked by the system, and cannot be modified. Multiple MCP services can reuse the same port without conflicting.
- **Local deployment**: The port is set by the user. A **Recommended Port** button fetches an available port with one click, and port occupancy is automatically detected.

## Verify that an agent can use the tools

1. Check the service card in **Mine**. **Enabled** means the service is turned on. **Connected** means the last connection check succeeded. Open the card to inspect the settings and repeat the check after changing the address or credentials.
2. Open [Agent Configuration](../agent-configuration#edit-agent). Under **Tools**, click **Add a tool**, choose **MCP Service**, and add the tools you need.
3. Enter required parameters and test the tool. Save and debug the agent. Expand the tool call to check its inputs and result.

Within a tenant, you can register the same remote MCP URL under different names. For each run, choose tools under just one of those names across the agent, its subagents, and their skills. Other registrations at that URL do not affect the run.

If a tool is missing, check your access to the service, its enabled state, and whether the tool list is up to date.

If the connection times out during a tool test, [check the MCP connection](#connection-errors). If tool execution times out, check how long the tool takes to run. To avoid duplicate submissions, check whether the external system completed the operation before retrying. For other failures after a successful connection, check the tool parameters and permissions in the external system.

### Edit MCP tool descriptions

Tool names stay as provided and cannot be edited or translated.

With edit permission on the owning MCP service, click the description or edit icon in the tool list to edit the tool description for the current interface language. Descriptions allow up to 2048 characters. Clear the description for the current language and save to fall back to the remaining language or original description; press `Esc` to cancel. The edited description is used in model prompts for that language.

Tools imported through OpenAPI, built-in tools, and local tools do not support description editing. If editing is disabled for a newly discovered tool, refresh the list and confirm that the tool is registered.

## Apply to list an MCP service {#list-mcp}

1. In **Mine**, open **More actions** for a remote or containerized service and select **Apply for listing**.
2. Select at least one setting to share. Depending on the service, you may see the URL, authentication details, custom headers, or container configuration. **Keep personal tokens, keys, and URLs containing private parameters out of shared settings.** Installers supply any missing required values.
3. Add an optional listing note and confirm. Filter by MCP in the [Review center](../resource-management#repository-review) to track the request.

![Select which service settings to share in the listing request](../assets/resource-repository/mcp-share.png)

Delist the service if you have permission and want to stop new installations. To pause the current service, choose **Disable** in **Mine**. Before deleting a service, check which agents depend on it.

## Manage multiple MCP services {#batch}

In **MCP → Mine**, click **Batch actions**. Select individual services or choose **Select current page**. The toolbar shows the total selected. The number beside each action counts the selected services eligible for that action.

![One selected service can be submitted for listing and none can be taken down](../assets/resource-repository/mcp-batch.png)

If **Take Down** shows zero, check whether the services are listed and whether you have permission to delist them. Choose **Take Down** to withdraw a listing. **Delete selected** removes local services and may affect agents that use their tools.
