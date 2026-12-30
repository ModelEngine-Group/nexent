# Manage entities and relationships

An entity represents an object or concept to identify in documents, such as “Meeting Room” or “Video Meeting Room”. Relationships describe how these concepts are classified and which names have the same meaning.

Once the ontology is linked to a knowledge base, the system can use these entities to tag document chunks. When [entity enhancement](../agent-configuration/aidp-retrieval.md#ranking) is enabled, the agent uses entity matches in the question and documents to rank results.

## Create entities and define relationships

This example creates a parent and child entity in an [existing ontology](./manage.md).

| Entity name | English identifier | Description |
| --- | --- | --- |
| Meeting Room | `MeetingRoom` | A room that employees can reserve for meetings. |
| Video Meeting Room | `VideoMeetingRoom` | A meeting room equipped for video calls. |

Nexent uses the English identifier to reference the entity. Start with an English letter and use up to 64 English letters, digits or underscores. The last character cannot be an underscore.

1. Open `MeetingRoomServices` under **Ontologies**. Select **Entities** and click **Create entity**.
2. Fill in **Entity name**, **English identifier** and **Description** for “Meeting Room” as shown above, then click **Confirm**.
3. Click **Create entity** again and enter the details for “Video Meeting Room”. Under **Entity relations**, search for “Meeting Room” in **Parent entities** and select it.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/entity.png" style="width: 100%; height: auto;" alt="Selecting Meeting Room as the parent of Video Meeting Room" />
</div>

4. Click **Confirm**. In the list, check the parent of “Video Meeting Room” and the child of “Meeting Room”. If a relationship was not saved, click **Edit** in that row to add it.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/relations.png" style="width: 100%; height: auto;" alt="Checking the hierarchy and locating Re-run tagging on the Entities tab" />
</div>

### Choose a relationship

Search for existing entities by name or English identifier. An entity cannot be both the parent and the child of the same entity.

| Relationship | When to use it | Example |
| --- | --- | --- |
| **Parent entities** | A broader category that includes the current entity. | Select “Meeting Room” as the parent of “Video Meeting Room”. |
| **Synonyms** | Another entity with the same meaning. | If “Video Conference Room” already exists and means the same thing, select it as a synonym. |
| **Child entities** | A more specific category within the current entity. | “Video Meeting Room” can be a child of “Meeting Room”. |

## Update entity tags on existing chunks {#retag}

If you added or updated entities after importing files, [link the knowledge base](./link.md) and use **Re-run tagging** to apply the latest definitions to existing chunks.

1. On **Entities**, click **Re-run tagging**.
2. Select the knowledge bases to update and click **Confirm**. The system checks every chunk in each selected knowledge base.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/retag.png" style="width: 100%; height: auto;" alt="Selecting the knowledge bases to update before submitting a tagging task" />
</div>

After processing, open a file in the knowledge base and [review the tags](../aidp-knowledge/files.md#chunks) below the relevant passages on **Semantic chunks**.

## Edit or delete an entity

Click **Edit** in the entity row to update its name, description or relationships. Save and check the list. Deleting an entity also removes its parent, child and synonym relationships. Existing chunk tags may remain until the next metadata update or tag synchronization. Review the impact before clicking **Delete** and confirming.
