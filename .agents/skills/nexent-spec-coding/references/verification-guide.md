# Acceptance Verification Guide

## Required records

Before implementation, record affected feature IDs, business rules and acceptance criteria. Trace changed behavior, interfaces and shared helpers to the affected formal Case IDs and traditional UT files and selectors. For each entry, record whether to add, update, rerun unchanged or retire the test, with a short reason. Include callers of a changed shared test helper when their setup or assertions are affected. Keep the formal Case list consistent with `affected_cases` in the Change record when one exists.

Use the existing traceability section in `task.md` or the lightweight bugfix design for the affected test list and verification results. Keep execution results in that record and the formal run artifacts, outside the case contract.

## Verification rules

- Run schema and traceability validation before product implementation.
- After product implementation, update scripts/bindings only when their contract, assertions or execution setup needs changes; existing regression Cases may run unchanged.
- Before requesting PR review, check test references against the current implementation. Confirm that each affected `execution.yaml` and traditional UT reference resolves to the intended file and that the relevant framework actually collects the listed selectors. Check imports, API calls, fixtures and assertions against the current behavior. When a test is moved, renamed, replaced or retired, update or remove its stale references and execution bindings as applicable.
- A case passes only when all expected results and forbidden-side-effect assertions pass.
- Missing, unimplemented, skipped or expected-failure required cases remain incomplete. Required P0/P1 cases cannot be accepted that way.
- Keep product, environment, provider, asset and test-implementation failures distinguishable.
- If implementation reveals a requirement change, revise the requirement and structured case contract explicitly; never silently weaken assertions.
- Traditional UT is a permanent product-PR obligation: run relevant UT locally and record actual selectors/results; CI reruns its configured UT set. Maintain success/error/boundary and defect-regression assertions for changed unit behavior. Existing adequate tests may be reused; a non-behavior exemption needs a reason. Missing execution is BLOCKED, not an exemption.
- UT can prove a unit acceptance requirement but cannot count as formal Case execution or substitute for necessary higher-boundary proof. Report UT separately from D1-D5 and frontend coverage separately from Python coverage.
- For each newly added D1, verify its real executed collaboration and assertions supply the recorded evidence missing from UT/formal coverage. Compare actual behavior, inputs, assertions and boundary; a valid YAML or green duplicate does not satisfy the admission rationale. Preserve existing D1 and justified cross-layer checks.

## Choose the proof surface

| Stage | Required proof surface |
| --- | --- |
| Traditional UT | Isolated unit/domain-rule behavior, boundary/error/regression assertions |
| D1 (new Cases) | Component contract with real internal collaboration and controlled external boundaries |
| D2 | Running API/protocol boundary and contract assertions |
| D3 | Integrated runtime/provider path with observable state and cleanup |
| D4 | Playwright browser journey and final business outcome |
| D5 | Risk-specific security, reliability, performance or deployment check |

Use all applicable stages for mixed changes. Mocks provide deterministic primary coverage. Optional real-smoke profiles prove selected real-provider integrations and remain separately identified.

Keep all existing D1 Cases/scripts and type labels, including unit-oriented overlap. New D1 must add necessary component evidence beyond UT; D3 proves inter-component/service/protocol runtime flow. Do not infer stages from function calls or mocks. Follow acceptance-integrity.md for affected formal obligations: script execution status, obligation mapping and semantic completeness are separate. An unreviewed legacy script PASS is not certified full acceptance.

For bugs, current-fix ACs and evidence-backed regression impact determine applicability. A full functional coverage matrix does not require all listed Cases or all five stages to execute. Global asset validation checks consistency without authorizing generation of historical coverage. Missing/unavailable baseline coverage is a limitation, not an N/A proof surface or an automatic test-generation task.

## Evidence and status

- Before requesting PR review, execute each new or modified active automated Case, each selected unchanged regression Case and the relevant traditional UT. Record the exact command, Case ID or UT selector, tested commit and any uncommitted changes included in the run, environment profile, observed result and sanitized evidence path or run link. A collection-only check or a selector that collects zero tests does not establish execution.
- After product behavior, test code, bindings or fixtures change, rerun the affected selection and refresh its evidence before requesting review on the updated revision.
- Tie artifacts to acceptance criteria and either actual UT selectors or formal Case IDs, keeping the two result sets separate.
- Redact keys, authorization headers, cookies, tokens, private prompts and sensitive user data.
- Prefer textual results and local artifact paths. D4 retains screenshots/traces only for failures unless a case requires otherwise.
- Use `PENDING`, `PASS`, `FAIL` and `BLOCKED`. A completed implementation task never implies acceptance.
- Record a missing prerequisite as `BLOCKED` with the specific reason and how the affected tests will be rerun. `N/A` requires an irrelevance reason.

## Verify before reporting PASS

1. Reconcile each acceptance criterion and selected regression with the actual run records. For a repair prompted by a failed batch, include each original failed Case in scope and identify its failing step or parameterized scenario. Record the Case ID or selector, tested revision and any local changes, deployment/profile, final result and evidence path.
2. Read the terminal receipt and the relevant JUnit results or browser step assertions. Confirm the original failure point and all required subcases ran, the expected outcomes passed, and any required cleanup succeeded. A command exit code, aggregate count, screenshot or partial manual walkthrough alone cannot establish a fixed-script PASS. Report each narrower check with its own scope.
3. Use the reconciled delivery revision to verify the affected behavior. For a deployed workflow, confirm which build and deployment profile served the test. If the available run used an earlier revision, mocked a dependency that the criterion requires to be real, or used a materially different environment, name the difference and leave the unverified acceptance criterion pending or blocked. Record the specific missing check.
4. In the delivery report and PR verification section, state the final result for each in-scope Case. Include known failures in affected regressions even if they also reproduce on the target branch or are outside the current fix. For a fail-then-pass retry, retain both outcomes and state what changed or that the cause remains unknown. Claim overall acceptance only after every required check has a matching PASS receipt.

## Model, Agent and external-provider checks

Use logical profiles instead of machine-specific values. Verify the actual Nexent runtime path, controlled input, downstream behavior, tool/provider interaction and final observable result. Record sanitized correlation or trace IDs where required. A successful HTTP status alone does not prove Agent behavior.

A2A can be proved at D2 protocol, D3 integration, D4 full journey and D5 fault/security layers as applicable. OAuth/CAS remains skipped by policy until that scope changes.

## Closeout

Run affected tests, the unified asset validator and deterministic Excel regeneration/check. Confirm every automated affected Case has a valid case-local binding. Regenerate derived views from the complete authoritative Case set; modify only affected source Case directories. Preserve historical Cases and evidence unless explicitly retired with rationale.
