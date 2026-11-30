# Skill Integration

Skill is the core mechanism for extending Agent capabilities on the Nexent platform. Nexent supports importing externally developed skill packages, and also lets you leverage the platform's natural-language generation features to create new skills quickly.

## Integration Methods Overview

Nexent supports multiple Skill integration methods:

| Method | Use Case | File Requirements |
|--------|----------|-------------------|
| **Upload SKILL.md** | Single-file skill, simple scenarios | `.md` file containing YAML Front Matter |
| **Upload ZIP Package** | Multi-file skill with scripts and resources | ZIP package containing `SKILL.md` |
| **AI Generation (Interactive Creation)** | Generate a skill automatically from a natural-language description when no files exist yet | No files needed |

## Upload Skill File

### Single-File Skill (.md)

Suitable for simple skills that do not contain scripts or extra resources.

**File Requirements**:
- File name: `SKILL.md` (or any file name)
- Encoding: UTF-8
- Contains YAML Front Matter with required fields: `name`, `description`

**Basic SKILL.md Structure**:

```markdown
---
name: csv-analyzer
description: |
  Analyze CSV files and generate data-quality reports. Use this when a user uploads a CSV file and needs a data check.
tags:
  - data-analysis
  - csv
---

# CSV Data Quality Report

## Function Description

This skill analyzes the data quality of CSV files, including:
- Missing-value statistics
- Duplicate data detection
- Field type analysis

## Usage Example

When a user provides a CSV file, the skill runs a data quality check automatically.
```

### Multi-File Skill (.zip)

Suitable for complex skills that bundle auxiliary content such as scripts and resource files.

**File Structure**:

```
skill-name.zip
├── SKILL.md              # Required: skill definition file
├── config/
│   ├── config.yaml       # Optional: parameter default values
│   └── schema.yaml       # Optional: parameter type definitions
├── scripts/
│   └── analyze.py        # Optional: Python script
├── examples.md           # Optional: usage examples
└── assets/               # Optional: static resources
```

### Steps

1. Navigate to **Skill Repository** → **My Skills** page
2. Click "Create Skill" to open the "Build Skill" dialog
3. In the "Install" tab, drag or select a `.md` / `.zip` file
4. The system parses the skill and displays its information automatically
5. Review the parsed result, then click "Create" to confirm

<!-- TODO(image): screenshot the "Install" tab of the "Build Skill" dialog (.md/.zip drag-and-drop upload and parsed preview); save as doc/docs/en/integration/assets/skill-build-install-tab.png -->

### Notes

- `SKILL.md` must contain valid YAML Front Matter
- The `name` field must not conflict with an existing skill
- `SKILL.md` inside the ZIP package can be located in the root directory or a subdirectory (in a subdirectory, the skill name is taken from the top-level folder name)
- Importing will not overwrite a skill with the same name
- Each uploaded file is limited to 10 MB (adjustable via the `MAX_SKILL_UPLOAD_SIZE_MB` environment variable)

## AI-Generated Skills (Interactive Creation)

If you don't have a skill file yet, you can generate one with AI:

1. In the "Build Skill" dialog, switch to the "Interactive Creation" tab
2. Describe the skill's purpose, parameters, and applicable scenarios in natural language
3. AI streams a draft of the SKILL.md content, parameter configuration, and scripts
4. Review and edit the draft, then save

<div style="display: flex; justify-content: left;">
  <img src="../assets/skill-build-interactive-tab.png" alt="Build Skill dialog with the Interactive Create tab showing the assistant chat and skill settings" style="width: 80%; height: auto;" />
</div>

Generated skills use the same format as uploaded ones and can be assigned to Agents as usual.

## SKILL.md Format Reference

Regardless of which integration method is used, the final result is a skill definition in SKILL.md format. Understanding the format helps create higher-quality skills.

### YAML Front Matter

```yaml
---
name: skill-name                    # Required: skill name (recommend English only, lowercase, hyphen-separated; not strictly enforced)
description: |                     # Required: function description (recommended 1-3 sentences)
  A description that explains what this skill does and when it should be used.
  Recommended to write in the third person.
tags:                              # Optional: tag list
  - tag1
  - tag2
---
```

Two additional optional fields, `allowed-tools` and `script_outputs`, are parsed and stored with the skill metadata.

### Parameter Definition (schema.yaml)

If the skill requires users to fill in parameters, create `config/schema.yaml`:

```yaml
query:
  type: string
  required: true
  description: "Search query string"
  description_zh: "Search keyword"

top_k:
  type: number
  required: false
  description: "Number of results to return"
  description_zh: "Number of returned results"
```

Supported types: `string`, `number`, `boolean`, `array`, `object`

> Only `type`, `required`, and `description` (plus localized variants like `description_zh`) are parsed from `schema.yaml`; define parameter default values in `config/config.yaml` — a `default` field in `schema.yaml` has no effect.

### Parameter Default Values (config.yaml)

```yaml
# Initial working path
init_path: "/mnt/nexent"

# Maximum number of returned items
top_k: 5
```

### Special Tags

#### `<use_script>`: Declare Bundled Scripts

```markdown
<use_script path="scripts/analyze.py" />
```

#### `<code>`: Show Code Examples

```markdown
<code>
result = run_skill_script(
    "csv-analyzer",
    "scripts/analyze.py",
    "--file /path/to/data.csv"
)
</code>
```

### Helper Functions

The following functions are available in skills:

- `run_skill_script(skill_name, script_path, params)`: Execute scripts inside a skill package; `params` is a command-line argument **string** (e.g. `"--file /path/to/data.csv"`)
- `read_skill_md(skill_name, additional_files)`: Read files inside a skill package; `additional_files` is a list of extra files

## Using Skills in Agents

### Assigning a Skill to an Agent

1. Navigate to the **Agent Development** page and open the agent's configuration
2. In the "Skill Management" section, click "Add Skill"
3. Find and select the target skill in the skill picker
4. If there are required parameters, configure them and save

<!-- TODO(image): screenshot the agent configuration page's "Skill Management" section and "Add Skill" picker (including the required-parameter config dialog); save as doc/docs/en/integration/assets/agent-skill-management.png -->

> Tools (local tools, MCP services) and Skills are separate sections: tools are selected by tab in "Tool Management", while skills are added in "Skill Management".

### Differences Between Skills and Tools

| Dimension | Tool | Skill |
|-----------|------|-------|
| Granularity | A single atomic operation | A combination of multiple tools, configuration, and documentation |
| Token cost | Consumes context on every turn | Only loaded when activated |
| Parameters | Fixed parameter schema | Customizable parameter templates |
| Distribution | Code-level | ZIP package distribution, plug-and-play |

## FAQ

### Q: Uploading a ZIP package fails with "Missing SKILL.md"

This means no `SKILL.md` was found anywhere in the ZIP package. Note that `SKILL.md` may live in the root directory or a subdirectory; in a subdirectory, the skill name is taken from the top-level folder name.

### Q: The skill description doesn't take effect

The skill description should be written in the YAML Front Matter `description` field, not in the Markdown body.

## Related Resources

- [Agent Configuration](../../user-guide/agent-configuration) — Use Skills in Agents
- [Skill System Overview](../../backend/skills/overview) — Deep dive into the Skill mechanism
