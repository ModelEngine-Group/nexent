# System Configuration

System Configuration is a unified workspace for super administrators (SU). It manages branding, platform storage quota, resource exclusions, and runtime parameters. Runtime parameters are stored in PostgreSQL, and consumers load new values through Redis notifications and periodic refresh, so saving a parameter does not require a service restart.

## Entry and permissions

After signing in to Nexent, select **System Configuration** in the operations area of the left navigation.

- The page is available only to accounts with the **SU** role. OPS and other roles cannot use historical configuration grants to access it.
- Reading system parameters requires the `ops.configuration:read` permission. Saving them requires `ops.configuration:update`.
- If the entry is hidden or an access-denied message appears, ask an administrator to check the account role, menu grant, and configuration permissions.

## Workspace tabs

| Tab | Purpose |
| --- | --- |
| **System Configuration** | Maintain localized branding text, external links, and page logos. |
| **Platform Quota Overview** | View platform capacity, allocated capacity, usage, Elasticsearch physical index size, and remaining allocatable capacity; adjust total platform capacity. |
| **Resource configuration** | Maintain the platform-wide resource denylist for MCP services, tools, and Skills. |
| **System Parameters** | View and edit 38 non-secret runtime settings for resource counts, file sizes, timeouts, scheduling, memory, visibility, and external integrations. |

Each tab uses its own data and save operation. Saving branding, platform quota, or resource exclusions does not submit drafts on the **System Parameters** tab, and saving system parameters does not change branding, storage quota, or resource exclusions.

### Branding

On the **System Configuration** tab, you can maintain the application name, navigation title, subtitle, and page description in Chinese and English, show or hide external links, and upload application, navigation, and home page logos as needed.

1. Edit the text or images you want to update. Subtitle and page description are required.
2. Logos must be PNG or JPG files no larger than 200 KB each.
3. Click **Save**. The page reloads with the new configuration after a successful save.

![Branding on the System Configuration tab](../assets/system-configuration/branding.png)

### Platform Quota Overview

The **Platform Quota Overview** tab displays total platform capacity, allocated capacity, actual usage, Elasticsearch physical index usage, and remaining allocatable capacity. Click **Quota Management** to adjust total platform capacity.

Storage quota is separate from the resource-count limits under **System Parameters**: storage quota manages disk space, while system parameters control resource counts and runtime constraints.

![Platform Quota Overview](../assets/system-configuration/platform-quota.png)

### Resource configuration

The **Resource configuration** tab maintains the platform-wide resource denylist. Blocked MCP services, tools, and Skills cannot be used in configuration and are not recommended by NL2Agent; existing bindings are retained.

1. Search by resource name or description, or switch between **All** and **Excluded only**.
2. Click **Add exclusions** to select MCP services, individual tools, or Skills, and confirm the selection.
3. Click **Save**. A failed save keeps the current selection so you can retry, and **Reload** discards unsaved changes.
4. Click **View details** to inspect a blocked resource and **Remove all** to clear the current exclusions.

![Resource configuration tab](../assets/system-configuration/resource-configuration.png)

## System Parameters

Open the **System Parameters** tab to view each parameter's saved value, allowed range, and description. Current values can differ between environments and are not necessarily the built-in defaults.

![System parameter table](../assets/system-configuration/system-parameters.png)

### Search and inspect

- Search by parameter name, key, or description.
- Filter by **All, Tenants and users, Resource capacity, File upload, Models and MCP, Scheduling and automation, Northbound API, Memory retrieval and dreaming, Page and projection switches, or External integrations**. The count beside each filter is the total number of parameters in that category.
- Enable **Modified only** to show only parameters with unsaved drafts.
- Click **Details** to view the parameter key, category, catalog default, data type, and effective timing.
- Use 10, 20, or 50 rows per page. Searching or changing a filter returns the table to the first page.
- Click the refresh button in the upper-right corner to reread saved database values. Filtering, pagination, and background refresh do not proactively clear drafts. If refresh fails, the loaded configuration and drafts remain editable, and you can retry.

Clicking **Reset to default** in the detail dialog only changes the draft to the catalog default. It does not write to the database until you click **Save changes** and confirm.

![Parameter details and reset to default](../assets/system-configuration/parameter-details.png)

### Edit and save

1. Enter a new value in the **Current value** column or toggle a Boolean parameter.
2. The parameter displays a **Modified** marker and its original value. The bar at the bottom shows the number of unsaved changes.
3. Click **Save changes**. To clear all unsaved drafts instead, click **Discard**.
4. Review the parameter keys, original values, and new values in the confirmation dialog, then click **Confirm save**.
5. After the success message appears, the new values have been committed to PostgreSQL, and consumers will refresh automatically.

