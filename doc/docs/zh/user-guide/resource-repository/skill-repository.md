---
title: 技能仓库
---

# 技能仓库

工具执行具体操作，技能（Skill）用 `SKILL.md` 说明何时、按什么步骤完成一类任务，还可以附带脚本、参考资料和参数配置。

打开 **资源仓库 → 技能**，按要完成的操作选择入口。

| 你想做什么 | 从哪里开始 |
| --- | --- |
| 复用其他成员上架的技能 | [仓库 → 安装](#install-skill) |
| 已有 `SKILL.md` 或 ZIP 技能包 | [我的 → 创建技能 → 导入创建](#import-skill) |
| 用自然语言描述需求，生成技能 | [我的 → 创建技能 → 对话创建](#nl-to-skill) |
| 修改现有技能的使用范围 | [我的 → 编辑 → 选择用户组](#edit-access) |
| 给智能体添加技能 | [智能体配置 → 技能管理](#use-skill) |
| 安装随部署提供的官方技能 | [资源管理 → 技能](./official-skills#install) |

## 安装仓库中的技能 {#install-skill}

1. 在“仓库”中按名称、描述或标签搜索。选择“其他人的”可只看其他成员上架的技能。
2. 点击卡片查看说明和技能文件。检查适用场景、所需工具和参数，尤其要确认脚本会读取或修改哪些数据。
3. 点击“安装”，核对技能名称。若提示重名，修改名称后再确认。安装成功后，到“我的”查看副本。已显示“已安装”时，直接查找现有副本。

## 导入技能文件 {#import-skill}

在“我的”中点击“创建技能”，选择“导入创建”。没有现成文件时，可选择[对话创建](#nl-to-skill)。

![在技能的“我的”页面选择导入创建或对话创建](../assets/resource-repository/skill-create.png)

1. 点击“添加文件”，选择单个 `SKILL.md` 或 ZIP 包。包含脚本、配置或参考资料时，将它们一起打包，保留文件间的相对路径。详见[技能包结构](#技能包结构)。
2. 点击“解析文件”，核对技能名称、描述和文件列表。若描述有误，检查 `SKILL.md` 开头的 `description` 字段。
3. 点击 **下一步**，在 **选择用户组** 中[设置访问范围](./overview#access)并确认创建。文件先在本地解析，确认创建时才会上传。仅看到解析结果或本地草稿时，其他成员还无法使用该技能。

![解析技能文件后核对名称、描述和文件，再进入下一步](../assets/resource-repository/skill-import.png)

## 为智能体配置技能 {#use-skill}

1. 打开[智能体配置](../agent-configuration#edit-agent)，选择目标智能体，在“技能管理”中添加所需技能。
2. 按提示填写必填参数并保存。同一技能可以在不同智能体中使用不同的参数。若技能依赖外部服务，还需确认相应工具和凭证可用。
3. 调试智能体，描述一个符合技能适用条件的任务，检查回答和工具调用结果。安装后仍找不到技能时，检查当前账号的使用权限和用户组授权。

## 修改技能内容和使用权限 {#edit-access}

1. 打开 **资源仓库 → 技能 → 我的**，在目标技能的 **…** 菜单中选择 **编辑**。也可以在列表中点击有编辑权限的技能名称。
2. 在 **配置参数** 中核对 `SKILL.md`、参数和附属文件。只想调整使用范围时，直接点击 **下一步**。
3. 在 **选择用户组** 中选择 **私有**、**指定用户组** 或 **租户内公开**，核对[授权范围和每个组的权限](./overview#access)，点击 **完成**。重新打开该技能检查保存结果。

<figure style="position: relative; margin: 16px 0">
  <img src="../assets/resource-repository/skill-access.png" alt="编辑技能的第二步可选私有、指定用户组或租户内公开，右上角点击完成" />
  <svg aria-hidden="true" viewBox="0 0 960 540" style="position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none" fill="none" stroke="#eb252c" stroke-width="1.7">
    <rect x="616" y="67" width="164" height="42" rx="3" />
    <rect x="907" y="41" width="49" height="23" rx="3" />
  </svg>
</figure>

## 编辑技能并申请上架

申请前移除技能文件中的密钥和个人信息。只需让同事使用同一份技能时，给对应用户组授权即可。

有上架权限时，打开技能的更多操作，选择“申请上架”，填写可选的上架说明并确认。若已提交，进入[审核中心](../resource-management#repository-review)按技能名称查看状态。审核通过后，其他有权限的成员即可在“仓库”安装。要停止新安装，有权限的用户可在仓库中下架该技能。

修改已上架的技能后，在 **我的** 中打开 **…**，选择 **提交版本更新**。已有申请待审核时，请先在审核中心查看进度。下架会停止新安装，其他人已安装的副本仍会保留。

在 **我的** 中打开技能的 **…**，选择 **删除** 并确认。若智能体仍在引用该技能，请先解除引用。删除本地技能会保留仓库中已上架的版本。若要停止新安装，请先下架。

同时处理多个技能时，在 **我的** 中点击 **批量管理**。勾选后核对申请上架、下架或批量删除的可操作数量，计数规则与 [MCP 批量操作](./mcp-repository#batch)相同。

## 技能上传指南

### 技能包结构

技能包可以是单个文件，也可以是包含多个文件的 ZIP 包：

```
skill-name/
├── SKILL.md              # 技能定义文件（必需）
├── config/
│   ├── config.yaml       # 参数默认值
│   └── schema.yaml        # 参数类型与说明
├── scripts/
│   └── *.py              # Python 脚本
├── examples.md            # 使用示例
└── assets/                # 静态资源
```

### SKILL.md 格式详解

`SKILL.md` 是技能的核心文件，分为 YAML 元数据区和正文两部分。

**YAML 元数据（必需）**

文件顶部必须有 YAML frontmatter，格式如下：

```yaml
---
name: skill-name
description: |
  一段描述，说明这个技能是做什么的、什么时候该用它。
  建议用第三人称书写。
tags:
  - tag1
  - tag2
---
```

| 字段 | 必填 | 说明 | 示例 |
|------|------|------|------|
| `name` | 是 | 技能名称；建议使用小写英文与连字符命名，也支持中文名称 | `github-repo-analyzer` |
| `description` | 是 | 技能功能描述，建议 1-3 句话，包含使用场景 | `这个技能用于分析 GitHub 仓库并提取关键指标` |
| `tags` | 否 | 技能标签列表，便于分类检索 | `["code", "github", "analysis"]` |

**正文**

元数据下方可以写 Markdown 正文，包含技能的使用说明、最佳实践、示例代码等。

### 两种技能类型

根据用途，技能分为两类，书写方式有所不同：

**工具类技能**：用于暴露工具能力。正文应包含工具的参数说明、调用示例、返回格式、错误处理等。

**智能体类技能**：用于教智能体执行复杂任务。正文应包含工作流程、领域知识、边界条件、最佳实践等。

### config/schema.yaml：定义参数表单

如果技能需要用户填写参数，可以创建 `config/schema.yaml` 文件。系统会根据此文件在前端自动生成参数配置表单。

```yaml
param_name:
  type: string | number | boolean | array | object
  required: true | false
  default: <默认值>
  description: "参数的英文说明"
  description_zh: "参数的中文说明"
```

**支持的类型**：`string`、`number`、`boolean`、`array`、`object`

**完整示例**：

```yaml
query:
  type: string
  required: true
  description: "Search query string"
  description_zh: "搜索关键词"
  default: ""

top_k:
  type: number
  required: false
  description: "Number of results to return"
  description_zh: "返回结果数量"
  default: 3

enable_rerank:
  type: boolean
  required: false
  description: "Enable result reranking"
  description_zh: "是否启用结果重排序"
  default: false
```

### config/config.yaml：设置参数默认值

如果希望某些参数有默认值，可以创建 `config/config.yaml`：

```yaml
# Initial workspace path
init_path: "/mnt/nexent"

# Maximum number of results
top_k: 5
```

### 特殊标签

在 SKILL.md 正文中，可以使用以下特殊标签：

#### `<reference>`：按需加载示例文件

使用 `<reference>` 标签引用外部文件，该文件仅在需要时才被加载，不会增加 SKILL.md 的主文件大小。

```markdown
## 示例参考

<reference path="examples.md" />
```

#### `<use_script>`：声明捆绑的脚本

如果技能包中包含 Python 或 Shell 脚本，需要在 SKILL.md 中声明：

```markdown
<use_script path="scripts/analyze.py" />
```

#### `<code>`：展示可执行代码示例

使用 `<code>` 标签包裹可执行的代码示例（通常为 Python 代码）：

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

### 辅助函数

在智能体类技能的正文和示例中，可以使用以下函数：

**`run_skill_script(skill_name, script_path, params)`**：执行技能包中的脚本

```python
# 执行 Python 脚本
result = run_skill_script(
    "code-reviewer",
    "scripts/analyze.py",
    {"--target": "/path/to/file.py"}
)

# 执行 Shell 脚本
result = run_skill_script(
    "database-migration",
    "scripts/migrate.sh",
    {"--direction": "up", "--steps": 1}
)
```

**`read_skill_md(skill_name, files)`**：读取技能包中的文件内容

```python
# 默认只读取 SKILL.md（如果存在引用文件，不会自动包含）
content = read_skill_md("my-skill")

# 显式指定要读取的文件
full_content = read_skill_md("my-skill", [
    "SKILL.md",
    "reference/api-reference.md"
])
```

### 书写规范与最佳实践

**SKILL.md 书写规范**：

1. **描述要具体**：说明技能在什么场景下使用，而不是仅仅描述功能
   - ✓ "当用户需要分析 GitHub 仓库的流行度指标时使用"
   - ✗ "GitHub 搜索功能"

2. **避免时间敏感信息**：不要包含具体日期、版本号等会过期的内容

3. **保持简洁**：SKILL.md 正文建议控制在 500 行以内。复杂内容用 `<reference>` 按需加载

4. **路径格式**：始终使用正斜杠 `/`，即使在 Windows 下也如此
   - ✓ `src/services/payment_service.py`
   - ✗ `src\services\payment_service.py`

5. **参数命名一致**：全文统一使用相同的术语和命名风格

6. **包含边界条件**：说明技能的适用范围和限制

**参数描述最佳实践**：

```yaml
# ✓ 好：明确说明用途和格式
query:
  type: string
  required: true
  description: "GitHub repository owner/name or full URL"
  description_zh: "GitHub 仓库的 owner/name 格式或完整 URL"

# ✗ 差：过于模糊
query:
  type: string
  required: true
  description: "Search query"
  description_zh: "查询"
```

**代码示例最佳实践**：

- 每个工具至少提供 2 个不同场景的示例
- 示例中包含常见参数组合
- 示例展示成功调用和常见错误处理

### 从现有技能学习

编写自己的技能时，可以参考平台内置的官方技能源文件——安装官方技能后（见 [官方技能](./official-skills)），在“技能 → 我的”中打开对应的技能即可查看其完整结构：

| 官方技能 | 参考价值 |
|--------|---------|
| `search-knowledge-base` | 搜索类技能的参数配置，包含 schema.yaml 和 config.yaml 的完整示例 |
| `analyze-image` | 多模态工具的示例，包含 `<code>` 调用格式 |
| `run-shell-ssh` | 捆绑脚本与 `<use_script>` 标签的用法 |

此外，也可以浏览仓库中同租户成员已上架的技能，学习其 SKILL.md 的组织方式。

### 常见问题

**Q: 上传 ZIP 包时报错"缺少 SKILL.md"**

确保 ZIP 包根目录下包含 `SKILL.md` 文件，而不是将其放在子文件夹中。

**Q: 技能描述不生效**

技能描述应写在 YAML frontmatter 的 `description` 字段中，而非正文的 Markdown 部分。正文内容不会被解析为技能描述。

## 通过对话创建技能（NL-to-Skill） {#nl-to-skill}

1. 在“技能 → 我的”中选择“创建技能 → 对话创建”。在左侧输入框选择模型，描述任务、输入、输出格式和限制。
2. 在右侧核对名称、描述和生成的文件。要单独修改脚本或参考文档，在左侧输入 `@`，从列表中选中文件并说明修改要求。生成完成后，在右侧打开该文件核对新内容，其他文件会保留。也可以直接编辑 `SKILL.md`。若要继续之前的会话，点击“历史”。
3. 检查文件和参数后，点击 **下一步**，选择[授权范围](./overview#access)并确认创建。返回 **我的** 查找已保存的技能，再[添加到智能体](#use-skill)进行测试。

![左侧描述任务，右侧检查生成的技能文件](../assets/resource-repository/skill-chat.png)

### 写作技巧

#### 如何写好技能描述

**1. 明确输入输出**

告诉系统这个技能需要什么信息、会返回什么结果。

```
✓ "输入一个 GitHub 仓库地址，返回仓库名称、Star 数、Fork 数和最新更新时间"
✗ "搜索 GitHub"（太模糊）
```

**2. 说明使用场景**

让 AI 理解在什么情况下会用到这个技能。

```
✓ "用于快速查询开源项目的流行程度，帮助做技术选型决策"
✗ "查数据"（没有场景）
```

**3. 描述边界条件**

如果有特殊的处理逻辑或限制，一并说明。

```
✓ "如果仓库不存在，返回友好提示而不是报错"
✓ "图片 URL 无效时跳过该图片并记录日志"
```

**4. 显式要求生成示例**

如果技能使用场景复杂，且对边缘场景响应准确率要求较高，则可以在要求中明确提出生成更详细的示例。

```
✓ "生成全面且详细的使用示例"
```

#### 适用场景举例

| 场景 | 描述示例 |
|------|---------|
| **数据采集** | "输入关键词，在知乎上搜索相关问答并提取最高赞回答的摘要" |
| **文件处理** | "上传一个 CSV 文件，自动统计各列数据并生成折线图" |
| **API 封装** | "创建一个调用天气 API 并返回未来三天预报的技能" |
| **多工具组合** | "输入商品链接，自动比价（调用多个电商搜索）并返回最低价链接" |
| **数据清洗** | "读取一段混乱的文本，提取其中的邮箱、手机号、日期并格式化输出" |

### 生成过程中可以做什么

#### 实时预览

生成过程中，技能内容会逐步显示在预览区域：
- `SKILL.md` 内容：技能定义、描述、标签
- `examples.md`：技能使用示例
- `scripts/*.py`：配套脚本

#### 随时停止

如果生成方向偏离预期：
- 点击"停止"按钮，AI 立即停止
- 已有生成结果会保留，您可以查看或放弃

#### 多次尝试

如果生成结果不理想：
- 直接在对话中补充需求细节，在原有基础上继续迭代
- 或者在预览中手动调整
- 点击面板中的「新会话」可以从头开始一次全新的创建；历史创建会话可在历史记录中查看并恢复

### 使用限制与注意事项

#### 模型能力影响质量

NL-to-Skill 使用您租户配置的 LLM 模型来生成技能。模型的能力直接决定生成质量：
- 聪明的模型能准确理解需求，生成结构清晰、易于理解的技能
- 较弱的模型可能生成不完整或有误导性的内容，影响智能体的效率与准确率

如果生成结果不理想，可以尝试：
1. 简化需求描述
2. 切换到更聪明、更强大的模型
3. 分步骤创建（先做简单版本，再手动扩展）

#### Token 消耗

复杂技能生成会消耗更多 Token。建议先验证核心想法，确认可行后再逐步完善为正式技能。

#### 并非所有需求都能实现

NL-to-Skill 擅长生成以下类型的技能：
- 单一工具的包装（如封装一个搜索能力）
- 多工具的简单串联（如搜 → 读 → 总结）
- 常见数据处理流程（如文件格式转换、数据提取）

以下类型的技能可能超出能力范围：
- 需要调用未接入的外部 API
- 涉及复杂的状态管理或并发逻辑
- 需要访问平台未开放的底层接口

遇到无法实现的需求时，系统会给出提示，您可以考虑手动创建或联系技术支持。

## 安全与最佳实践

- **知识库访问控制**：导入包含知识库工具的技能时，实际检索范围受当前用户权限限制
- **公网搜索**：Tavily / Linkup / Exa 等公网搜索需先在平台安全配置中填写对应 API Key
- **路径安全**：技能包内文件操作仅限技能目录范围内，无法访问系统任意路径
- **脚本沙箱**：技能脚本在受控沙箱中执行，隔离等级与内存、CPU、超时等资源限制由部署侧配置管理，容器隔离模式下默认禁止网络访问
- 默认每个租户最多创建 1,000 个技能，单个上传的技能包不超过 10 MB。实际限制以系统参数为准。

## 相关参考

- [智能体配置](../agent-configuration.md)
- [本地工具概览](../local-tools/index.md)
- [MCP 仓库配置](./mcp-repository)
- [官方技能](./official-skills)
- [技能系统概览](/zh/backend/skills/overview)
