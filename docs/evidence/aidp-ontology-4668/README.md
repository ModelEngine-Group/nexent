# AIDP ontology and knowledge management · PR [#4668](https://github.com/ModelEngine-Group/nexent/pull/4668)

## Retrieval, metadata and rule checks

Chromium ran against the Windows frontend and WSL services built from [60cd5f1cc](https://github.com/ModelEngine-Group/nexent/commit/60cd5f1cc377e0182f3ab4588c355892404973dd). These checks used an isolated database, Redis and an AIDP simulator. The retrieval switch and advanced filter were also exercised as mounted production components. Live rule scoring remains unverified.

### Retrieval subgraphs

Graph retrieval starts with the trace switch off. Turning off reranking leaves the switch usable. Switching to vector retrieval hides the control, and returning to mixed retrieval preserves the choice. The SDK protocol tests checked both wrappers and the signed AgentOS transport case checked shared knowledge scope. In PostgreSQL, the combined migration added each missing descriptor to three test rows, preserved existing definitions, and updated zero rows on its second execution.

![Graph retrieval with a trace requested and reranking off](trace.png)

### Dates and metadata

Both Shanghai and Los Angeles browser sessions saved a single `before` condition with the string `2026-12-19 10:30:30`. The date range from 10:30:10 through 10:30:50 on December 19 in UTC+8 produced `[1797647410, 1797647450]`. Both browsers showed the same times in rule details and on edit. Equal bounds blocked submission. A scale of `1e308` remained finite and was accepted.

| Creating a date rule in Shanghai | Viewing the second rule in Los Angeles |
| --- | --- |
| ![Date conditions and both endpoints include seconds](daterule.png) | ![The date range is unchanged in another browser time zone](us-dateruledetail.png) |

The metadata form accepted 64 ASCII bytes and rejected 65 ASCII bytes and 22 Chinese characters. The advanced filter accepted 85 Chinese characters followed by one ASCII byte and rejected 86 Chinese characters. Numeric checks accepted the maximum safe integer and rejected the next integer. JSON entry distinguished numbers from quoted digits, preserved explicit nulls and caught precision loss. The property editor cleared the value on type changes and retained numeric zero.

| Metadata name at the byte limit | Entity properties after changing type |
| --- | --- |
| ![64 bytes enable confirmation](metadata64.png) | ![Separate names and identifiers with aligned value and note inputs](typed.png) |

## Earlier checks

The rule help, property notes, knowledge base cards and ontology timestamps below come from [6434497c7](https://github.com/ModelEngine-Group/nexent/commit/6434497c7e6a6d0d45da571fc66d537f9730d2fb). We repeated these checks on [d01373d82](https://github.com/ModelEngine-Group/nexent/commit/d01373d82123594deb487efe21684d13f835d947) and captured the property details and duplicate warning there. The catalog comparison, task filter and other regression screenshots document earlier checks on [e4712120c](https://github.com/ModelEngine-Group/nexent/commit/e4712120cabba4bcef0f399de731a37f788abb27) and [d52a3f8ae](https://github.com/ModelEngine-Group/nexent/commit/d52a3f8ae7bd08356cb8cf0a89a807010ebde24e).

The Windows frontend and WSL services ran from the same checkout with isolated PostgreSQL and Redis. A local AIDP simulator supplied test data and controlled export responses.

## Rule help and property notes

The scoring example starts with a result scored 0.5. A rule worth 0.2 increases it to 0.7 with addition or 0.6 with multiplication. The property note explains the unit of a screen measurement. Chromium verified that the note survived saving, viewing and editing in the same `range` field.

| Scoring example | Optional property note |
| --- | --- |
| ![Scoring choices in the create rule drawer](scoring-help.png) | ![The note explains how to read a screen size](property-notes.png) |

## Timestamps in Chromium

With the browser set to UTC+08:00, `1797667423` appeared as `2026-12-19 16:03:43` and `1797675113` as `2026-12-19 18:11:53`. The checks covered seconds, milliseconds and UTC strings. An input containing only `2026-02-10` stayed a calendar date.

| Ontology table | Ontology cards |
| --- | --- |
| ![Creation and update times in the table](ontology-table.png) | ![Creation and update times on cards](ontology-cards.png) |

We also checked the ontology overview, task times, knowledge base table, details and file list. Knowledge base cards displayed the full time at viewport widths of 460, 900, 1310 and 1540 pixels. Reopening a chunk preserved its original numeric timestamp in the JSON editor.

![Knowledge base creation times on cards](kb-1310.png)

## Pagination when the last page still has a link

The simulator returned nine accessible knowledge bases, a total of nine and a nonempty `next_link` on page 1. Every subsequent page was empty and still had a link. Chromium made a single request to Nexent in both runs. The rows below count the calls that Nexent made to AIDP.

| Revision | List requests | Legacy Count calls | Browser result |
| --- | ---: | ---: | --- |
| [Before](https://github.com/ModelEngine-Group/nexent/commit/e4712120cabba4bcef0f399de731a37f788abb27) | 1,000 | 0 | HTTP 502 with application code 130506 |
| [Fixed](https://github.com/ModelEngine-Group/nexent/commit/1cde84be87bff0e9d1ce46ae44cb97347a887bc2) | 1 | 0 | HTTP 200 with nine distinct knowledge bases |
| [Integration](https://github.com/ModelEngine-Group/nexent/commit/c9a61930b8ac0a19affa04127058e95837084b06) | 1 | 0 | HTTP 200 with nine distinct knowledge bases |

Both corrected builds also stopped on the first empty page when the reported total was 301. Each made two list calls and retained all nine rows from page 1. The legacy variant made one additional Count call because page 1 omitted the total.

| Before the fix | After the fix |
| --- | --- |
| ![The list fails after reaching the 1,000-page limit](catalog-before.png) | ![All nine knowledge bases load after one upstream request](catalog-after.png) |

## Knowledge base totals

The browser issued one Nexent list request per scenario. Each query used a separate cache key. The simulator logged the AIDP calls below. The gateway returns the number of knowledge bases visible to the signed-in user after permission checks.

| First AIDP page | List requests | Legacy Count calls | Nexent result |
| --- | ---: | ---: | --- |
| Includes a positive total | 1 | 0 | HTTP 200, one accessible knowledge base |
| Includes zero | 1 | 0 | HTTP 200, empty list |
| Omits the total | 1 | 1 | HTTP 200, one matching knowledge base |
| Omits the total and Count returns 404 | 1 | 1 | HTTP 502, list load failed |

The first page used the normal page size of 100. A separate unit test verified that a reported total of 101 requests pages 1 and 2 exactly once each.

![Knowledge base list loaded with the legacy Count route disabled](catalog-current.png)

## Entity properties

The editor shows separate display names and API identifiers. The selection counters show how many relations and properties the entity already has. After saving, the detail drawer shows both names and reveals truncated text on hover.

| Edit an existing entity | Reopen its details |
| --- | --- |
| ![Property label and API name in separate inputs](edit-panel.png) | ![Saved property and expanded property note](entity-detail.png) |

## Upgrade compatibility

A test entity created on [develop at 3c5ef3a0e](https://github.com/ModelEngine-Group/nexent/commit/3c5ef3a0edc92d88b83f9373bea711bd1a661fe8) used the same Chinese text for the property label and identifier. Editing the description succeeded without rewriting the property array. Typing a different invalid identifier blocked saving.

During creation, the Nexent API rejects duplicate property identifiers. Correcting either row re-enabled submission. Two properties with the same display name and different identifiers saved successfully.

| Existing identifier preserved | Duplicate identifier flagged during creation |
| --- | --- |
| ![Editing an entity with an older property identifier](legacy-edit.png) | ![Duplicate property identifier with inline feedback](duplicate.png) |

## Numeric rule conditions

A rule created on the baseline accepted a description-only edit after the upgrade. The request retained the numeric value `2026`. Replacing `0` with `abc` disabled confirmation. Correcting the value to `0` saved successfully and reopened as zero.

| Reopened rule | Invalid input |
| --- | --- |
| ![Valid numeric rule with confirmation enabled](rule-edit.png) | ![Invalid numeric text blocks submission](rule-invalid.png) |

## Batch metadata

The JSON editor marked `doc_type` for clearing and retained seconds in `effective_date`. The PATCH request for five chunks contained an explicit `null` and the full date and time. A separate run preserved a numeric timestamp in seconds.

![Preview of the clear operation and full timestamp](metadata-panel.png)

## Task type filter

The dropdown contained all 12 AIDP task types with one ontology import entry. Selecting the metadata indexing action requested page one with `task_type=metadata_index_create` and returned the matching task.

![Updated task labels and ontology counters](types.png)

## Task failure messages

Chromium checked the task list on [2faa7a887](https://github.com/ModelEngine-Group/nexent/commit/2faa7a887474e9b0ea54be6e7529e8b6d6163c78) with the Windows frontend, WSL services and the AIDP mock. Both a failed task and a partially successful import returned an error object with a message, code and detail. The popover displayed only `error_message.message`. The code, raw detail and copy control were absent.

The partial import example reported 51 failures out of 300 items. Separate browser checks confirmed that blank messages, objects without a message and string payloads left the details action hidden.

![Partially successful ontology import showing the message from AIDP](task-message.png)

## Export failures

A simulated nested AIDP error in an HTTP 200 response stayed in the dialog. Chromium recorded zero downloads. A normal export and a direct document named `error_message` each downloaded successfully in separate checks.

![Upstream task conflict shown in the export dialog](export-error.png)
