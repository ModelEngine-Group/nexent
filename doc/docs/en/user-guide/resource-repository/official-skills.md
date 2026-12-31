---
title: Official Skills
---

# Official Skills

Nexent ships official skills as part of the deployment. Check that the skill is installed for your tenant in **Resource Management**, then add it to the target agent in **Agent Configuration**. If the skill already appears in the agent's selection panel, [start there](#use).

## Install official skills {#install}

1. With management access, open **Resource Management → Skills**. Check the current tenant and click **Install Official Skills**.
2. All installable skills are selected by default. Clear the ones you do not need. Hover over a status icon to see **Installable**, **Installed**, or **Resource missing**.
3. Click **Confirm**. Search for the skill in the list and check that its source is `official`.

![Open Install Official Skills and select only create-docx](../assets/resource-repository/install-official.png)

Administrators can select **Auto-install official skills** when creating a tenant. The available skills depend on the packages in your deployment. If the list is empty, ask the deployment administrator to check the official package directory. If a skill shows **Resource missing**, restore its files for the tenant.

In **Resource Management → Skills**, the access dialog for an official skill with no explicit grants selects **Everyone in this tenant** by default. This reflects the view access tenant members already have. No save is needed.

## Add a skill to an agent and test it {#use}

1. Open the target agent in [Agent Configuration](../agent-configuration#edit-agent). Under **Skill management**, click **Add a skill**.

   ![Add a skill in Agent Configuration](../assets/resource-repository/add-official.png)

2. Search by name under **Official**, select the skill, enter the requested parameters, and confirm. For knowledge retrieval, specify which knowledge bases to search. For web search, supply the provider's API key. Different agents can use different settings for the same skill.

   ![Find an installed search skill under Official](../assets/resource-repository/pick-official.png)

3. Click **Debug agent**. Provide the files or content needed for the task and describe the desired result. The agent decides when to use a skill based on the request.
4. Check the answer, sources, or generated file. When the result meets your requirements, [publish a new version](../agent-configuration#debug-and-publish).

If an installed skill is missing, check the tenant and user group permissions. If execution fails, expand the execution details to check the model, tools, parameters, or sandbox mentioned in the error.

## Find official skills by task {#catalog}

### Documents and spreadsheets

| Skill | How to use it |
| --- | --- |
| `analyze-text-file` | Upload a PDF, Word document, or spreadsheet and specify the fields to extract or questions to answer. Use this for reading content. |
| `pdf` | Upload PDFs and specify which pages to extract, split, or merge and in what order. |
| `pptx` | Provide an outline or existing slide deck and describe the structure, layout, and changes. |
| `create-excel` | Provide sheet names, column headings, and data to generate a new workbook. |
| `xlsx` | Supply a workbook or data and describe the formulas, summaries, and formatting you need. |

#### `create-docx` vs. `docx` {#word}

| Skill | When to use it | Sandbox requirements |
| --- | --- | --- |
| `create-docx` | Generate a report from an outline, paragraphs, and tables, or make focused edits to an existing document. | Uses Python and `python-docx`. The `lightweight` sandbox is sufficient. |
| `docx` | Apply a Word template or work with tables of contents, headers, footers, comments, and tracked changes. | Uses Node.js to create documents. Reading and conversion may also require Pandoc and LibreOffice. Standard deployments require the [full sandbox](../../quick-start/installation) (`full`). |

### Search and retrieval

| Skill | What to configure |
| --- | --- |
| `search-knowledge-base` | Select accessible Nexent knowledge bases, search mode, and result count. Check the sources after asking a question. |
| `search-dify` | Enter the Dify URL and API key. Choose the knowledge bases and retrieval method. |
| `search-datamate` | Enter the DataMate URL, select knowledge bases, and adjust the similarity threshold if needed. |
| `search-idata` | Configure the iData URL, API key, user and knowledge space details, then select the search scope. |
| `search-web-tavily`, `search-web-linkup`, `search-web-exa` | Choose a provider you have access to and configure its API key and result count. Specify the topic, date range, and sources in your request. |

### Images, design, and web pages

| Skill | How to use it |
| --- | --- |
| `analyze-image` | Configure a vision-language model, upload images, and describe what to identify or compare. |
| `canvas-design` | Provide a topic, dimensions, and visual style for a PNG or PDF design. |
| `frontend-design` | Describe the purpose, layout, and interactions to create or improve a user interface. |
| `web-artifacts-builder` | Describe components, data, and interactions for a multi-component web page. |
| `slack-gif-creator` | Describe the animation and where it will appear to create a GIF for Slack. |

### Communication, terminal, and development

| Skill | How to use it |
| --- | --- |
| `email-utils` | Configure the mailbox, IMAP, and SMTP settings. Select the email operations you need. Check recipients and content before sending. |
| `run-shell-ssh` | Configure an authorized SSH host, port, and account. Check the target and command effects before running commands. |
| `mcp-builder` | Provide API documentation and the operations to expose as an MCP service. See [MCP Repository](./mcp-repository) for connection steps. |
| `skill-creator` | Describe the task, inputs, and acceptance criteria to create, improve, and evaluate skills. See [Skill Repository](./skill-repository#import-skill) for import steps. |

Enter keys and passwords in the relevant configuration fields. Keep them out of chat, skill instructions, and shared files.
