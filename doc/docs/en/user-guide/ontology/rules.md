# Define metadata and ontology rules

Metadata describes a document or passage, for example its type, year of publication or effective date. Ontology rules use these properties to adjust retrieval scores and influence the order of relevant results.

A policy and a list of frequently asked questions might both cover meeting room check-in. To give the policy more weight, define a `DocumentType` field and increase the score of passages with the value `Policy`.

## Define a metadata field {#metadata}

1. Open `MeetingRoomServices` under **Ontologies**, select **Metadata** and click **Create metadata**.
2. Enter `DocumentType` under **Name**. Each ontology supports up to 20 fields. Use a unique name of up to 64 bytes. Choose a **Value type** based on the information the field will hold.

   | Value type | Suitable for | Example |
   | --- | --- | --- |
   | **Text** | Names and categories | `Policy` |
   | **Number** | Counts and years | Room capacity of 12 |
   | **Date** | Effective or publication dates | January 1, 2026 |

3. For this example, select **Text** and click **Confirm**. Check the name and type in the list. The value type cannot change after creation.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/metadata.png" style="width: 100%; height: auto;" alt="Creating DocumentType as a text field" />
</div>

## Create and enable an ontology rule {#enable-rule}

1. In the same ontology, select **Ontology rules** and click **Create ontology rule**. Each ontology supports up to 100 rules.
2. Set **Rule name** to `PrioritizePolicies`. In **Description**, explain why the ranking should change. Turn on **Enabled**.
3. Choose `DocumentType` under **Metadata name**, select **Equals** for the condition and enter `Policy` as the value. Only matching passages receive the adjustment.
4. Under **Search scoring**, set **Adjustment method** to **Fixed value**, **Scoring method** to **Add** and **Adjustment factor** to `0.1`.
5. Click **Confirm**. In the list, check that **Enabled** is on for `PrioritizePolicies`.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/rule.png" style="width: 100%; height: auto;" alt="Setting the condition and score adjustment for PrioritizePolicies" />
</div>

### Adjustment and scoring methods

The **Adjustment method** determines the size of the adjustment. The **Scoring method** determines how it changes the original score.

| Setting | Effect on the score |
| --- | --- |
| **Fixed value** | Uses the same factor for all matching passages. A positive number raises the score and a negative number lowers it. |
| **Dynamic scale** | Varies the adjustment with the value of a selected field. For example, a publication year can give newer documents a larger increase. |
| **Add** | Adds the adjustment directly to the score. A score of 0.5 with a factor of 0.1 becomes 0.6. |
| **Multiply** | Adjusts the score proportionally. A score of 0.5 with a factor of 0.1 increases by 10% to 0.55. |

## Apply the rule to a knowledge base

1. [Link the ontology to the knowledge base](./link.md#bind).
2. [Enter metadata for the files](../aidp-knowledge/files.md#file-metadata). Set `DocumentType` to `Policy` for the policy and `FAQ` for the frequently asked questions. With **Equals**, the field value must match the rule exactly.
3. In the agent’s **Knowledge retrieval settings**, expand **Enhanced ranking**, select [Rule enhancement](../agent-configuration/aidp-retrieval.md#ranking) and click **Confirm**. [Compare the results](./link.md#compare) using the same question.

## Disable a rule or delete a field

To pause a rule, turn off **Enabled** in the **Ontology rules** list. The rule remains available and stops affecting scores until enabled again. Deleting a rule is permanent.

::: warning Check linked knowledge bases before deleting a field
Deleting a field on the **Metadata** tab clears its values from chunks in every linked knowledge base. To clear values for just one file, select **Delete metadata** under [More actions for that file](../aidp-knowledge/files.md#file-metadata).
:::