Integer parameters must be greater than or equal to 1. Timeout parameters must be finite numbers greater than 0, in seconds. Boolean parameters can only be on or off. Invalid values block submission, and a batch is never partially saved.

Drafts are retained after a failed save so you can correct the problem and retry. Edits made while another save is in progress also remain as new unsaved drafts and require a separate save. When unsaved changes exist, leaving the page, using browser Back or Forward, reloading, or closing the page triggers a confirmation prompt.

### How changes take effect

- Each save submits only changed parameters. After the database transaction commits, consumers obtain a new snapshot through Redis notifications and periodic refresh without a restart.
- **A successful save confirms the database commit, not an application acknowledgement from every service.** If Redis notification is unavailable, the page displays a degraded-notification warning. The saved values are not rolled back; consumers rely on periodic refresh instead.
- Operations already in progress continue using the values captured when they started. New operations use the updated values at the effective timing shown in each parameter's details.
- Lowering a count limit does not retroactively delete existing tenants, conversations, or other resources, but subsequent create operations are checked against the new limit.

## Parameter catalog

The defaults below come from the current system parameter catalog. The **Current value** column always reflects the saved database value.

### Tenants and users

| Parameter key | Description | Default | Effective timing |
| --- | --- | --- | --- |
| `MAX_TENANT_COUNT` | Maximum tenants that can be created on the platform; lowering it does not affect existing tenants | 100 tenants | Next tenant creation |
| `MAX_USERS_PER_TENANT` | Maximum users allowed in one tenant | 10,000 users | Next user addition |
| `MAX_GROUPS_PER_TENANT` | Maximum user groups that can be created in one tenant | 1,000 groups | Next user group creation |
| `MAX_GROUP_MEMBERS` | Maximum direct members of one user group; lowering it does not remove existing members | 1,000 users | Next time a member is added to a group |
| `MAX_ADMINS_PER_TENANT` | Maximum administrator role seats in one tenant | 1,000 people | Next role change |

### Resource capacity

| Parameter key | Description | Default | Effective timing |
| --- | --- | --- | --- |
| `MAX_KNOWLEDGE_BASES_PER_TENANT` | Maximum knowledge bases a tenant can create or join | 10,000 knowledge bases | Next knowledge base creation |
| `MAX_KNOWLEDGE_BASES_PER_USER` | Maximum knowledge bases a user can own | 10 knowledge bases | Next knowledge base creation |
| `MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER` | Maximum privileged knowledge bases a user can hold | 1,000 knowledge bases | Next knowledge base creation |
| `MAX_CONVERSATION_TURNS` | Maximum interaction turns allowed in one conversation | 100 turns | Next conversation turn |
| `MAX_CONVERSATIONS_PER_USER` | Maximum conversations a user can retain; lowering it does not delete existing conversations | 1,000 conversations | Next conversation creation |
| `MAX_MCP_SERVICES_PER_TENANT` | Maximum MCP services a tenant can connect | 1,000 services | Next MCP service connection |
| `MAX_SKILLS_PER_TENANT` | Maximum Skills a tenant can own | 1,000 Skills | Next Skill creation |

### File upload

| Parameter key | Description | Default | Effective timing |
| --- | --- | --- | --- |
| `MAX_KNOWLEDGE_FILE_SIZE_MB` | Maximum size of a single knowledge file | 100 MB | Next upload |
| `MAX_EVALUATION_SET_FILE_SIZE_MB` | Maximum size of a single evaluation set file | 20 MB | Next upload |
| `MAX_SKILL_UPLOAD_SIZE_MB` | Maximum size of a single Skill upload package | 10 MB | Next upload |

Increasing an application file-size limit does not automatically raise external limits in the gateway, reverse proxy, or storage service. Check the request-size limits of those components during deployment.

### Models and MCP

| Parameter key | Description | Default | Effective timing |
| --- | --- | --- | --- |
| `MCP_REQUEST_TIMEOUT_SECONDS` | Timeout for establishing an MCP connection and completing the initialization handshake | 10 seconds | Next MCP connection |
| `RUNTIME_MCP_TOOL_TIMEOUT_SECONDS` | Maximum execution time for a single MCP tool call | 60 seconds | Next tool call |
| `RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS` | Maximum execution time for parallel tool orchestration | 120 seconds | Next orchestration run |
| `LLM_INCLUDE_LOGPROBS` | Return log probabilities for each token in model responses for evaluation and debugging | Off | Next model binding |

### Scheduling and automation

