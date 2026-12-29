# AIDP Integration

Nexent integrates with the AIDP enterprise knowledge retrieval platform, offering vector, full-text, and graph retrieval channels plus their combinations. AIDP has two integration modes:

- **Platform-managed mode**: enabled via the deployment switch `ENABLE_AIDP_KNOWLEDGE`; the Knowledge Base Configuration page is fully replaced by AIDP knowledge base management, and the retrieval tool is injected automatically — transparent to end users
- **Standalone mode**: for independently deployed AIDP services; configure the connection manually through the `ind_aidp_search` tool without affecting other platform knowledge base features

## 1. Platform-managed mode

### 1.1 Prerequisites

Managed mode is configured on the deployment side; there is no UI entry:

| Environment variable | Description |
| -------------------- | ----------- |
| `ENABLE_AIDP_KNOWLEDGE` | Set to `true` to enable AIDP knowledge bases (disabled by default) |
| `AIDP_SERVER_URL` | AIDP service address |
| `AIDP_API_KEY` | AIDP API key (held by the backend; the frontend never touches it) |
| `AIDP_TENANT_ID` | AIDP tenant ID, `aidp` by default |

### 1.2 What changes when enabled

- **Knowledge Base Configuration page**: fully replaced by AIDP knowledge base management (the sidebar menu name stays unchanged)
- **Resource Management page**: the tenant "Knowledge Base" tab is hidden; knowledge bases are managed uniformly on the Knowledge Base Configuration page
- **Agent Chat**: the conversation "Current conversation knowledge bases" switches to the AIDP knowledge base tab, with a maximum of 10 knowledge bases per selection
- **Agent Evaluation**: the "Associated knowledge base" dropdown of AI-generated evaluation sets switches to AIDP knowledge bases

### 1.3 Knowledge base management

**Knowledge base list**: supports name search (server-side filtering), table/card views, column settings with resizable columns; each row shows the permission scope (private / group read-only / group editable), creator, and creation time, with "Import files" and "Delete" actions; deletion previews affected agents first.

**Creating a knowledge base**: the form has five sections — basic info, document chunking, vector generation, knowledge graph, and permissions & user groups — pre-filled with recommended defaults (512-token chunks, 10% overlap, etc.):

- **Document chunking**. Choose **Smart splitting** for FAQs, technical guides and reports. It uses headings, paragraphs and meaning to split the text. Choose **Legal clauses** for laws, contracts and judgments organized by article or clause. The following settings apply only to smart splitting.
  - **Maximum chunk length**. Try 256–512 tokens for short answers, 256–768 to keep code with its explanation, or 512–1,024 to retain context in longer reports.
  - **Overlap between chunks**. Each chunk repeats the end of the previous one. Start with 10–15%. With a limit of 512 tokens and 10% overlap, adjacent chunks share about 51 tokens. Increase overlap if search misses context across a split. Reduce it if results repeat too much content.
- **Vector generation**. Select an embedding model for vector search. This required model helps the knowledge base find passages that match the meaning of a question. To search for information in images embedded in your documents, turn on **Vision-language model (VLM)** and select a model. The model analyzes the images during indexing and makes their content searchable. This may increase processing time. Leave it off if you only need to search the document text.
- Knowledge graph: optional; supports domain selection (general/finance/medical/legal), sub-graph expansion hops, composition model, and prompt language; **once the graph is disabled it cannot be re-enabled**
- Permissions & user groups: knowledge bases created by Users are always private; other roles can choose private / group read-only / group editable and pick authorized user groups

**File management**: the knowledge base detail page provides "Uploaded files / Upload tasks / Details" tabs:

- Supports text, web page, document, spreadsheet, and image formats; up to 50 files per upload, text and spreadsheet files up to 20 MB, other types up to 1024 MB
- File statuses include ingested, deleting, and deletion failed; batch deletion allows up to 10 files per request
- Upload tasks are retained for 30 days with failure reasons and retry support
- Open an indexed file and select **Semantic chunks** to see thumbnails alongside image descriptions and formatted tables with their titles. Scroll horizontally in wide tables or select a chunk to view its details. If an image fails to load, its description remains visible. Unrecognized tables appear as plain text.
- In the AIDP POC with PDF preview enabled, switch from **Summary** to **Semantic chunks** to see the first chunk on the page you were reading. The **Document outline** on the right opens with its top level expanded. As you scroll the PDF or the chunks, the outline expands the current section and keeps the highlighted heading in view. Hover over a truncated heading to read it in full, or select a heading to jump to its page and first chunk. Page navigation still works without an outline. If the file has no page information, browse the PDF and chunks separately.
- The details page allows editing chunking and graph settings (disabling the graph is permanent), plus name, description, and permissions

