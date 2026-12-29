# Configure AIDP knowledge base retrieval

In **Knowledge base management**, you can select knowledge bases for an agent and specify how to search them, how many results to return and how to rank those results. When the agent searches during a conversation, it uses the same settings for all selected knowledge bases.

## Select knowledge bases for the agent {#select}

Check that you can edit the agent and that the files you want to search are ingested. This example uses the [sample files](../aidp-knowledge/import.md#samples) in `MeetingRoomGuides`.

1. Select **Agent Configuration** in the left navigation, open the agent and expand **Knowledge base management**.
2. Click **Add a knowledge base**, find `MeetingRoomGuides` by name, select it and click **Confirm**. You can select up to 10 knowledge bases.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/select.png" style="width: 100%; height: auto;" alt="Selecting MeetingRoomGuides and confirming the selection" />
</div>

3. In **Knowledge base management**, check that `MeetingRoomGuides` appears in the list. Click the gear icon on the right of the section heading to open **Knowledge retrieval settings**.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/agent.png" style="width: 100%; height: auto;" alt="The add button and the retrieval settings gear in the agent editor" />
</div>

## Choose a retrieval method {#methods}

For a first test, use the default **Hybrid search**. If users typically ask about specific names, identifiers or relationships, use the table to choose the most suitable method.

| Method | When to use it | Example |
| --- | --- | --- |
| **Vector search** | Find passages by meaning, even when the wording differs. | “What if I book a room and never show up?” |
| **Full text search** | Find an exact name, number or keyword. | “East Campus Meeting Room Policy” |
| **Graph search** | Follow relationships in documents processed with a [knowledge graph](../aidp-knowledge/create.md#graph). | “Which rooms on the East Campus have video conferencing equipment?” |
| **Hybrid search** | Choose at least two methods under **Retrieval combination**. All three are selected by default. | Find both “East Campus” and different ways of describing a missed check-in. |

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/retrieval.png" style="width: 100%; height: auto;" alt="Hybrid search, the total result limit and the selected retrieval methods" />
</div>

Click **Confirm** to apply the settings. You can leave the other options at their defaults for the first test.

## Test retrieval {#test}

Use a retrieval test to check whether the passages contain all the relevant information and appear in a useful order.

1. In **Knowledge base management**, click **Test retrieval**.
2. On the **Form** tab, check that the knowledge base list (`index_names`) includes `MeetingRoomGuides`. Enter “East Campus” in the query field (`query`) and click **Run search**.
3. In the test results, check the file name (`title`) and passage (`text`). Look for the East Campus Meeting Room Policy, the 15-minute check-in deadline and the consequence of missing it.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/test.png" style="width: 100%; height: auto;" alt="Searching for East Campus and checking the returned policy and check-in deadline" />
</div>

Try a full question such as “How long do I have to check in before my booking is released?” If the results omit key details, adjust the settings below. Change one setting at a time, click **Confirm** and repeat the same question to compare results. When you are satisfied, [debug and publish the agent](../agent-configuration.md#debug-and-publish).

## Control the number and relevance of results {#limits}

**Total result limit** sets the maximum number of results. It defaults to 10 and accepts values from 1 to 100. **Result score threshold** sets the minimum score for final results. It defaults to 0 and ranges from 0 to 1. Raising the threshold can reduce irrelevant results but may also exclude useful passages.

Expand **Retrieval details** to adjust settings for individual methods.

| Setting | Default and range | How to adjust it |
| --- | --- | --- |
| **Initial candidates** | 10 each for vector and full text search, from 1 to 500 | Sets how many passages each method finds before ranking. Each value must be at least as large as its result cap. Larger values can increase response time. |
| **Retrieval score threshold** | 0 for each method, from 0 to 1 | Sets a separate minimum score for each method. If one method misses relevant passages, try lowering its threshold. |
| **Vector/full-text result cap** | 5, from 1 to 100 | Vector and full text search share this cap when both are selected. If only one is selected, the cap applies to that method. |
| **Graph result cap** | 5, from 1 to 100 | Limits graph results. When combined with vector or full text search, the two caps must add up to no more than the total result limit. |

When **Initial candidates** shows **Following the total result limit**, changing the total limit updates the candidate count as well. If you set a separate count, check it whenever you adjust the total limit.

For example, to allow more text results in hybrid search, set the total limit to 10. Lower **Graph result cap** to 4, then raise **Vector/full-text result cap** to 6. When results are reranked together, the caps limit how many passages enter ranking. The final counts also depend on the scores.

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/limits.png" style="width: 100%; height: auto;" alt="A shared vector and full-text cap of six and a graph cap of four" />
</div>

**Return retrieval subgraph** is off by default. Enable it to view relationships between entities when the results include a graph. Graph search still works with this option off.

## Rerank results {#rerank}

**Result reranking** is on by default. It reassesses the retrieved passages to place the most relevant ones first.

| Reranking strategy | When to choose it |
| --- | --- |
| **Performance** | The default for routine searches. |
| **High accuracy** | Several passages are similar and you need a closer match to the question. |
| **Jargon coverage first** | A question includes several specialized terms or synonyms and you want passages that cover more of them. |

**Graph reranking** is on by default and requires **Result reranking**. When enabled, graph results are ranked alongside the other results and duplicates are merged. When disabled, the system processes graph results separately and then combines the lists.

## Enhance retrieval {#enhance}

Expand **Enhanced retrieval** if the wording differs from your documents or the passages lack context.

| Setting | Default | Effect |
| --- | --- | --- |
| **Query rewrite** | Off | Rephrases “What if I book a room and never show up?” as a single query closer to the policy language, such as “What happens after a missed check-in?” |
| **Query expansion** | Off | Searches several related expressions, such as “room check-in deadline” and “automatic room release”, then merges the results. This can take longer. |
| **Related search** | Off | Uses existing relationships to add related passages. For example, it can supplement a check-in deadline with the linked room release policy. |
| **Multimodal retrieval** | On | Searches text, images and tables. Available results depend on the source documents and how they were processed during ingestion. |

<div style="display: flex; justify-content: left;">
  <img src="../assets/aidp/enhance.png" style="width: 100%; height: auto;" alt="Expanded retrieval and ranking options" />
</div>

## Enhance ranking {#ranking}

To take file names, business terms or document properties into account, expand **Enhanced ranking** and choose the relevant options. All are off by default.

| Option | When to use it | Preparation |
| --- | --- | --- |
| **File name** | Give more weight to file names that match the query, such as “East Campus Meeting Room Policy”. | Use names that describe the files accurately. |
| **Entity enhancement** | Prioritize passages related to a defined concept such as “Video Meeting Room”. | [Link an ontology](../ontology/link.md) and [tag the document chunks](../ontology/entities.md#retag). |
| **Rule enhancement** | Adjust scores by document properties, for example to prioritize policies over frequently asked questions. | [Set up and apply an ontology rule](../ontology/rules.md#enable-rule). Check that the file metadata matches the rule. |

## Troubleshooting

| Issue | What to check |
| --- | --- |
| You cannot start a test | Check that you can edit the agent, that at least one selected knowledge base is accessible and that the query is filled in. |
| No results appear | Check that the file is **Ingested** and [review the chunks](../aidp-knowledge/files.md#chunks) for the passage. Try keywords from the original text, then check the [retrieval and result score thresholds](#limits). |
| A title finds the passage but an everyday question misses it | Use vector search or include it in hybrid search. You can also try [query rewrite or expansion](#enhance). |
| Relevant passages rank too low | Adjust the [reranking strategy](#rerank). If you use ontology rules, check field values, rule status and [Rule enhancement](#ranking). |
| You cannot confirm the settings | Select at least two methods for hybrid search. Check that the caps fit within the total limit and each initial candidate count is at least as high as its cap. |

To reset the settings, click **Restore defaults** in **Knowledge retrieval settings**, then click **Confirm**.
