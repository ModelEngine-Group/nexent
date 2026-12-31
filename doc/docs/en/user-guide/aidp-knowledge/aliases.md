# Manage term aliases

In a knowledge base with a [knowledge graph](./create.md#graph), use **Triple management** to check different names for the same object. For example, adding “Video Conference Room” as an alias for “Video Meeting Room” lets the graph associate both names with one standard term.

## Look up an alias

1. Open the knowledge base in **Knowledge Base Configuration** and select **Triple management**.
2. Enter a complete alias or standard term, such as “Video Meeting Room”. The search is case-sensitive.
3. Press Enter or click **Search** to view the matching records.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/alias.png" style="width: 100%; height: auto;" alt="Entering the complete standard term in Triple management" />
</div>

## Confirm or correct a mapping

Compare **Alias** and **Standard name (term)**. Use the match score as a guide and check the context in the documents to decide whether both names refer to the same thing.

- For a correct mapping, click **Confirm** and check that the status changes to **Confirmed**. To approve several verified rows together, select them and click **Confirm selected**.
- To correct a mapping, click the **Edit** icon in its row. Check the current standard term, enter an existing term from the knowledge base under **New standard term** and click **Save**. Saving an unconfirmed mapping also confirms it.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/mapping.png" style="width: 100%; height: auto;" alt="Checking the alias Video Conference Room against the standard term Video Meeting Room" />
</div>

## Import multiple aliases

1. On **Triple management**, click **Import**, then **Download template**.
2. Keep the template headers and a single data worksheet. Fill in each alias and its standard term. The standard term must already exist in the knowledge base. Use different names for the alias and standard term and remove duplicate entries.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/template.png" style="width: 100%; height: auto;" alt="Downloading the alias template and selecting a completed workbook" />
</div>

3. Save the workbook as an `.xlsx` file. Select one file at a time, up to 20 MB. Click the upload area to select the file or drag it there.
4. Review the validation results. Correct any rows identified in the messages and upload the file again. Check the preview and click **Import**.
5. After import, search for a complete alias from the file. Check its standard term and confirmation status.

If the import stops, check which entries were saved. Import only the missing entries again.
