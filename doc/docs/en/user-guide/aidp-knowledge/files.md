# Manage files and document chunks

After a file is ingested, you can review the passages available to agents, correct extraction errors and add missing text.

## Review and edit chunks {#chunks}

Open the knowledge base in **Knowledge Base Configuration**. On **Files**, locate a file with the **Ingested** status.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/files.png" style="width: 100%; height: auto;" alt="Ingested files, the link to document chunks and the Add metadata action" />
</div>

1. Click the file name to open **Semantic chunks**. Search for words from the original passage, such as “check in”. Check that the passage includes both the 15-minute deadline and what happens when the deadline passes.
2. To correct an extraction error, click the **Edit** icon on the chunk and compare the text with the original. To supply a missing passage, click **Add chunk** and enter the text.
3. Click **Confirm**. The system processes the updated chunk again. Review the text in the list and [test retrieval](../agent-configuration/aidp-retrieval.md#test) to check that the updated passage appears.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/chunk.png" style="width: 100%; height: auto;" alt="A passage with the check-in deadline, the Video Meeting Room tag and DocumentType" />
</div>

## Add tags and metadata to chunks

After you [link an ontology](../ontology/link.md), you can annotate chunks with its entities and metadata fields.

| Information | Purpose | Example |
| --- | --- | --- |
| **Tags** | Identify the subject of a passage for entity enhancement. | Tag the passage about video room check-in with “Video Meeting Room”. |
| **Metadata** | Describe a document so ontology rules can determine which passages receive a score adjustment. | Set `DocumentType` to `Policy` for the entire file. |

For a single chunk, click **Edit**. Add a row under **Tags** and select an entity, or select a field under **Metadata** and enter its value. Click **Confirm**.

To update tags for a whole file, choose **More actions** > **Edit tags** on the **Files** tab. **Saving replaces all tags on the selected files.** Select every tag you want to keep. Confirming an empty selection clears the existing tags.

## Enter file metadata {#file-metadata}

File metadata applies to every chunk in the selected files and **replaces any existing value for the same field**. To assign the same value to several files, select them and use **More actions** above the list.

This example uses the [DocumentType field](../ontology/rules.md#metadata) defined in the linked ontology.

1. In the East Campus Meeting Room Policy row, choose **More actions** > **Add metadata**.
2. In **Edit file metadata**, click **Add** and select `DocumentType`. Check the type, enter `Policy` under **Value** and click **Confirm**.
3. Repeat for the East Campus Meeting Room FAQ, setting `DocumentType` to `FAQ`.
4. Open **Semantic chunks** for each file and check the field and value below the text. Use the same spelling as in the ontology rule.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/file-value.png" style="width: 100%; height: auto;" alt="Setting DocumentType for every chunk in the policy file" />
</div>

To remove values, choose **More actions** > **Delete metadata**. Review the files and fields before confirming. This permanently clears those values from all chunks in the selected files. The field definition remains in the ontology.

## Download and delete content

- **Download a file** by clicking the download icon in its row on the **Files** tab. This saves the original file.
- **Delete chunks** using the delete icon on a chunk or by selecting several chunks and clicking **Delete**. Check the content and count before confirming. Deleted chunks can no longer be retrieved.
- **Delete a file** only after downloading any copy you need to keep. Deletion is permanent. On the **Files** tab, click the delete icon in the corresponding row, verify the file name and confirm.
