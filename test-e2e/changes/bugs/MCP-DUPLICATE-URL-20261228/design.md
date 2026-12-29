# Design — Duplicate-URL MCP registrations

## Context

Bug: `MCP-DUPLICATE-URL-20261228` (ticket `488fccee00491506ea7dfefe4c85600f`). In the reported Tianzhou DFX assistant, two active MCP registrations have different names and the same `mcp_server` URL. The versioned AgentOS binding is keyed by the tool's persisted `usage` name and signs the selected registration's `server_id`; it does not identify a registration by URL.

Baseline: `origin/develop` at `cf114ca37110482243f024825b860b2e2b752f4f`. The relevant code lives in `backend/tools/snapshot/mcp.py::select_mcp_server`, called by snapshot export (`backend/tools/snapshot/compiler.py::_export_mcp_binding`) and Runtime materialization (`backend/runtime/agentos/prepared/mcp.py::PreparedMCP.materialize`). `infrastructure/rdb/mcp_execution_records.py::read_mcp_execution_servers` returns all active connected records for a tenant regardless of URL equality.

Reproduction before the fix used a disposable tenant in the local test PostgreSQL database, inserted two enabled, connected, non-deleted records with different names and the same URL, then read them through `read_mcp_execution_servers` and passed the returned rows to `select_mcp_server`. The reader returned both rows; the selector raised `ValueError: Ambiguous MCP endpoint: record '<other name>' (id <other id>) duplicates the binding for '<bound name>'; remove the duplicate registration`. Both fixture rows were deleted and the cleanup check returned zero. This reproduced the production failure mode without accessing production data. After the fix, the same database scenario selected both bound server ids and again cleaned up to zero rows.

Existing documentation and formal assets were searched for a URL-uniqueness contract. No user-guide text, Feature rule, or formal Case required distinct MCP registrations to have distinct URLs. `AOS-TRANSPORT` is the nearest owning Feature because `AOS-TRANSPORT-D3-001` materializes direct MCP bindings through the signed Management-to-Runtime path; its rules concern signed transport and scoped rebuilding, not endpoint uniqueness. `F-050` and `F-088` cover tool selection/persistence and initialization/pass-through rather than this Runtime selection. The existing unit test `test_runtime_reports_self_describing_mcp_endpoint_ambiguity` asserted the URL-equality rejection itself; no formal Case or other assertion exercises two distinct registrations sharing one URL.

## Functional Scope

An MCP binding identifies one tenant registration by its unique `mcp_name` and the persisted `mcp_id` stored as `server_id`. The endpoint URL is connection data for that registration, not the binding identity. A tenant may have multiple registrations for the same URL, each with its own name, credential headers, and tool catalog. Each bound tool must continue to reach its own registration and use that registration's credentials.

The normal path is unchanged: snapshot export and Runtime materialization resolve the registration by the bound tool's `usage` name; they keep hosts keyed by `server_id`, route SDK tools by the `usage` name, and verify the signed `server_id`/revision. Missing URLs, multiple records with the same binding name, disabled or unavailable bound records, and third-party records pointing at the tenant-local MCP endpoint remain rejection paths. Registration APIs, persisted rows, host payload shape, signed binding fields, and existing error-code mapping are unchanged.

## Proposed Design

Remove the URL-equality loop from `select_mcp_server`. Select the single record whose `mcp_name` equals `usage`, reject when there is not exactly one or when that record is disabled, then keep the existing missing-URL and tenant-local-endpoint checks before returning that record's own `server_id` and host headers. Preserve the rule that failure messages never include server URLs or query parameters.

This is deterministic because the binding lookup is by unique name and all Runtime host state is keyed by `server_id`; `PreparedMCP.hosts` stores both records even when their URLs match, and each host keeps its own `name`, headers, allowed tools and TLS client. The managed SDK already resolves a tool first by its `usage` name through `_server_index[name]`; a small SDK regression now pins that same-URL entries with distinct names retain distinct server configurations. No data migration, registration write change, or new fail-closed URL uniqueness restriction is introduced: adding such a restriction would preserve the production blocker for existing data and is not required to route a binding correctly.

Removing the loop also avoids a full scan of every tenant connection record for each bound MCP tool. The remaining name lookup is unchanged. For operators, the old duplicate-URL guard and its "remove the duplicate registration" error are no longer emitted; diagnostic logs and alerts should not treat duplicate URLs as a run blocker. Endpoint-level monitoring still groups facts by URL, so two registrations sharing a URL continue to share URL-level monitoring identity; changing that catalog is outside this focused fix.

## Current Fix and Acceptance

AC-001 — A tenant with two uniquely named, enabled, connected MCP registrations on the same URL can select and materialize a binding for either registration, with its own server id, headers and allowed tools.

- Verification: focused selection UT (`test/backend/agents/test_create_agent_info.py`), snapshot export and Runtime materialization UT (`test/backend/infrastructure/test_mcp_execution_revision.py`), and managed SDK routing UT (`test/sdk/core/agents/test_managed_mcp.py`).

AC-002 — Availability and safety guards are retained: a disabled same-URL registration is still unavailable, duplicate binding names remain unavailable, and empty URL or local-endpoint misuse still fails without exposing a URL.

- Verification: existing and strengthened selection UT in `test_create_agent_info.py`.