| Parameter key | Description | Default | Effective timing |
| --- | --- | --- | --- |
| `AGENT_AUTOMATION_POLL_INTERVAL_SECONDS` | How often Management scans for due automation tasks; shorter intervals improve timeliness but increase database load | 5 seconds | Next scheduler cycle |
| `AGENT_AUTOMATION_MAX_CONCURRENT_RUNS` | Maximum automation tasks Management runs at once; raising it increases model and tool resource usage | 2 tasks | Next scheduler cycle |
| `AGENT_AUTOMATION_LEASE_SECONDS` | Lease lifetime for an automation run; it should cover the task duration because a value that is too short can cause duplicate claims | 120 seconds | Next scheduler cycle |
| `AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS` | Maximum time the scheduler waits for in-progress automation tasks to finish during shutdown | 30 seconds | Next scheduler cycle |
| `DREAMING_SCHEDULER_POLL_SECONDS` | How often Management scans for queued memory-dreaming tasks | 5 seconds | Next scheduler cycle |
| `DREAMING_SCHEDULER_LEASE_SECONDS` | Lease lifetime for a memory-dreaming task, preventing duplicate execution across instances | 120 seconds | Next scheduler cycle |
| `DREAMING_SCHEDULER_MAX_CONCURRENCY` | Maximum memory-dreaming tasks Management runs at once | 2 tasks | Next scheduler cycle |
| `AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS` | Execution limit for automation tasks without an explicit timeout; Management and Runtime read the same value | 1,800 seconds | Next automation task |
| `AGENT_AUTOMATION_MIN_INTERVAL_SECONDS` | Shortest interval allowed for recurring tasks; Management and Runtime read the same value during creation and validation | 5 seconds | Next automation validation |

### Northbound API

| Parameter key | Description | Default | Effective timing |
| --- | --- | --- | --- |
| `NORTHBOUND_IDEMPOTENCY_TTL_SECONDS` | Retention time for northbound idempotency keys; Management and Runtime share the same value | 600 seconds | Next northbound request |

### Memory retrieval and dreaming

| Parameter key | Description | Default | Effective timing |
| --- | --- | --- | --- |
| `MMR_LAMBDA` | Balance between relevance and diversity during result re-ranking; 0 favors diversity and 1 favors relevance, and Management and Runtime share the value | 0.7 | Next memory retrieval |
| `MMR_CANDIDATE_TOP_K` | Number of memory candidates entering diversity re-ranking | 10 items | Next memory retrieval |
| `MMR_FINAL_TOP_K` | Number of memories retained for context after re-ranking; it cannot exceed the candidate count | 5 items | Next memory retrieval |
| `MMR_DUPLICATE_THRESHOLD` | Candidates whose similarity reaches this threshold are treated as duplicates and removed | 0.92 | Next memory retrieval |
| `MEMORY_TOKEN_BUDGET` | Token limit for memory content injected into the prompt; Management and Runtime share the value | 2,000 tokens | Next memory retrieval |
| `RECENCY_HALF_LIFE_DAYS` | Half-life in days used when calculating memory recency scores | 14 days | Next memory-dreaming run |

### Page and projection switches

| Parameter key | Description | Default | Effective timing |
| --- | --- | --- | --- |
| `HIDE_HOME_PAGE` | When enabled, the frontend hides the home-page entry the next time it reads tenant configuration | On | Next tenant configuration request |
| `TAG_DOCUMENT_PROJECTION_ENABLED` | When enabled, document tag changes are projected to the retrieval engine | On | Next document tag change |

### External integrations

| Parameter key | Description | Default | Effective timing |
| --- | --- | --- | --- |
| `A2A_AGENT_INVOCATION_TIMEOUT_SECONDS` | Maximum time Management waits for an external A2A agent; coordinate it with the other runtime timeouts | 900 seconds | Next A2A call |

## Change considerations

- The System Parameters tab manages only the 38 non-secret settings listed above. It does not manage passwords, keys, or other deployment environment variables.
- Versioned database migrations seed built-in defaults for missing parameters without overwriting saved values.
- An upgrade writes these parameters before the initialization SQL runs: a parameter explicitly set in `.env` takes the environment value, an unset one takes the built-in default, and the later SQL never overwrites them. Each parameter is imported at most once, a value already changed on the page always wins, and the import never rewrites `.env` or Secrets. Parameters added by a later batch join the import on the next upgrade start.
- An invalid `.env` value for one parameter, such as a decimal or a non-numeric string for an integer parameter, falls back to the built-in default for that parameter only, and the other parameters are imported normally. The startup log names the parameter; correct it on the page.
- After the import these parameters are owned by this page and the environment variables of the same name no longer apply; unmanaged parameters stay environment driven. A failed import never blocks startup and is retried on the next start.
- Before changing resource limits, file sizes, or timeouts, assess current resource counts, upstream gateway limits, downstream service capacity, and network conditions. Avoid unnecessarily large changes.
- The page currently provides neither automatic parameter recommendations nor per-service application acknowledgements. Use relevant service logs and subsequent operation results to verify actual runtime behavior.

[Back to Operations Management](../monitor)
