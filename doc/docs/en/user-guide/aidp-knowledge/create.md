# Create and manage knowledge bases

When you create a knowledge base, you choose which user groups can view or maintain its files and how the system processes imported files. This example creates a knowledge base named `MeetingRoomGuides`.

## Enter basic information and grant access

1. Select **Knowledge Base Configuration** in the left navigation and click **New knowledge base**.
2. Under **Configuration**, enter the **Knowledge base name** and **Description**.

   | Setting | Example |
   | --- | --- |
   | **Knowledge base name** | `MeetingRoomGuides` |
   | **Description** | Meeting room policies and booking questions for the East Campus. |

   Start the name with a Chinese character or an English letter. The name can contain up to 256 characters, including Chinese characters, English letters, digits and underscores.

3. Click **Set access** and select the groups. Choose **View** for readers and **Edit** for groups that import and maintain documents. Click **Confirm**.

AIDP knowledge bases only support group grants. **Everyone in this tenant** is unavailable. If no group is selected, only the creator and users who manage all AIDP knowledge bases have access. Select parent groups and subgroups separately. See [Grant access to groups](../users-and-permissions#grant-groups).

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/basic.png" style="width: 100%; height: auto;" alt="Access settings and the knowledge graph switch on the creation page" />
</div>

## When to use a knowledge graph {#graph}

A knowledge graph records objects and their relationships so an agent can connect facts across documents. For example, a campus directory lists Pine Hall on the East Campus, and an inventory lists video conferencing equipment in Pine Hall. When a user asks “Which rooms on the East Campus support video calls?”, the agent can use [graph search](../agent-configuration/aidp-retrieval.md#methods) to connect those facts and identify Pine Hall.

If users only need information stated directly in the text, such as booking procedures or check-in deadlines, you can leave the graph off and [choose a chunking method and models](#chunking).

::: warning Decide before creating the knowledge base
You can enable the graph only when creating the knowledge base. Once you turn it off, you cannot re-enable it. The system retains existing graph data and stops generating graphs for new files.
:::

### Configure the knowledge graph

1. Turn on **Knowledge graph** and expand the settings. Select the **Domain** that fits your documents. Choose **General** for meeting room information.
2. Under **Graph construction LLM model**, select a large language model. During ingestion, it follows the prompt to extract objects and their relationships. Start with the appropriate prompt language and the default template.
3. Review the following options based on the names and relationships in your documents.

   | Option | Purpose and example |
   | --- | --- |
   | **Sub-graph hop count** | Each step along a relationship is one hop. From the East Campus, reaching Pine Hall takes one hop. Reaching its equipment takes a second hop. Choose from 1 to 3 hops. |
   | **Enable synonym detection and merging** | Groups different names for the same object. For example, “Video Meeting Room” and “Video Conference Room” can refer to the same type of room. |
   | **Enable semantic disambiguation** | Uses context to distinguish objects with the same name. For example, if both campuses have a Pine Hall, each room needs its own equipment list. |

## Select a chunking method and models {#chunking}

A **document chunk** is a passage the system can retrieve individually. For example, keeping the check-in deadline and the consequences of missing it in one chunk lets the agent find both parts of the policy together.

1. Expand **Document chunking**. For instructions, frequently asked questions and reports, choose **Smart splitting** to split by headings, paragraphs and meaning. For legislation and contracts, choose **Legal clauses** to follow the structure of chapters, articles and clauses.
2. With **Smart splitting**, you can adjust the following settings. After import, [review the resulting chunks](./files.md#chunks).

   | Setting | Purpose | Example |
   | --- | --- | --- |
   | **Maximum chunk length** | Limits a passage to between 256 and 4,096 tokens. A token is a unit of text processed by the model. | Start with 512 to keep a short rule and its conditions together. |
   | **Overlap between chunks** | Repeats part of the previous passage to preserve context across a split. Choose between 1% and 40%. | A maximum length of 512 and 10% overlap gives adjacent chunks about 51 tokens in common. |

3. Expand **Vector generation** and select an **Embedding model**. It helps match passages with similar meanings and different wording, such as “never showed up” and “missed check-in”. To interpret images such as equipment diagrams, enable **Vision-language model (VLM)** and select a model.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/parameters.png" style="width: 100%; height: auto;" alt="Choosing a chunking method and an embedding model before the next step" />
</div>

## Finish creating the knowledge base

To share terminology, document categories or ranking rules with other knowledge bases, link an [ontology](../ontology.md).

- To use an existing ontology, click **Next**, select one under **Add ontology (optional)** and click **Create knowledge base**.
- To proceed without one, click **Create knowledge base** directly. You can [link an ontology later](../ontology/link.md). Each knowledge base can link to one ontology.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/choose.png" style="width: 100%; height: auto;" alt="Finding an ontology to link during knowledge base creation" />
</div>

When the knowledge base opens, [import files and track progress](./import.md).

## Maintain an existing knowledge base {#manage}

Open the knowledge base in **Knowledge Base Configuration**. Click the edit icon beside its name to update basic information. To change chunking, models or permissions, open **Details**, click the edit icon beside the setting and save your changes.

Deleting a knowledge base permanently removes it from retrieval for all agents that use it. Download any files you need to keep. Click **Delete** at the top right of the details page, check the name and confirm.
