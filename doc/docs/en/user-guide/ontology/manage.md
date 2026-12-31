# Create and manage ontologies

Create an ontology for each set of shared terms. For example, room booking and equipment management can share a `MeetingRoomServices` ontology. When a new room category is introduced, you only need to define it once.

## Create an ontology

1. Select **Ontologies** in the left navigation and click **New ontology**.
2. Enter a **Name** and **Description**. The name can contain Chinese characters, English letters, digits and underscores. It cannot start with a digit. Use the counter beside the field to stay within 64 bytes.

   | Setting | Example |
   | --- | --- |
   | **Name** | `MeetingRoomServices` |
   | **Description** | Shared room categories, document types and ranking rules. |

3. Click **Create**. Check the name and description on the details page. The top of the page shows counts for entities, metadata, rules and linked knowledge bases.

To update the name or description, click the edit icon next to the name and save your changes.

## Import ontology data

Use a file exported from an existing ontology to import entities and relationships into the current one. The import adds new entries and skips records whose English identifier and object type both match an existing record.

1. Open the target ontology. Click **More actions** at the top right of the details page and select **Import ontology**.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/transfer.png" style="width: 100%; height: auto;" alt="The Import ontology and Export ontology actions on the details page" />
</div>

2. Select or drag in a `.json` file. Review the object counts and validation results in the preview.
3. If the preview reports duplicate identifiers, missing names or references to missing entities, correct the file and select it again.
4. Click **Start import** to see the number of imported and skipped records. For more than 200 items, the import runs in the background. Track it in **Task center**.

## Check results in the task center

1. Return to **Ontologies** and click **Task center** at the top right.
2. Use the task identifier, type and start time to locate the task. Check its status and progress.
3. If the status is **Partially succeeded** or **Failed**, click **Details** to identify the cause and affected records. Check what was saved before correcting and importing the remaining records.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/center.png" style="width: 100%; height: auto;" alt="Checking the status and details of an ontology import task" />
</div>

## Export ontology data

On the details page, choose **More actions** > **Export ontology**. Select the **Object kind**. To export entity properties or relationships as well, select **Include properties** or **Include relations**. Click **Export** to download the file.

## Delete an ontology

Deleting an ontology unlinks all its knowledge bases and stops synchronization of entities and metadata. To stop using the ontology for just one knowledge base, [unlink that knowledge base](./link.md#unlink).

Before deleting an ontology, review the **Knowledge bases** tab and export any data you need to keep. Click **Delete** on the details page, check the name, type “Delete” and click **OK**.
