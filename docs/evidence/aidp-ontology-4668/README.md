# AIDP ontology and knowledge management · PR [#4668](https://github.com/ModelEngine-Group/nexent/pull/4668)

The catalog and task screenshots come from [e4712120c](https://github.com/ModelEngine-Group/nexent/commit/e4712120cabba4bcef0f399de731a37f788abb27). Other Chromium screenshots come from [d52a3f8ae](https://github.com/ModelEngine-Group/nexent/commit/d52a3f8ae7bd08356cb8cf0a89a807010ebde24e). The Windows frontend and WSL services ran from the same checkout with isolated PostgreSQL and Redis. A local AIDP simulator supplied test data and controlled export responses.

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
| ![Property label and API name in separate inputs](edit-panel.png) | ![Saved property and expanded range description](entity-detail.png) |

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

The list and filter use the same action labels. Selecting a type requested page 1 with the corresponding `task_type`. Both All and Reset removed the parameter.

![Task type selection in the column header](task-filter.png)

## Export failures

A simulated nested AIDP error in an HTTP 200 response stayed in the dialog. Chromium recorded zero downloads. A normal export and a direct document named `error_message` each downloaded successfully in separate checks.

![Upstream task conflict shown in the export dialog](export-error.png)
