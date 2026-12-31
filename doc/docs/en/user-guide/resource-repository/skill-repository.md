---
title: Skill Repository
---

# Skill Repository

A tool performs an operation. A skill uses `SKILL.md` to explain when and how to carry out a task. It can also include scripts, reference files, and configuration parameters.

Open **Resource Space → Skills** and choose the starting point for your task.

| Task | Where to start |
| --- | --- |
| Reuse a shared skill | [Repository → Install](#install-skill) |
| Import an existing `SKILL.md` or ZIP package | [Mine → Create skill → Create from import](#import-skill) |
| Describe a skill in natural language | [Mine → Create skill → Create with chat](#nl-to-skill) |
| Change access to an existing skill | [Mine → Edit → Select user groups](#edit-access) |
| Use a skill in an agent | [Agent Configuration → Skills](#use-skill) |
| Install an official skill included in the deployment | [Resource Management → Skills](./official-skills#install) |

## Install a shared skill {#install-skill}

1. In **Repository**, search by name, description, or tag. Select **Others** to see skills listed by other members.
2. Open a card to inspect the instructions and files. Check the intended use, required tools, parameters, and any data the scripts read or change.
3. Click **Install** and check the name. If it conflicts with an existing skill, rename the copy before confirming. Find the installed copy in **Mine**. If the status is **Installed**, look for the existing copy there.

## Import skill files {#import-skill}

Under **Mine**, click **Create skill** and select **Create from import**. If you have no files yet, choose [Create with chat](#nl-to-skill).

![Choose how to create a skill under Mine](../assets/resource-repository/skill-create.png)

1. Click **Add file** and select a single `SKILL.md` or a ZIP package. Include scripts, configuration, and reference files in the ZIP, preserving their relative paths. See the [Skill Upload Guide](#skill-upload-guide).
2. Click **Parse file**. Check the skill name, description, and file list. If the description looks wrong, check `description` at the top of `SKILL.md`.
3. Click **Next**, [set access](./overview#access) under **Select user groups**, and confirm creation. Parsing happens locally. Files are uploaded only when you confirm creation. A local draft or parsed preview is still private to your device.

![Check the parsed skill and continue to group selection](../assets/resource-repository/skill-import.png)

## Configure a skill for an agent {#use-skill}

1. Open the target agent in [Agent Configuration](../agent-configuration#edit-agent) and add the skill under **Skills**.
2. Fill in required parameters and save. Each agent can use different settings for the same skill. If it depends on external services, check that the tools and credentials are available.
3. Debug the agent with a request that matches the skill description. Check the answer and tool results. If an installed skill is missing, check your account and group permissions.

## Edit a skill and its permissions {#edit-access}

1. Open **Resource Space → Skills → Mine** and choose **Edit** from the skill’s **…** menu. In list view, you can also click the name of a skill you can edit.
2. Under **Configure parameters**, review `SKILL.md`, the parameters, and the supporting files. If you only need to change access, click **Next**.
3. Under **Select user groups**, choose **Private**, **Selected groups**, or **Everyone in this tenant**. Check the [scope and group permissions](./overview#access), click **Done**, then reopen the skill to verify your changes.

<figure style="position: relative; margin: 16px 0">
  <img src="../assets/resource-repository/skill-access.png" alt="The access options in the second step of Edit Skill and the Done button in the upper right" />
  <svg aria-hidden="true" viewBox="0 0 960 540" style="position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none" fill="none" stroke="#eb252c" stroke-width="1.7">
    <rect x="616" y="67" width="220" height="42" rx="3" />
    <rect x="907" y="41" width="49" height="23" rx="3" />
  </svg>
</figure>

## Edit and list a skill

Remove secrets and personal data from the files before sharing. If colleagues only need to use the same skill, grant their group access directly.

With listing permission, open the skill's actions menu, choose **Apply for listing**, add an optional note, and confirm. Check an existing request by skill name in the [Review center](../resource-management#repository-review). Once approved, members with access can install it from **Repository**. Users with delisting permission can remove it from the repository to stop new installations.

After editing a listed skill, open **…** in **Mine** and choose **Submit version update**. If a request is already pending, check the Review center first. Taking down the listing stops new installations. Other members keep their installed copies.

In **Mine**, open the skill’s **…** menu, choose **Delete**, and confirm. If an agent still uses the skill, remove it from the agent first. Deleting the local skill keeps the published version in the repository. To stop new installations, delist it first.

To manage multiple skills, click **Manage in bulk** in **Mine**. Select skills and check the count beside each listing, delisting, or deletion action. These counts work like [MCP batch actions](./mcp-repository#batch).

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

When writing your own skills, refer to the source files of the platform's built-in official skills. After installing official skills (see [Official Skills](./official-skills)), open the corresponding skill in **Skills → Mine** to inspect its complete structure:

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

## Create a skill with chat (NL-to-Skill) {#nl-to-skill}

1. In **Skills → Mine**, select **Create skill → Create with chat**. Choose a model in the left input area. Describe the task, inputs, output format, and constraints.
2. Check the name, description, and generated files on the right. To change one script or reference document, type `@` in the chat, select the file, and describe the change. When generation finishes, open that file on the right to check the update. The other files are preserved. You can also edit `SKILL.md` directly. To resume a conversation, open **History**.
3. Review the files and parameters, click **Next**, [set access](./overview#access), and confirm creation. Find the saved skill in **Mine**, then [add it to an agent](#use-skill) for testing.

![Describe the task on the left and review skill files on the right](../assets/resource-repository/skill-chat.png)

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

## Security and Best Practices

- **Knowledge base access control**: When importing skills containing knowledge base tools, actual search scope is limited by the current user's permissions
- **Web search**: Tavily / Linkup / Exa web search requires the corresponding API Key to be configured in the platform security settings first
- **Path security**: File operations within skill packages are limited to the skill directory scope and cannot access arbitrary system paths
- **Irreversible operations**: Delete and move operations are irreversible; confirm the target before executing
- **Script sandbox**: Skill scripts run in a controlled sandbox; the isolation level and memory, CPU, and timeout limits are managed by deployment-side configuration, with network access disabled by default in container isolation mode
- The default limits are 1,000 skills per tenant and 10 MB per uploaded package. Your system settings may specify different limits.

## Related References

- [Agent Configuration](../agent-configuration.md)
- [Local Tools Overview](../local-tools/index.md)
- [MCP Repository](./mcp-repository.md)
- [Official Skills](./official-skills.md)
- [Skills System Overview](/en/backend/skills/overview)
