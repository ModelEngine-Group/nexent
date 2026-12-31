# Ontologies

An ontology defines terms, document properties and ranking rules that multiple knowledge bases can share.

For example, facilities staff maintain a room policy, while a separate team maintains an equipment inventory. By linking their knowledge bases to one ontology, both teams can classify “Video Meeting Room” as a type of “Meeting Room” and use the same document type field to distinguish policies from inventories.

## Open the Ontologies page

Sign in to Nexent and select **Ontologies** in the left navigation. Search for an ontology by name or click **New ontology**.

<div style="display: flex; justify-content: left;">
  <img src="./assets/aidp/ontology.png" style="width: 100%; height: auto;" alt="The New ontology action and MeetingRoomServices in the ontology list" />
</div>

Click an ontology name to open the following tabs on its details page.

| Tab | Purpose | Example |
| --- | --- | --- |
| **Entities** | Define objects, concepts, categories and synonyms. | Set “Video Meeting Room” and “Video Conference Room” as synonyms. |
| **Metadata** | Define fields that describe documents or passages. | Create fields such as `DocumentType` and `EffectiveDate`. |
| **Ontology rules** | Adjust retrieval scores based on field values. | Give relevant passages a higher score when the document type is `Policy`. |
| **Knowledge bases** | Manage the knowledge bases that use these definitions. | Link `MeetingRoomGuides`. |

## Use an ontology

1. [Create an ontology](./ontology/manage.md). You can import existing ontology data.
2. [Manage entities and relationships](./ontology/entities.md) or [define metadata and ontology rules](./ontology/rules.md) as needed.
3. [Link and verify a knowledge base](./ontology/link.md). Apply entity tags or enter metadata values for the relevant chunks, then test retrieval in the agent.
