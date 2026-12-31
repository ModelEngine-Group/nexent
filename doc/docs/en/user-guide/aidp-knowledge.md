# AIDP knowledge bases

Huawei AI Data Platform (AIDP) provides knowledge base management and search. Once Nexent is connected to AIDP, you can create knowledge bases to manage policies, product manuals and operating procedures. Agents can search the knowledge bases you select for information to support their answers.

## Open the knowledge base page

Sign in to Nexent and select **Knowledge Base Configuration** in the left navigation. Search for a knowledge base by name or click **New knowledge base**.

<div style="display: flex; justify-content: left;">
  <img src="./assets/aidp/knowledge.png" style="width: 100%; height: auto;" alt="New knowledge base and MeetingRoomGuides on the Knowledge Base Configuration page" />
</div>

Click a knowledge base name to open the following tabs on its details page.

| Tab | Purpose |
| --- | --- |
| **Files** | Import and manage files, check their status and [review and edit document chunks](./aidp-knowledge/files.md). |
| **Upload tasks** | Track processing, check errors and retry extraction for failed files. |
| **Triple management** | [Manage term aliases](./aidp-knowledge/aliases.md) in a knowledge base with a knowledge graph. |
| **Details** | Review and edit chunking, models, knowledge graph settings and access permissions. |
| **Linked ontology** | View the [ontology](./ontology.md) linked to this knowledge base, including its entities, metadata and rules. |

## Get started with a knowledge base

1. [Create a knowledge base](./aidp-knowledge/create.md), grant access to user groups and choose how to process documents. Enable the knowledge graph during creation if you need to search by relationships between objects in your documents.
2. [Import files](./aidp-knowledge/import.md). When a file shows **Ingested**, click its name to check that the extracted content is complete.
3. [Configure retrieval for an agent](./agent-configuration/aidp-retrieval.md). Add the knowledge base and run a test to check that the results contain the information the agent needs.
