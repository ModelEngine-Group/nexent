---
name: nexent-test-assets
description: Create and maintain Nexent's repository-owned feature catalog, D1-D5 case-local contracts and fixed scripts, change records, generated execution registry and Excel view. Use for requirements, bug regressions, post-development test backfill, test implementation, and formal asset migration. Traditional UT uses nexent-python-tests.
---

# Nexent formal test assets

Maintain one traceable chain:

`Requirement or Bug -> Feature -> D1-D5 Case -> case-local execution.yaml -> Fixed Script -> Result`.

Paths are relative to the repository root. Authoritative assets live under `test-e2e/features/<Feature-ID>/feature.yaml`, `test-e2e/cases/<Case-ID>/case.yaml`, and `test-e2e/changes/<type>/`. Each implemented Case owns `execution.yaml` and its primary test script in the same Case directory. `features/<Feature-ID>/cases.md`, `test-e2e/infra/generated/registry.json`, and the Excel workbook there are generated read-only views; no hand-maintained central manifest or cross-platform symlink is needed.

## Boundaries

- Do not reuse or register tests from `test/backend`, `test/sdk`, or `test/ext_components` as formal D1 cases. Those are Legacy UT.
- Traditional UT is permanently maintained alongside this suite, not a transition baseline to replace. Assess both suites for every product change; use `nexent-python-tests` for Python UT. UT-only proof can satisfy a unit acceptance requirement in the change record, but cannot count as execution of a formal Case.
- Preserve all existing D1 definitions/scripts, including unit-oriented and overlapping Cases. Do not bulk delete, retire, migrate or relabel them. New D1 should add component-contract evidence beyond unit assertions; read [case-design.md](references/case-design.md) for the UT/D1/D3 boundary. A feature need not add a D1 if UT and higher-layer tests already supply the necessary proof.
- A Case's primary script lives beside its `case.yaml`; shared framework helpers live under `test-e2e/infra/automation/`. Do not make a shared helper the primary Case binding.
- Design Cases before product implementation. Implement fixed scripts and case-local `execution.yaml` as each affected interface stabilizes. A focused bug reproduction may be written earlier.
- If product code is already complete and the request is to add missing tests, use `test-backfill` rather than restarting product implementation. Inspect actual UT assertions before creating formal Cases; sufficient unit proof needs no duplicate D1 or formal Case ID.
- Update only affected Case directories, then validate the complete derived registry.
- Name new Cases `<MODULE>-<SCENARIO>-D1..D5-<001..999>` and make the embedded stage match `stage`; follow [case-design.md](references/case-design.md). Preserve existing IDs, including frozen historical exceptions; never append new exemptions to bypass naming validation.
- In bugfix mode, first classify nexent-spec-coding's [Simple fix](../nexent-spec-coding/references/spec-maintenance-guide.md#simple-fix); this category needs no bug Change record solely for process compliance. Maintain any actually affected formal assets under their own validation/traceability rules. Otherwise reuse existing coverage before adding Cases; zero additions is valid. A missing SPEC or unavailable test baseline does not trigger whole-feature test generation. Follow [bugfix.md](references/bugfix.md) for impact selection.
- Do not edit the generated Excel workbook directly.
- Do not encode secrets, personal absolute paths, or environment-specific runtime IDs in formal cases or scripts.
- Ordinary Cases need no deployment grouping fields. Only Cases requiring a different product deployment belong in the small repository `test-e2e/infra/config/deployment-exceptions.yaml` catalog; read [deployment-exceptions.md](references/deployment-exceptions.md) for mode-sensitive design or execution. Requiring a Mock alone does not imply a deployment switch.
- Business tests must not depend on a specific SQL file path. Test migration behavior only at the D5 deployment boundary.
- E2E database preparation and migration proofs use the production migration entrypoint with `init.sql` and the complete versioned migration directory. Never extract a merged source section, execute one migration file independently, or replace the migration ledger with a hand-built substitute. Historical upgrades use complete historical-release SQL trees followed by the complete target tree. Keep data seeding and fault injection separate from migration execution, preserve business/data-protection assertions, and use only owned isolated test databases with verified cleanup.
- Store change records by type under `test-e2e/changes/{requirements,bugs,refactors,test-fixes}/`. Changes record affected IDs; the lasting Feature and Case definitions remain in their respective directories.
- Route Agent creation, configuration and Agent chat UI to `agent_config` or `agent_chat_ui`. Route Workbench journeys to `workbench`. For shared Features, use the primary acceptance surface and preserve separate service/API owners with Case overrides.
- Register live cluster and isolated lab requirements in `test-e2e/infra/config/docker-daily-exclusions.yaml`. Keep offline Helm rendering and Docker acceptance in Docker Daily. Split mixed acceptance by environment and validate both contracts.
- During Feature/Case design, confirm one primary responsibility domain in `test-e2e/infra/config/report-ownership.yaml`; Cases inherit their Feature mapping, with Case overrides only for different proving boundaries. Keep people in the central domain map, not Case IDs or contracts. See [case-design.md](references/case-design.md#responsibility-routing). Unified design and implementation validation enforce routing coverage; do not use an author or failure keyword to guess it.

## Select a mode

| Mode | Use | Required reference |
| --- | --- | --- |
| `requirement-design` | Add or change product behavior and design D1-D5 cases | [lifecycle.md](references/lifecycle.md), [case-design.md](references/case-design.md) |
| `bugfix` | Record a defect, explain the escaped gap, and add/reuse/strengthen regression coverage | [lifecycle.md](references/lifecycle.md), [bugfix.md](references/bugfix.md) |
| `test-backfill` | Add missing proof for already-developed behavior without duplicating UT or changing the product by default | [test-backfill.md](references/test-backfill.md), [case-design.md](references/case-design.md) |
| `test-implementation` | Implement fixed scripts and case-local bindings | [test-implementation.md](references/test-implementation.md), [manifest.md](references/manifest.md) |
| `migration` | Convert V5, fixed scripts, execution bindings, and referenced assets without changing behavior | [migration.md](references/migration.md) |
| `runtime-migration` | Prepare and verify repository-owned local/Daily execution without switching the operational suite | [runtime-migration.md](references/runtime-migration.md) |
| `mock-migration` | Add Mock/Real profiles after migration equivalence passes | [mock-profiles.md](references/mock-profiles.md) |

Read only the references needed for the selected mode.

## Required workflow

1. Inspect the owning Feature, existing formal Cases, relevant traditional UT inputs/assertions, change record, execution bindings, scripts, and repository status. For each affected behavior, check the actual inputs, actions, final observable result and forbidden side effects. For a user journey, follow the action through its outcome (for example, select a resource, save, reopen and verify the selection).
   - Reuse a test unchanged when its assertions would detect the regression. Strengthen an existing Case for a missing assertion or variant. Add a Case only when no existing Case covers the required boundary.
   - Before choosing a new stage, record what existing tests prove and which gaps remain. Explain any inapplicable checks in the existing verification evidence.
2. Modify the authoritative YAML/JSON before regenerating derived views.
3. Preserve stable Feature and Case IDs. Retire instead of deleting historical contracts.
4. During requirement design, run `python test-e2e/infra/tools/validate_test_assets.py --phase design --generate`.
5. After fixed scripts and case-local bindings exist, run `python test-e2e/infra/tools/validate_test_assets.py --phase implementation --generate`; omit `--generate` for a read-only drift check.
   Every active automated D2-D5 binding needs explicit `preparation`, including self-contained Cases. Assess resources, cleanup and recovery with the script; `families: []` means no shared factories, not an exemption from that assessment. Follow [test-implementation.md](references/test-implementation.md#preparation-and-delivery-gate).
6. Run affected selectors through `python test-e2e/infra/tools/run_cases.py <Case-ID> --test-home <machine-local-directory>` and report exact results. Follow [Verify before reporting PASS](../nexent-spec-coding/references/verification-guide.md#verify-before-reporting-pass) for script repairs and other formal Case verification. Static validation is not execution evidence.
   - For confirmed defects and high-risk behavior, demonstrate that the regression test detects the failure. Prefer a failing run before the fix and a passing run after it. Otherwise use a targeted negative test or an isolated mutation. Verify the intended assertion caught the regression and record the result. Setup failures and unrelated timeouts do not count.
7. Before delivery/merge, reconcile the current target branch and repeat strict validation on the combined tree, checking responsibility routing and preparation together. Record the validated revision and preparation-test-cleanup evidence; a prior branch-only or traditional UT pass does not establish Daily readiness.

For new or acceptance-modified Cases, read [acceptance-integrity.md](references/acceptance-integrity.md). Give each acceptance obligation a stable ID, map every obligation to actual collected tests, and check the assertions against the requirement. Mapping or hashes alone do not certify completeness. Existing unmapped Cases remain executable but acceptance completeness is unreviewed; confirmed gaps must not be described as full acceptance passes.

## Status rules

- `active`: required and executable according to its automation field.
- `blocked`: required but missing a declared prerequisite; never count as pass.
- `manual`: intentionally manual and not represented as automated.
- `skipped_by_policy`: excluded by an explicit current product-test policy.
- `retired`: historical behavior no longer executed.

A2A is in scope across D1-D5, including fixed D4 journeys. OAuth and CAS journeys remain `skipped_by_policy` until their policy changes.

## Generated Excel layout

Generate exactly seven sheets: `00_说明`, `01_功能清单`, and `02_D1` through `06_D5`. Each D1-D5 row includes requirement and business-rule traceability, automation status, framework, script, selector, execution profile, Mock services, logical assets, and binding validation status. Keep contract and implementation hashes in hidden trailing columns. Do not create separate automation or coverage sheets.
