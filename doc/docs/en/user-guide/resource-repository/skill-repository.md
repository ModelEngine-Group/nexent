---
title: Skills Tab
---

# Skills Tab

A Skill is a core mechanism in Nexent for extending agent capabilities. The **Skills** tab is the entry point in the resource repository (`/resource-space`) for browsing, installing, managing, and reviewing Skills. Each Skill can package tools, configuration, and usage documentation into a reusable unit of capability.

## Table of Contents

- [Skills vs. Tools](#the-relationship-between-skills-and-tools): Understanding the core concepts
- [Tabs, Views, and Permissions](#-tabs-views-and-permissions): Available features by permission point
- [Repository](#-repository): Browse, install, and take down listed Skills
- [Mine](#-mine): Create, edit, batch-manage, and apply to list Skills
- [Review Center](#-review-center): Process Skill listing requests by permission
- [Using Skills](#using-skills): How to use skills in agent development
- [Skill Upload Guide](#skill-upload-guide): SKILL.md format, ZIP structure, special tags, and writing standards
- [NL-to-Skill](#nl-to-skill): Automatically generate skills from natural language descriptions

## The Relationship Between Skills and Tools

In Nexent, **Tools** and **Skills** are two distinct layers. Understanding their differences helps you configure agent capabilities more effectively.

A **Tool** is a single atomic operation the agent can call, such as `read_file` or `tavily_search`. When a tool is enabled for an agent, the LLM searches through the tool list on every turn — meaning even if a tool is completely unnecessary for the current conversation, the LLM still consumes context tokens to "see" it.

A **Skill** bundles the capabilities of multiple tools into a complete workflow, complete with parameter configuration and usage documentation via `SKILL.md`. The LLM does not need to "see" all tools in advance. Based on the user's actual needs, it decides whether to activate a skill. Only when activated does the system load the corresponding toolset — effectively saving Token consumption.

| Dimension | Tool | Skill |
|-----------|------|-------|
| Granularity | Single atomic operation | Bundle of multiple tools + configuration + documentation |
| Token consumption | Occupies context on every turn | Loaded only when activated |
| Parameters | Fixed parameter schema | Customizable parameter templates |
| Distribution | Code-level | ZIP package distribution, plug-and-play |

**Analogy**: Tools are individual items like a screwdriver, hammer, or saw. A Skill is a toolbox — with tools pre-matched for a work scenario and accompanied by usage instructions. Open the right toolbox for the task at hand.

## 👥 Tabs, Views, and Permissions

Since v2.6.1 the resource repository merges the former **Agent Repository**, **MCP Repository**, and **Skill Repository** into one page with four fixed tabs: **Agents / MCP / Skills / Review Center**. The **Skills** tab has **Repository / Mine** views; there is no separate **My Skills** tab. Visible tabs and views are determined by permission points, not by role names:

| Capability | Required permission point | Notes |
|------------|---------------------------|-------|
| Open the resource repository | Menu access to `/resource-space` | Menus come from role configuration (built-in Admin, Developer, and Asset Owner have it by default) |
| See the **Skills** tab | `skill_market:view` (browse the repository) or `skill:view` (open Mine) | Either one suffices; with only `skill:view`, the tab opens the **Mine** view directly |
| Switch between **Repository** and **Mine** | Both `skill_market:view` and `skill:view` | Without both, the view switch is hidden |
| Install a repository Skill | `skill_market:view` and a Skill access grant in this tenant | Install into **Mine** before editing |
| Create, edit, delete Skills | `create` / `edit` / `delete` on `skill`, or a grant on the resource | See "Access Permissions" below |
| Submit a listing request / version update | `skill_market:create` while being the Skill creator or holding `skill_market:full_scope` | Only the creator or a full-scope admin can submit; ordinary granted editors cannot |
| Take down a repository Skill | The record is listed and (super admin, or holds `skill_market:create` / `edit` and is the record publisher or has `skill_market:full_scope`) | `can_take_down` from the server decides whether the action appears |
| Approve or reject listing requests | `skill_market:audit` | Action buttons are decided by `allowed_actions` from the Review Center server |

> Note: Among built-in roles, Admin holds every `skill_market` permission (including `audit` and `full_scope`); Developer holds `view` / `create` / `edit` / `delete` (**without** `audit` or `full_scope`); regular users hold `skill_market:view`, `skill:view`, and `skill` create/edit/delete points by default but have no resource repository menu. Custom roles follow the points actually selected.

---

## 📦 Repository

The **Repository** view lists Skills that have been listed and shared within the current tenant. Users who can access the resource repository can browse them, view details, and install them into **Mine** before editing.

> A shared Skill must be installed before it can be edited; details are read-only. Installing a Skill whose name already exists in the same tenant is blocked until you change the name.

### Browse and Search

- Search by **Skill name, description, or tag**; use **Filter by tag** for structured filtering against the tag library
- Switch the layout between **cards / list** and adjust the page size
- The **Skills** repository supports **Comprehensive / Recently published** sorting (`sort=latest`)
- Cards show a summary such as name, description, tags, install count, and update time; the toolbar shows "N Skills in total · Skills in the same tenant must be installed before editing"

### View Details

Click **View details** on a Skill card to see its basic information, including name, creator, description, tags, install count, and update time, plus skill files and references. Details are read-only; install the Skill into **Mine** to make changes. The detail footer provides an **Install** entry.

### Install a Skill

1. Click **Install** on the target Skill card
2. Confirm or change the **Skill name** in the "Install skill" dialog (defaults to a name with the "copy" suffix); if a Skill with that name already exists in the current tenant, change the name before installing
3. Click **Install**; success shows that the Skill was installed, with the new name when one was set
4. The Skill appears in the **Mine** view, where you can edit, configure, and apply for listing

### Take-Down

The **Take down** action in a repository card's more menu appears when `can_take_down` is true and the record is listed:

- Super admins can always take down
- Other users must be in the same tenant, hold `skill_market:create` or `skill_market:edit`, and either hold `skill_market:full_scope` or be the Skill creator

After take-down, tenant members can no longer browse or install the Skill; existing personal copies are not affected.

---

## 🧑 Mine

The **Mine** view manages Skills you can access, including Skills you created, Skills you were granted edit permission for, and Skills installed from the repository. It is a view under the **Skills** tab, not a separate tab.

### Filter and Search

- Search by Skill name, description, or tag, with structured filtering against the tag library via **Filter by tag**
- Switch the layout between **cards / list** and adjust the page size; the Mine view shows no sort control
- Skills are shown as cards with pagination

### Batch Management

Click **Batch manage** in **Mine** to enter batch selection mode:

- **Batch delete**: select deletable Skills and remove them in bulk
- **Batch apply / version update**: submit Skills in bulk when `can_publish` is true and the latest request is not pending
- **Batch take-down**: take down listed Skills in bulk
- The top bar provides **Clear selection** and **Exit management**

### Create, Upload, and Edit

Click **Create skill** in **Mine** to open a menu with:

- **Import creation**: upload a single `SKILL.md` or a ZIP archive with the full structure; you can parse locally, edit files, and preview the parsed result before confirming creation
- **Chat creation**: work with the Skill builder through natural language to generate or improve a Skill (NL-to-Skill)
- In card layout, the empty slot provides a **Chat creation** entry

After creation, use **Edit** in the card menu to update the name, description, tags, **access permissions**, `SKILL.md` body, and additional files; you can also inspect skill files, download individual files, or export a ZIP from details. See the [Skill Upload Guide](#skill-upload-guide) for file-format and upload rules.

> Official Skills (`source` is `official`) cannot be edited or deleted; Skills without write permission (read-only or private) also cannot be edited or deleted.

### Access Permissions

Skill access uses the unified **resource grant** UI (`ResourceGrantField` / `ResourceGrantTable`, resource type `skill`), replacing the old "group permissions" configuration:

- **Grant scope**: Private (default) / Specific user groups / Tenant public
- **Specific user groups**: set **Can view** or **Can edit** per user group; parent and child groups are independent and must be checked separately
- **Private by default**: without a grant, only the creator and users who can manage all Skills can use the Skill
- **Edit restriction**: only the Skill creator or a holder of `skill:full_scope` can change grants; a user with an **edit** grant can change the Skill content but not the grants (backend `_can_manage_skill_access`, frontend `can_manage_grants`). The grant table is editable only when `can_manage_grants` is true; otherwise it is read-only

### Apply for Listing

A qualifying Skill can be submitted for listing in the tenant repository (only `skill_market:create` and being the creator or holding `skill_market:full_scope`):

1. Click **Apply for listing** in the Skill card's more-actions menu (after listing, use **Submit version update**)
2. Fill in the optional listing note in the "Confirm listing this Skill?" drawer (optional, up to 1000 characters, placeholder "Optionally add a listing note"); the body says the request will be sent to an admin for approval and then appear in the Skill repository (for version updates the revised version replaces the repository version after approval)
3. Click **OK** to submit and wait for review

The card shows a **Pending review** status tag after submission. A Skill has only one pending listing record at a time. After editing a listed Skill, the card hints "Changes saved. To update the repository version, choose Submit version update from the '…' menu on the Skill card."

### View Review Progress

Choose **View review progress** in the Skill card menu (or click the review status tag on the card) to open the review status dialog:

- Current status: Under review / Listed / Rejected
- Submission time, listing note, and reviewer comment (when provided)

Depending on the status, you can also:

- **Cancel listing request**: withdraw a pending or rejected request
- **Take down**: withdraw a listed Skill from the repository

Review results (approved / rejected) are pushed to the applicant via **in-app notifications**; selecting the notification opens the review status of the corresponding Skill directly.

---

## ✅ Review Center

The **Review Center** tab handles listing requests for agents, MCP services, and Skills. It is **not visible to admins only**:

- Visibility: any of `view`, `create`, `edit`, `audit`, `full_scope` on any market (`agent_market` / `mcp_market` / `skill_market`)
- Data scope: users without the matching `*_market:audit` or `*_market:full_scope` see only their own requests; other users are isolated by `tenant_id`
- Actions: the server returns executable actions in `allowed_actions`, returning `approve` / `reject` only when the request is "Pending review" and the actor holds `skill_market:audit`

### List and Filters

- Columns: name (with version tag), type (Agent / MCP / Skill), review status (Pending review / Approved / Rejected), submitter, submitted time, listing note, actions
- Search by resource name and filter by **resource type** and **review status**
- **The tab no longer shows a pending-count badge**
- Rows not "Pending review" offer only **View details**; "Pending review" rows offer **Approve** and **Reject** when the actor has review permission

### Request Details

The details dialog for a Skill request shows the type, review status, submitter, submitted time, listed time, description, listing note, review comments, plus the readme, file list and count (with "Showing the first N of M files" when over the preview limit), and preview restrictions for archived versions.

### Review Actions

1. **Approve**: opens "Approve this request?" with the text "Approve "name" and list it in the repository?", plus an optional review comment (at most 1000 characters)
2. **Reject**: opens "Reject this request?" with the text "Reject "name"? The submitter can revise and resubmit after rejection.", plus an optional review comment
3. Success shows "Review completed"; the result is pushed to the submitter via in-app notification
4. If the request was already handled or changed when you submit, the page warns "The request has been updated or processed; refer to the latest content" or "Submission was not confirmed; latest status loaded, please confirm and retry", with a **View and confirm the latest request** action to reload

---

## Using Skills

### Configuring Skills for an Agent

1. Open the **[Agent Configuration](../agent-configuration.md)** page.
2. In **Select Tools**, switch to the **Skills** tab and click **Select Skills**.
3. Select the Skill you want to configure; select it again to remove it.
4. If the Skill has required parameters, its configuration dialog opens automatically. Complete and save the parameters before the Skill is added to the current agent.
5. For an added Skill, click the gear icon to update the parameters used by the current agent.
6. Save the agent configuration.

<div style="display: flex; justify-content: left;">
  <img src="../assets/resource-repository/skill_using_en.png" style="width: 80%; height: auto;" alt="Skills tab in agent configuration" />
</div>

### Viewing Installed Skills

The **Skills** tab in **Select Skills** lists the official and custom Skills available to the current tenant. You can add them to the current agent from this tab.

<div style="display: flex; justify-content: left;">
  <img src="../assets/resource-repository/skill_select_en.png" style="width: 80%; height: auto;" alt="Select Skills dialog" />
</div>

> Different agents can save separate parameter configurations for the same Skill.

## Skill Upload Guide

### Skill Package Structure

A skill can be a single file or a ZIP package containing multiple files:

```
skill-name/
├── SKILL.md              # Skill definition file (required)
├── config/
│   ├── config.yaml       # Default parameter values
│   └── schema.yaml        # Parameter types and descriptions
├── scripts/
│   └── *.py              # Python scripts
├── examples.md            # Usage examples
└── assets/                # Static assets
```

### SKILL.md Format in Detail

`SKILL.md` is the core file of a skill, consisting of a YAML frontmatter section and a body section.

**YAML Frontmatter (required)**

The file must start with YAML frontmatter:

```yaml
---
name: skill-name
description: |
  A description of what this skill does and when to use it.
  Write in third person.
tags:
  - tag1
  - tag2
---
```

| Field | Required | Description | Example |
|-------|----------|-------------|---------|
| `name` | Yes | Skill name; lowercase English with hyphens is recommended, Chinese names are also supported | `github-repo-analyzer` |
| `description` | Yes | Skill function description; 1-3 sentences, include use case | `This skill analyzes GitHub repositories and extracts key metrics` |
| `tags` | No | Skill tag list for categorization and search | `["code", "github", "analysis"]` |
| `allowed-tools` | No | List of allowed tools (all available by default) | `[file_read, web_search]` |
| `always` | No | Whether to auto-activate on every turn (default: false) | `false` |

**Body (optional)**

Below the frontmatter, you can write Markdown content including usage instructions, best practices, example code, and more.

### Two Skill Types

Based on their purpose, skills fall into two categories with different writing styles:

**Tool Skills**: Used to expose tool capabilities. The body should include tool parameter descriptions, usage examples, return formats, and error handling.

**Agent Skills**: Used to teach the agent how to perform a complex task. The body should include workflow instructions, domain knowledge, boundary conditions, and best practices.

### config/schema.yaml: Defining Parameter Forms

If a skill requires user-supplied parameters, create a `config/schema.yaml` file. The system will auto-generate a parameter configuration form in the frontend based on this file.

```yaml
param_name:
  type: string | number | boolean | array | object
  required: true | false
  default: <default value>
  description: "English description of the parameter"
  description_zh: "Chinese description of the parameter"
```

**Supported types**: `string`, `number`, `boolean`, `array`, `object`

**Complete example**:

```yaml
query:
  type: string
  required: true
  description: "Search query string"
  description_zh: "Search keyword"
  default: ""

top_k:
  type: number
  required: false
  description: "Number of results to return"
  description_zh: "Number of returned results"
  default: 3

enable_rerank:
  type: boolean
  required: false
  description: "Enable result reranking"
  description_zh: "Whether to enable result reranking"
  default: false
```

### config/config.yaml: Setting Parameter Defaults

If you want certain parameters to have default values, create `config/config.yaml`:

```yaml
# Initial workspace path
init_path: "/mnt/nexent"

# Maximum number of results
top_k: 5
```

### Special Tags

You can use the following special tags in the SKILL.md body:

#### `<reference>`: Lazy-loading Example Files

Use the `<reference>` tag to reference external files. The referenced file is loaded only when needed, keeping the main `SKILL.md` file lightweight.

```markdown
## Example Reference

> **Note**: Only load the reference example file when the default Usage examples cannot meet your needs.

<reference path="examples.md" />
```

#### `<use_script>`: Declaring Bundled Scripts

If the skill package contains Python or Shell scripts, declare them in `SKILL.md`:

```markdown
<use_script path="scripts/analyze.py" />
```

#### `<code>`: Displaying Executable Code Examples

Use the `<code>` tag to wrap executable code examples (usually Python code):

```markdown
<code>
result = run_skill_script(
    "code-reviewer",
    "scripts/analyze.py",
    {"--target": "/path/to/file.py", "--verbose": True}
)
print(result)
</code>
```

### Helper Functions

In agent skill bodies and examples, you can use the following functions:

**`run_skill_script(skill_name, script_path, params)`**: Execute a script bundled in the skill package

```python
# Execute a Python script
result = run_skill_script(
    "code-reviewer",
    "scripts/analyze.py",
    {"--target": "/path/to/file.py"}
)

# Execute a Shell script
result = run_skill_script(
    "database-migration",
    "scripts/migrate.sh",
    {"--direction": "up", "--steps": 1}
)
```

**`read_skill_md(skill_name, files)`**: Read files from the skill package

```python
# By default, only reads SKILL.md (referenced files are not auto-included)
content = read_skill_md("my-skill")

# Explicitly specify which files to read
full_content = read_skill_md("my-skill", [
    "SKILL.md",
    "reference/api-reference.md"
])
```

### Writing Standards and Best Practices

**SKILL.md Writing Standards**:

1. **Be specific**: Explain when to use the skill, not just what it does
   - ✓ "Used when you need to analyze GitHub repository popularity metrics"
   - ✗ "GitHub search function"

2. **Avoid time-sensitive information**: Do not include specific dates, version numbers, or other content that will become outdated

3. **Stay concise**: Keep the `SKILL.md` body under 500 lines. Use `<reference>` for complex content that can be lazy-loaded

4. **Path format**: Always use forward slashes `/`, even on Windows
   - ✓ `src/services/payment_service.py`
   - ✗ `src\services\payment_service.py`

5. **Consistent parameter naming**: Use the same terminology and naming style throughout

6. **Include boundary conditions**: Explain the skill's scope and limitations

**Parameter Description Best Practices**:

```yaml
# ✓ Good: Clearly specify purpose and format
query:
  type: string
  required: true
  description: "GitHub repository owner/name or full URL"
  description_zh: "GitHub repository in owner/name format or full URL"

# ✗ Bad: Too vague
query:
  type: string
  required: true
  description: "Search query"
  description_zh: "Query"
```

**Code Example Best Practices**:

- Provide at least 2 different-scenario examples for each tool
- Include common parameter combinations in examples
- Demonstrate both successful calls and common error handling

### Learning from Existing Skills

When writing your own skills, refer to the source files of the platform's built-in official skills. After installing official skills (see [Official Skills](./official-skills)), open the corresponding skill in **Mine** to inspect its complete structure:

| Official Skill | Reference Value |
|-----------|-----------------|
| `search-knowledge-base` | Parameter configuration for search skills, with complete `schema.yaml` and `config.yaml` examples |
| `analyze-image` | Multimodal tool example with `<code>` call format |
| `run-shell-ssh` | Bundled scripts and `<use_script>` tag usage |

You can also browse skills listed by other members in the tenant repository to learn how they organize their SKILL.md.

### FAQ

**Q: Upload reports "SKILL.md not found"**

Make sure the `SKILL.md` file is in the ZIP package's root directory, not inside a subfolder.

**Q: Parameter form didn't generate correctly**

Check that `config/schema.yaml` is formatted correctly. Ensure each field has both `type` and `description` fields.

**Q: Skill description isn't taking effect**

The skill description should be written in the YAML frontmatter's `description` field, not in the Markdown body section. Body content is not parsed as the skill description.

## NL-to-Skill

NL-to-Skill is an intelligent creation feature provided by Nexent. You simply describe a skill requirement in natural language, and the system automatically generates a complete skill package — including skill definition, parameter configuration, and even accompanying script code. The entire generation process is visible in real time, as if an AI assistant is writing code for you.

In simple terms:

> You say "I want a skill that can search GitHub repositories and extract Star counts," and the system automatically generates a complete, usable skill for you.

<div style="display: flex; justify-content: left;">
  <img src="../assets/resource-repository/skill_create_en.png" style="width: 80%; height: auto;" alt="NL-to-Skill creation interface" />
</div>

### Quick Start

#### Step 1: Open the Conversational Creation Panel

In **Mine**, click **Create skill** and choose **Chat creation** to open the conversational creation panel (same experience as Agent Chat). The panel lets you pick the model used for generation and provides a history toolbar to view, resume, or restart previous creation sessions.

#### Step 2: Describe Your Requirement

In the input box, describe the skill you want in natural language. The clearer your description, the better the generated result.

**Good examples**:
- "Create a skill that searches GitHub repositories by keywords and returns Star counts, descriptions, and links"
- "Create a skill that reads an Excel file, calculates statistics for each column, and generates a chart"
- "Create a skill that extracts order numbers, amounts, and dates from emails and compiles them into a table"

**Bad examples**:
- "Help me make a chat skill" (too vague)
- "Search tool" (lacks specific capability description)

#### Step 3: Watch the Generation Process

After you send the requirement, the panel displays the AI's analysis and writing process in real time:
- See the AI analyzing your requirement
- See it writing the skill definition file
- See it planning the parameter structure

This process is like watching AI write code live. You can click "Stop" at any time to interrupt.

#### Step 4: Preview and Save

After generation completes, the system displays the complete skill content:
- Skill name and description
- Parameter list (what each parameter is, whether required)
- Usage examples

You can keep refining the skill by describing changes in the conversation; once the content meets your expectations, save the skill to **Mine**.

### Writing Tips

#### How to Write a Good Skill Description

**1. Clarify inputs and outputs**

Tell the system what information the skill needs and what it will return.

```
✓ "Input a GitHub repository address; return the repository name, Star count, Fork count, and last update time"
✗ "Search GitHub" (too vague)
```

**2. Explain the use case**

Help the AI understand in what situations this skill would be used.

```
✓ "Used to quickly query the popularity of open-source projects and assist with technical selection decisions"
✗ "Get data" (no context)
```

**3. Describe boundary conditions**

If there are special processing logic or limitations, mention them.

```
✓ "If the repository doesn't exist, return a friendly message instead of an error"
✓ "Skip invalid image URLs and log them"
```

**4. Explicitly request examples**

If the skill has complex usage scenarios with high accuracy requirements, explicitly request detailed examples.

```
✓ "Generate comprehensive and detailed usage examples"
```

#### Usage Scenario Examples

| Scenario | Description Example |
|---------|-------------------|
| **Data collection** | "Search Zhihu for Q&A related to the keywords and extract summaries of the highest-liked answers" |
| **File processing** | "Upload a CSV file; automatically calculate statistics for each column and generate a line chart" |
| **API encapsulation** | "Create a skill that calls a weather API and returns a three-day forecast" |
| **Multi-tool combination** | "Input a product link; automatically compare prices (calling multiple e-commerce searches) and return the lowest-price link" |
| **Data cleaning** | "Read a messy text block; extract emails, phone numbers, and dates, and format the output" |

### What You Can Do During Generation

#### Real-time Preview

During generation, skill content progressively appears in the preview area:
- `SKILL.md` content: skill definition, description, tags
- `examples.md`: skill usage examples
- `scripts/*.py`: bundled scripts

#### Stop Anytime

If the generation direction deviates from expectations:
- Click the "Stop" button; the AI immediately stops
- Existing generated results are preserved; you can review or discard them

#### Multiple Attempts

If the generation result is unsatisfactory:
- Describe additional requirement details in the conversation to keep iterating on the existing result
- Or manually adjust the content in the preview
- Select "New session" in the panel to start a completely fresh creation; previous creation sessions can be viewed and resumed from the history toolbar

### Limitations and Notes

#### Model Capability Affects Quality

NL-to-Skill uses the LLM model configured for your tenant to generate skills. The model's capability directly determines the generation quality:
- Smarter models accurately understand requirements and generate well-structured, easy-to-understand skills
- Weaker models may produce incomplete or misleading content, affecting agent efficiency and accuracy

If the generation result is unsatisfactory, try:
1. Simplify the requirement description
2. Switch to a smarter, more capable model
3. Create in steps (make a simple version first, then manually expand)

#### Token Consumption

Complex skill generation consumes more tokens. It is recommended to validate the core idea first, then progressively refine it into a formal skill.

#### Not All Requirements Can Be Realized

NL-to-Skill excels at generating skills for:
- Single tool wrapping (e.g., encapsulating a search capability)
- Simple multi-tool chaining (e.g., search → read → summarize)
- Common data processing flows (e.g., file format conversion, data extraction)

The following types of skills may be beyond its capabilities:
- Requiring external APIs that are not integrated
- Involving complex state management or concurrency logic
- Requiring access to underlying platform interfaces that are not open

When encountering requirements that cannot be fulfilled, the system will provide a prompt. You can consider creating manually or contacting technical support.

#### Modifying Skills

In **Mine**, find the Skill you want to change and click **Edit**. On the agent configuration page, you can also click the pencil icon for a Skill that you are allowed to edit. The system loads its basic information, `SKILL.md` body, and additional files. You can refine the content with natural language in the conversational creation panel, or edit the files directly and save your changes.

When creating or uploading a Skill, if its name already exists, the system prompts you to change the name before submitting again.

## Security and Best Practices

- **Knowledge base access control**: When importing skills containing knowledge base tools, actual search scope is limited by the current user's permissions
- **Web search**: Tavily / Linkup / Exa web search requires the corresponding API Key to be configured in the platform security settings first
- **Path security**: File operations within skill packages are limited to the skill directory scope and cannot access arbitrary system paths
- **Irreversible operations**: Delete and move operations are irreversible; confirm the target before executing
- **Script sandbox**: Skill scripts run in a controlled sandbox; the isolation level and memory, CPU, and timeout limits are managed by deployment-side configuration, with network access disabled by default in container isolation mode
- **Quotas**: Each tenant can create up to 1,000 Skills; a single uploaded skill package must not exceed 10 MB

## Related References

- [Agent Configuration](../agent-configuration.md)
- [Local Tools Overview](../local-tools/index.md)
- [MCP Tab](./mcp-repository.md)
- [Official Skills](./official-skills.md)
- [Skills System Overview](/en/backend/skills/overview)
