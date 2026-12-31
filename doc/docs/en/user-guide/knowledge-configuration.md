# Knowledge Base Configuration

When you upload a document to a built-in Nexent knowledge base, Nexent splits it into searchable passages called chunks. To get started, create a knowledge base, wait for the document to show **Ready**, then add the knowledge base to an agent. To connect an existing AIDP knowledge base, see [AIDP knowledge bases](./aidp-knowledge).

## Find or create a knowledge base

Open **Knowledge Base Configuration** in the left navigation. To add documents to an existing knowledge base, search by name or description, or click **Filter by tags**. Each card shows the embedding model, storage usage, document count, and chunk count. Click a card to open its details.

<figure style="position: relative; margin: 16px 0">
  <img src="./assets/knowledge-base/knowledge-catalog.png" alt="Search, tag filter, and Create knowledge base in the catalog" />
  <svg aria-hidden="true" viewBox="0 0 960 540" style="position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none" fill="none" stroke="#eb252c" stroke-width="1.7">
    <rect x="38" y="34" width="532" height="22" rx="3" />
    <rect x="851" y="34" width="101" height="22" rx="3" />
  </svg>
</figure>

1. Click **Create knowledge base** in the upper right. In the panel that opens, enter a unique **Knowledge base name**.
2. Select an **Embedding model**. Choose a text embedding model for text documents or a compatible multimodal model for content that includes images. The model stays associated with the knowledge base after creation. Click **Model parameters** to check its settings first.
3. Under **Upload documents**, click to select files or drag them into the drop zone. **Select at least one file.** You can add several at once.
4. Under **Advanced settings**, choose whether to keep document copies and optionally enter a storage quota. Keep copies if you want to preview the originals online.
5. Review **Access permissions**. The default is **Private**. To share the knowledge base, follow the [access instructions](#set-access-permissions) below.
6. Click **Create and enter** and track progress under **Documents**. If the button is disabled, check that the name is unique and that you selected a model and a file. If you chose **Selected groups**, select at least one group.

<figure style="position: relative; margin: 16px 0">
  <img src="./assets/knowledge-base/create-knowledge-base.png" alt="Creation panel with the name, embedding model, required file upload, and Private selected" />
  <svg aria-hidden="true" viewBox="0 0 960 540" style="position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none" fill="none" stroke="#eb252c" stroke-width="1.7">
    <rect x="591" y="46" width="362" height="232" rx="3" />
    <rect x="591" y="428" width="362" height="57" rx="3" />
  </svg>
</figure>

To rename a knowledge base, hover over its name at the top of the details page and click the pencil icon. Press **Enter** or click outside the field to save. Press **Esc** to cancel. Renaming requires editing access.

### Choose a document copy policy and storage quota

- **Preserve document copy** lets you preview the original online. **Keep chunks only** saves space but disables original file previews for those documents. After creation, you can change **Retain document copies** on the right of the details page. The change applies only to documents processed afterward.
- Nexent checks your current access to the knowledge base before previewing an original or issuing a download link. Contact the knowledge base administrator if access was revoked or the file cannot be matched to its source.
- **Storage quota** accepts GB or MB. Leave it blank for no separate limit on this knowledge base. Private knowledge bases enforce this limit, and 0 blocks uploads. Shared knowledge bases display it for reference.
- Regular users can check their personal knowledge base usage at the bottom of the catalog. Personal or tenant limits may still apply even if the card shows **Unlimited**. Reaching a limit does not delete existing content. See [Knowledge base capacity and quotas](./resource-management#_4-4-knowledge-base-capacity-and-quotas).

## Set access permissions

Look for **Access permissions** at the bottom of the creation panel or on the right of the details page. Available settings depend on your account permissions. **Create and enter** applies the initial settings. On the details page, valid changes save automatically. If a change would remove your viewing or editing access, review the confirmation carefully.

| Scope | Who can use the knowledge base |
| --- | --- |
| **Private** | The creator can use it without sharing it with any group. |
| **Selected groups** | Choose **View** or **Edit** for each group. View allows members to read and search content. Edit also lets them maintain content within the limits of their role. |
| **Everyone in this tenant** | All current and future tenant members can view and use the knowledge base. This option grants no editing rights. |

For example, to let only the Finance group look up expense policies, choose **Selected groups**, select Finance, and keep **View**. The creator can still manage the knowledge base even if they are outside Finance. Other members of the creator’s own group do not automatically gain access.

1. Choose **Selected groups**, search by group name, and select the groups to share with. Parent and child groups have independent permissions. Selecting a parent does not grant access to its children.
2. Adjust each row in the **Permission** column or use **Set permissions in bulk** to change all selected groups together. Check the selected group count before applying a bulk change.
3. To remove all group grants, choose **Private**. **Selected groups** requires at least one group.

The header checkbox selects across pages. Previously checked groups still receive bulk changes even if a search hides them. See [Grant access to groups](./users-and-permissions#grant-groups) for an example.

<figure style="position: relative; margin: 16px 0">
  <img src="./assets/knowledge-base/knowledge-base-permission.png" alt="Group permissions, the bulk permissions menu, and Retain document copies in the details panel" />
  <svg aria-hidden="true" viewBox="0 0 960 540" style="position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none" fill="none" stroke="#eb252c" stroke-width="1.7">
    <rect x="661" y="282" width="220" height="198" rx="3" />
    <rect x="661" y="482" width="220" height="28" rx="3" />
  </svg>
</figure>

## Upload documents and check their status

1. Open the knowledge base and click **Upload documents** in the upper right. Select files or drag them into the drop zone. Hover over the question mark next to the button to check supported formats and the current per-file size limit.
2. Under **Documents**, search by filename or click **Filter by tags**. Use **Add Tag** under the knowledge base name to categorize the entire knowledge base. Tags on a document row apply only to that file.
3. Check the status and chunk count. You can leave after uploading. Status updates resume for unfinished documents when you return. Click **Refresh** to check immediately.

<figure style="position: relative; margin: 16px 0">
  <img src="./assets/knowledge-base/document-formats.png" alt="Supported file formats next to Upload documents and the View chunks action on a ready document" />
  <svg aria-hidden="true" viewBox="0 0 960 540" style="position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none" fill="none" stroke="#eb252c" stroke-width="1.7">
    <rect x="603" y="40" width="149" height="164" rx="3" />
    <rect x="532" y="200" width="38" height="20" rx="3" />
  </svg>
</figure>

### Supported file formats

- Documents and e-books include `.pdf`, `.doc`, `.docx`, `.ppt`, `.pptx`, and `.epub`.
- Spreadsheets and data files include `.xls`, `.xlsx`, `.csv`, `.json`, and `.xml`.
- Text and web pages include `.txt`, `.md`, `.html`, and `.htm`.

The default limit is **100 MB per file**. Administrators can change `MAX_KNOWLEDGE_FILE_SIZE_MB` in [system settings](./operations/configuration#file-upload). A gateway or reverse proxy may impose a lower limit. For scanned PDFs containing only images, run optical character recognition first and upload a searchable copy.

### Document processing status

| Status | What to do |
| --- | --- |
| Waiting to Process, Waiting to Forward | The file is queued. Avoid uploading it again. |
| Waiting for ingestion service to recover | Wait for recovery. Contact an administrator if the status persists. |
| Processing, Forwarding | Nexent is extracting content or indexing chunks. Hover over the status icon for progress. |
| Ready | You can search the document. Click **View chunks** to check the extracted content. |
| Process Failed, Forward Failed | Hover over the question mark next to the status for details. Check the file content, format, size, and available storage. Contact an administrator for embedding model or storage service errors. |

## View and maintain chunks

Under **Documents**, click **View chunks** on a row to inspect that file. You can also open **Chunk Details** and select a file from the document list.

- Enter a question or keywords in **Search chunk content** to search the entire knowledge base. Results can include other files even when you have selected a document. Clear the search to return to that document.
- If you have editing access, select a specific document and click **Create chunk** to add missing content. You can also edit or delete a chunk. Search again to check the result.
- Use the download button on a chunk to save its text as a `.txt` file.

## Write a knowledge base summary

The summary helps the agent decide when to search this knowledge base. Describe the scope and the questions it covers. For example, “This knowledge base covers the 2026 domestic travel policy, including accommodation limits, transport reimbursement, and approvals. It excludes international travel.”

1. Under **Knowledge Base Summary** on the right, select a language model and click **Summarize Now**. Nexent saves the summary after generation.
2. To write or revise the summary yourself, edit the text and click outside the box to save. If saving fails, stay on the page, review the retained draft, and click **Retry**.
3. For frequently updated content, change **Auto summary** from **Off** to every 1, 3, or 6 hours, every day, or every week.

<figure style="position: relative; margin: 16px 0">
  <img src="./assets/knowledge-base/summary-knowledge-base.png" alt="Model selection, Summarize Now, and the expanded Auto summary schedule" />
  <svg aria-hidden="true" viewBox="0 0 960 540" style="position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none" fill="none" stroke="#eb252c" stroke-width="1.7">
    <rect x="661" y="129" width="220" height="155" rx="3" />
  </svg>
</figure>

## Test retrieval with an agent

Open [agent configuration](./agent-configuration) and add the knowledge base under **Knowledge base management**. [Start a chat](./start-chat), ask a question with a clear answer in a document, and check whether the retrieval results contain the expected chunk. Compare the response with the source. **Ready** means the document is searchable, but individual queries may return no matches.

If the creator can retrieve content but a colleague cannot, check access to both the agent and the knowledge base. **Sharing an agent does not automatically share its private knowledge bases.** Grant the colleague’s group **View** access to the knowledge base separately.

## Delete documents or knowledge bases

Back up any content you need and check which agents still use the knowledge base. **Deleting a knowledge base is irreversible.**

- To delete one document, find its row under **Documents**, click **Delete**, and confirm.
- To delete the entire knowledge base, click **Delete knowledge base** in the upper right of its details page. Check the name and affected agents before confirming.
- To delete several knowledge bases, return to the catalog, click **Manage in bulk**, select the targets, and click **Delete selected**. **Select this page** applies only to the current page. If a request fails, the affected knowledge base stays selected. Check the reason before retrying.

You can leave after seeing “Deletion requested.” Storage is released when background cleanup finishes. If some files still cannot be cleaned up, contact an administrator. For other issues, see the [FAQ](../quick-start/faq.md).