AC-003 — The reproduction against a real local PostgreSQL table returns two same-URL active rows and, after the fix, both bindings select their corresponding ids without deleting either record.

- Verification: ticket-local reproduction probe and before/after logs; rows were cleaned up after both runs. This is local database evidence, not a claim about Tianzhou production data.

## Traditional UT + D1-D5 Test Responsibilities

| Feature / rule / AC | Traditional UT | D1 | D2 | D3 | D4 | D5 | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| AOS-TRANSPORT / AC-001 | Strengthen selected `select_mcp_server`, snapshot export, `PreparedMCP.materialize`, and SDK routing assertions | N/A — isolated unit contract is sufficient | N/A — no HTTP contract changes | `AOS-TRANSPORT-D3-001` is adjacent unchanged coverage; not executed | N/A — no UI change | N/A — no deployment/data migration | Same URL with distinct names is now a supported unit boundary |
| AOS-TRANSPORT / AC-002 | Strengthen disabled and duplicate-name cases; reuse missing-URL/local-endpoint tests | N/A | N/A | Unchanged Runtime guard path | N/A | N/A | No new URL-uniqueness requirement |
| Local production reproduction / AC-003 | N/A — disposable database probe is not a repository test | N/A | N/A | N/A | N/A | N/A | Local PostgreSQL rows prove the actual read-plus-select failure before and success after; no production access |

The existing broad `AOS-TRANSPORT-D3-001` Case was inspected for ownership but not selected: its full signed HTTP runtime fixture is not required to prove this local selection change, and no formal Case was added solely to duplicate UT evidence. The owning Feature rules are unchanged, so no Feature or Case contract files are modified. No new D1 is needed because the defect is fully expressed as a unit/selection contract with a controlled materialization and SDK routing boundary.

## Test Implementation Strategy

- Replace the obsolete duplicate-URL `ValueError` expectation with success, per-record id/header and transport assertions for both registrations. Keep missing-URL privacy and local-endpoint protection.
- Add disabled same-URL and duplicate-name boundary cases so relaxing URL equality does not weaken availability or name identity.
- Add a snapshot export regression with two same-URL server records; assert both bindings select and sign their own `server_id`.
- Add a Runtime materialization regression with two signed bindings, two rows and two same-URL server records; assert two hosts keyed by `server_id`, distinct headers and allowed tools.
- Add an SDK regression that two same-URL named servers resolve by `usage` and keep distinct configured headers.
- Use independent pytest processes for the affected backend files because cross-module test-stub collection can pollute unrelated `nexent` modules when several large legacy files are collected together; targeted and isolated full-file runs are reported separately.

## Acceptance Traceability

| AC | Design | Code areas | Traditional UT | Formal case IDs | Evidence | Result |
| --- | --- | --- | --- | --- | --- | --- |
| AC-001 | Force host selection by unique name and id | `backend/tools/snapshot/mcp.py`; `backend/tools/snapshot/compiler.py`; `backend/runtime/agentos/prepared/mcp.py`; SDK routing | `test_runtime_selects_same_url_registrations_by_binding_record`, `test_export_mcp_binding_keeps_same_url_servers_distinct`, `test_materialize_allows_distinct_servers_with_shared_url`, `test_same_url_servers_route_by_usage_and_keep_their_headers` | None selected | Before fix: new selection/materialize tests fail on `Ambiguous MCP endpoint`; after: full `test_create_agent_info.py` 268 passed, `test_mcp_execution_revision.py` 13 passed, `test_managed_mcp.py` 27 passed | PASS |
| AC-002 | Preserve name/availability/URL safety checks | `backend/tools/snapshot/mcp.py` | `test_runtime_keeps_same_url_registration_disabled_until_enabled`, `test_runtime_still_rejects_duplicate_binding_names`, `test_runtime_reports_missing_mcp_server_url_without_leaking_host`; existing local endpoint and unavailable tests | None | Targeted selection run 14 passed; full `test_create_agent_info.py` 268 passed | PASS |
| AC-003 | No data deletion or migration | `infrastructure/rdb/mcp_execution_records.py` (unchanged) and `backend/tools/snapshot/mcp.py` | N/A — probe is ticket-local | N/A | Before fix log: two DB rows, `ValueError`, cleanup 0; after fix log: selected ids match both inserted ids, cleanup 0 | PASS (local test DB only) |

Additional regression runs: `test_agentos_prepared_evaluation.py` 77 passed; `test_conversation_run_app.py` 13 passed; `test_preflight_mcp_passthrough.py` 12 passed. `git diff --check` and copyright checks are run before delivery. The combined multi-file backend command was not counted because collection failed from cross-module stubs; each file passed in its own process.

## Limitations and Deferred Coverage

- Tianzhou production data, credentials, and deployed services were not accessed. The real-database reproduction uses the local disposable PostgreSQL fixture in the ticket environment.
- No full deployed Management-to-Runtime HTTP run or browser journey was executed; the focused source-level selection, signed materialization and SDK routing regressions passed. `AOS-TRANSPORT-D3-001` remains an unchanged, unexecuted adjacent Case.
- URL-level MCP monitoring fact classification is unchanged; two registrations sharing a URL still share URL-level attribution. Any deduplication/cleanup of production rows remains a separate operator decision and is not required for this fix.
- The sibling `nexent-doc` repository is unavailable; this design record is kept beside the bug Change in the product worktree, consistent with existing local bug records.
