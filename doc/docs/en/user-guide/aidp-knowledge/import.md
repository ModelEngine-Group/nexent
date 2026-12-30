# Import files and track progress

When you import files, AIDP extracts the content and splits it into chunks using the knowledge base settings. A **successful upload** means the transfer is complete. The agent can search the file once its status changes to **Ingested**.

## Prepare the files

Check that you have permission to edit the knowledge base. You can select up to 1,000 files with a combined size of up to 10 GB.

| File extensions | Maximum size per file |
| --- | --- |
| `.txt`, `.json`, `.md`, `.html`, `.xls`, `.xlsx`, `.csv` | 20 MB |
| `.markdown`, `.pdf`, `.doc`, `.docx`, `.ppt`, `.pptx`, `.png`, `.jpeg`, `.jpg`, `.bmp` | 1,024 MB |

### Sample files {#samples}

To try the [retrieval test](../agent-configuration/aidp-retrieval.md#test) and [ontology rule](../ontology/rules.md) examples, save the following passages in separate text files and import them into `MeetingRoomGuides`.

| File name | Sample content |
| --- | --- |
| `East Campus Meeting Room Policy.txt` | Reserve a video meeting room in advance. Check in within 15 minutes of the scheduled start. If no one checks in within 15 minutes, the room becomes available for other employees to book. |
| `East Campus Meeting Room FAQ.txt` | What happens if nobody checks in on time? The room becomes available to others. See the East Campus Meeting Room Policy for the check-in deadline. |

## Import local files

1. In **Knowledge Base Configuration**, click the knowledge base name and open **Files**.
2. Click **Import files**, then **Select local files**. You can also drag files into the upload area.
3. Check the file names and sizes. To remove a file from the upload list, click its delete icon.
4. Click **Import**. The upload window shows the number of successful and failed uploads.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/upload.png" style="width: 100%; height: auto;" alt="Selecting and importing local meeting room documents" />
</div>

## Check processing progress

1. Open **Upload tasks** and locate the task by file name. The page summarizes extraction activity over the past 30 days.
2. Click **Details** in the file row to see each processing stage, its progress and its outcome.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/tasks.png" style="width: 100%; height: auto;" alt="Status and Details in the Upload tasks list" />
</div>

The task details show progress by stage. **Chunking** splits the document into passages. **Embedding** and **Vector ingestion** convert and store these passages for searches by meaning. If the knowledge graph is enabled, you can also track **Graph ingestion**.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/detail.png" style="width: 100%; height: auto;" alt="Overall progress and processing stages for the East Campus Meeting Room Policy" />
</div>

When the task shows **Succeeded**, return to **Files** and check that the file is **Ingested**. Click its name to [review the document chunks](./files.md#chunks).

## Resolve file processing issues

| Symptom | What to do |
| --- | --- |
| The file fails to upload | Read the message in the upload window. Check the extension, individual size, number of files and total size. Correct the issue and import the failed files again. |
| Upload succeeds but extraction fails | Open **Details** under **Upload tasks** to identify the failed stage and the cause. Resolve the issue, select the failed tasks and click **Retry extraction**. Check the new status. |
| The task succeeds but the file list has not updated | Return to **Files** and click the refresh icon. Check that you opened the knowledge base used for the import. |
