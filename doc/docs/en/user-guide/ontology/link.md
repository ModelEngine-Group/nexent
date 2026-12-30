# Link and verify a knowledge base

Linking a knowledge base lets you tag passages with ontology entities, describe documents with metadata and use ontology rules when an agent retrieves information.

One ontology can serve multiple knowledge bases. Each knowledge base can link to one ontology. If you selected an ontology during creation, go directly to [Verify the link](#verify).

## Link an existing knowledge base {#bind}

You need permission to manage the ontology and edit the knowledge base. This example links the `MeetingRoomGuides` knowledge base to the `MeetingRoomServices` ontology.

1. Select **Ontologies** in the left navigation and open `MeetingRoomServices`.
2. On the **Knowledge bases** tab, click **Link knowledge base**.
3. In **Add knowledge bases**, select `MeetingRoomGuides` and click **Confirm**. The knowledge base appears in the list.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/link.png" style="width: 100%; height: auto;" alt="Selecting MeetingRoomGuides and confirming the link" />
</div>

If you cannot find the knowledge base in the selection window, check your edit permissions and whether it is already linked to another ontology.

## Verify the link {#verify}

Open `MeetingRoomGuides` in **Knowledge Base Configuration** and select **Linked ontology**. Check that `MeetingRoomServices` is listed and review its entities, metadata and ontology rules. To change the definitions, return to **Ontologies**.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/linked.png" style="width: 100%; height: auto;" alt="Checking the ontology name, entities and metadata in the knowledge base" />
</div>

- To use entity tags, [re-run tagging](./entities.md#retag) for existing documents and enable [Entity enhancement](../agent-configuration/aidp-retrieval.md#ranking) for the agent.
- To rank results by document properties, [set up and apply an ontology rule](./rules.md#enable-rule).

## Check how a rule affects ranking {#compare}

This example uses the `PrioritizePolicies` rule. Check that both [sample files](../aidp-knowledge/import.md#samples) are ingested and have a `DocumentType` value.

1. In **Knowledge base management**, select `MeetingRoomGuides`. Open the retrieval settings, temporarily turn off **Rule enhancement** and click **Confirm**.
2. [Test retrieval](../agent-configuration/aidp-retrieval.md#test) with “What happens if I miss check-in for an East Campus meeting room?” Record the order of the policy and the frequently asked questions.
3. Turn on **Rule enhancement** without changing other settings. Click **Confirm**, repeat the question and compare the order of the two files.

A rule adjusts only the scores of matching passages. If the original scores differ by more than the adjustment, the order may stay the same.

## Unlink or change an ontology {#unlink}

Unlinking stops the knowledge base from using the ontology’s entities, metadata and rules. Record any tags and field values you need to keep before switching ontologies.

1. In the ontology details, open **Knowledge bases** and click **Unbind** in the target row.
2. Verify the selection and click **Remove**. Check that the knowledge base disappears from the list.
3. To switch ontologies, open the new ontology and link the knowledge base. Check the entities, metadata values and rules again. Re-run tagging and test retrieval as needed.