### 1.4 Permissions

- **Creator**: has every permission on their own knowledge base
- **Private knowledge bases**: visible to the creator only (including admin roles)
- **Users**: can only see knowledge bases they created
- **Developers**: can see shared knowledge bases of their authorized user groups, with read-only or editable access per group settings
- **Admin roles** (Super Admin, Admin, Asset Owner): can view and edit all shared knowledge bases
- Uploading, deleting files, changing settings, and deleting the knowledge base all require edit permission

### 1.5 Using AIDP in agents and conversations

- In managed mode, the knowledge retrieval tool `aidp_search` is injected automatically into managed agents; it **does not appear in the tool pool** and requires no manual connection setup
- The retrieval scope is constrained twice: the agent's configured knowledge bases ∩ the current user's accessible knowledge bases; knowledge bases specified in the conversation scope are subject to the same permission check
- Runtime parameters: the LLM only provides **query** (the search term) and an optional **index_names** (temporarily scoped knowledge bases, up to 10)

In the conversation sources panel, each AIDP result shows the reported retrieval methods (vector, full-text or graph) and business metadata. Internal file, graph and knowledge base identifiers are hidden. If no other metadata remains, the attributes control is hidden too.

## 2. Standalone mode (ind_aidp)

Standalone mode connects directly to an independently deployed AIDP service without affecting local knowledge base features. The tool holds its own connection settings and does not participate in the managed permission system or the conversation knowledge scope.

### 2.1 Configuration steps

1. Open the Agent Configuration page and select the target agent
2. Add **ind_aidp_search** (local tool) to the agent in tool management
3. Select **Configure** on the tool row and fill in the parameters:

| Parameter | Description |
| --------- | ----------- |
| **server_url** | AIDP service address (must be an http/https URL without embedded credentials) |
| **api_key** | AIDP API key (shown as a password field) |
| **tenant_id** | AIDP tenant ID, `aidp` by default |
| **index_names** | Select from the synced list of knowledge bases (up to 10) |

4. To adjust retrieval behavior, expand the **Retrieval settings** section (see below); it shows "Default configuration" initially and "Customized" after changes, with a "Reset to default" button
5. Select **Save Configuration**

### 2.2 Retrieval settings

| Group | Parameters |
| ----- | ---------- |
| **Search method** | Vector / full-text / graph search, combinable (all three enabled by default) |
| **Result control** | Result limit top_k (10 by default, 1–100); score threshold (0–1) |
| **Reranking** | reranking_enable (enabled by default); strategy: performance-first (default) / high-accuracy / jargon-coverage |
| **Retrieval details** | Vector and full-text candidates (1–500); per-channel score thresholds (0–1); per-channel result limits (0–100, not exceeding top_k); graph reranking |
| **Enhanced retrieval** | Query rewrite, query expansion, related-chunk retrieval (disabled by default); multimodal retrieval (enabled by default, may return image and table blocks) |

The knowledge base selector paginates server-side (10 per page), supports searching the current page by name, ID, or description, and allows up to 10 selections; select **Sync** to refetch the list.

### 2.3 Differences from the managed mode

| Aspect | Platform-managed | Standalone |
| ------ | ---------------- | ---------- |
| Enablement | Deployment switch, applies to everyone | Per-agent tool addition |
| Connection settings | Environment variables (backend-held) | Filled in the tool configuration |
| Permission control | Remote catalog ∩ user permissions, auto-shrinking | Not subject to platform permissions; searches the configured knowledge bases |
| Tool visibility | System-injected, not manually selectable | Added manually from the agent tool pool |
| Multimodal results | Images embedded as safe markers in answers | Images proxied through Nexent (keys never reach the browser) |

## 3. Runtime parameters

Both modes share the same runtime parameters:

- **query**: the search query
- **index_names** (optional): knowledge base IDs for this call; defaults to the tool-configured knowledge bases, up to 10
