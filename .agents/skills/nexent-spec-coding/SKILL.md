---
name: nexent-spec-coding
description: Run Nexent requirements and bugfixes through SPEC acceptance, traditional UT and applicable D1-D5 test design, product/test implementation, local verification, and delivery evidence. Use for features, fixes, refactors and post-development test backfill across APIs, UI, model and Agent behavior.
---

# Nexent SPEC Coding

Develop Nexent from an evidence-backed SPEC while keeping product behavior, formal D1-D5 test assets, implementation, and verification synchronized.

## Repository boundaries

- Treat `nexent/` as the Git-managed product repository and its sibling `nexent-doc/` as the document repository.
- Never run Git commands in the document repository or move SPEC documents into the product repository.
- Preserve unrelated changes. Record the initial branch/status, applicable repository instructions, build configuration, and test layout.
- Keep the existing tests under `test/backend`, `test/sdk`, and `test/ext_components` as Legacy UT. Do not map them into the formal D1-D5 registry.
- Traditional UT is a permanently maintained PR obligation, not a temporary baseline. Assess it for every product-code change, using nexent-python-tests. Preserve all existing D1 Cases/scripts; new D1 focuses on component evidence beyond UT, while D3 proves actual runtime integration. Do not force new Cases at all five stages.

## Read the right references

| Work | Required reference |
| --- | --- |
| Choose the SPEC maintenance mode | [spec-maintenance-guide.md](references/spec-maintenance-guide.md) |
| Simple fix | [spec-maintenance-guide.md](references/spec-maintenance-guide.md#simple-fix) |
| Fix a bug outside Simple fix, with or without an existing SPEC | [spec-maintenance-guide.md](references/spec-maintenance-guide.md), [bugfix-design-template.md](references/bugfix-design-template.md), and `nexent-test-assets`'s bugfix reference |
| Create or revise `proposal.md` | [proposal-template.md](references/proposal-template.md) |
| Create or revise `design.md`; design formal D1-D5 cases | [design-template.md](references/design-template.md) and [test-design-guide.md](references/test-design-guide.md) |
| Create or revise `task.md` | [task-template.md](references/task-template.md) |
| Plan, execute, or close verification | [verification-guide.md](references/verification-guide.md) |
| Add missing tests after product code is already complete | `nexent-test-assets`'s [test-backfill.md](../nexent-test-assets/references/test-backfill.md) and [test-design-guide.md](references/test-design-guide.md) |

Use `nexent-test-assets` for the concrete Feature, Case, execution binding, schema, and Excel formats. `proposal.md` owns the current-change acceptance criteria, `design.md` owns design rationale and test strategy, and `task.md` owns the change-level traceability and evidence record.

## Writing the documents

Write for the people deciding the change and implementing it. Use familiar terms, concrete subjects and verbs, and focused sentences and paragraphs. Explain necessary domain terms when first used; preserve precision without inventing abstract labels. Scale detail to the change rather than filling every available section.

Keep each document's purpose clear: `proposal.md` explains the problem, intended behavior, scope and acceptance; `design.md` explains implementation choices and trade-offs; `task.md` records implementation work and execution evidence. State a requirement once and reference it elsewhere. Explicit product or external compatibility constraints still belong with the requirements, even when technical.

Maintain one current explanation. Replace or remove obsolete requirements, designs and task descriptions in place, updating affected references instead of appending corrections or retaining superseded versions. Do not add history sections or archives by default. Keep the actual implementation baseline distinct from planned changes, and preserve valid acceptance obligations and factual execution evidence.

Follow the relevant template for drafting rules: [proposal](references/proposal-template.md) for problems and expected behavior, [design](references/design-template.md) for the overall approach and significant decisions, and [tasks](references/task-template.md) for concrete deliverables, dependencies and completion evidence. Read only the template needed for the current work. These are drafting instructions, not an additional review, approval or validation stage.

For changes involving a multi-step user journey or frontend/backend coordination, show the journey from the user's initial action to the visible outcome before describing individual parts. Keep the user-facing flow in proposal.md; include an overall interaction diagram and cross-layer responsibilities in design.md. Follow the templates for the relevant branches and level of detail; simple changes do not require a diagram.

Explain the overall design before its details, and distinguish existing, reused, changed and new behavior. Keep task documents executable: state implementation constraints, list tasks with dependencies and status, and give each behavior-changing task its test-first work, implementation and test execution, linked to the affected ACs. Group by deliverable or phase without removing these parts; distinguish executable tests from test design and document validation. Keep related tests and documentation with the affected work once its interfaces are stable; reserve final verification for integration and the existing delivery gates. This organization does not remove or defer required UT, formal Case design, scripts/bindings, preparation/cleanup, validation or acceptance evidence. Use the existing test and verification references for those requirements rather than repeating their rules in every task.

## Bugfix route

First classify [Simple fix](references/spec-maintenance-guide.md#simple-fix): a straightforward, bounded modification with clear intent that preserves business rules, interfaces, data handling and functional behavior. Assess the impact on UT and formal Cases even for a Simple fix. Follow its lightweight implementation and verification route without creating SPEC documents or a bug Change record solely for process compliance. Maintain any actually affected formal assets under their own validation/traceability rules. The gated workflow below applies to other bugs.

For a bug, search the existing SPEC and formal assets before selecting the document scope. With a usable SPEC, follow its Feature/business-rule/Case links and check actual callers and scripts to determine affected behavior; update only relevant sections. Without a usable SPEC, create a lightweight `design.md` using the bugfix template. Define the complete coherent capability that owns the bug, its final expected behavior and existing Feature/Case coverage. Keep the current fix and verification scope explicit. A missing SPEC does not require creating `proposal.md` or `task.md`, reconstructing unrelated capabilities, or completing historical test coverage.

Distinguish missing requirement documentation, a test baseline unavailable in this checkout, and a verified coverage gap. Reuse or strengthen existing Cases before adding any. Zero new Cases is valid when existing coverage reproduces the defect. Add stages only for a concrete proof boundary; D1-D5 is a classification, not a per-bug quota. Use the lightweight design's Acceptance Traceability for evidence when there is no `task.md`.

## Gated workflow

For test-only backfill, use nexent-test-assets' test-backfill route: recover the intended behavior, read actual UT/formal assertions, identify gaps, then implement and verify only missing proof. Do not restart product implementation or require a new full SPEC set. Reuse existing Feature ownership and correct contracts; add a missing Feature for a distinct uncataloged capability. A pure backfill uses changes/test-fixes/, while completing an existing requirement/bug stays in that record. Report a newly discovered product defect rather than silently expanding into a fix.

### 1. Analyze

Before each change, identify the behavior being added, changed or preserved. For shared logic, trace all affected entry points and check for differences in inputs, state and expected outcomes. Revisit the affected acceptance criteria and test selection whenever requirements or review feedback change the implementation.

Search existing SPECs and choose the maintenance mode. Inspect the relevant code, callers, interfaces, persistence, services, UI, formal test assets, configuration, and runtime paths. Cite concrete paths, symbols, APIs, schemas, and configuration names. Do not implement production code during analysis.

### 2. Define behavior and test responsibilities

For requirements, create or update `proposal.md`, `design.md`, and `task.md`. For bugs, use the Bugfix route above. Preserve correct existing Feature and Case contracts; update them only for affected behavior or a confirmed gap. Define observable acceptance criteria and select the necessary proving stages before product implementation. Each new or modified case must have a stable Case ID, owning Feature ID, priority, precise preconditions, steps, expected results, forbidden side effects, and the stage-specific fields required by the repository schemas.

Use the Traditional UT + D1-D5 responsibility matrix in test-design-guide.md. Every acceptance requirement needs an appropriate proving surface, not necessarily a formal Case: UT may prove a unit contract but cannot satisfy an independently required API/runtime/journey/risk boundary. Record UT behavior intentions at design time; establish real test selectors after implementation. Distinguish reuse, strengthen, add and documented irrelevance. Do not fabricate file edits, selectors or five-stage coverage.

Before proposing new D1, read existing UT/formal inputs and assertions and record the remaining behavior gap. Apply nexent-test-assets' case-design.md admission: component contract, real internal collaboration, controlled boundaries, additional evidence, and why D2/D3 is not the intended surface. A Feature may have no D1. Already-proved unit behavior stays in UT; do not duplicate it merely to populate the formal matrix. Retain necessary higher-boundary proof and all existing D1.

Create a requirement change record under `test-e2e/changes/requirements/` or a lightweight bug record under `test-e2e/changes/bugs/`. Put lasting Feature and Case contracts in `test-e2e/features/` and `test-e2e/cases/`, not only in the change record. Run the design-phase validator and regenerate the Excel view. Do not invent final script paths, selectors, implementation hashes, or passing results during design.

When acceptance requires a different product startup/deployment mode, follow nexent-test-assets' deployment-exceptions reference and update only the small exceptional Case-ID catalog. Ordinary Cases need no grouping fields or baseline-wide edits. At implementation, validate the catalog/bindings together and verify actual redeployment, affected Cases, restoration and Local recovery; Mock startup alone does not establish product mode.

For each current product Change, include traditional_ut (decision, behavior intentions, rationale) and require it with --require-ut-change <Change-ID> in both validator phases. Confirm its actual UT selectors after implementation. Also pass --require-acceptance-case <Case-ID> for every added/acceptance-modified automated formal Case. Repeat flags as needed; unchanged historical records and regression Cases need no artificial edits. The strict selection must match the current change, not the whole baseline.

The design gate applies to current-change acceptance and justified regression behavior, not every historical path in the functional inventory. It fails when required proof is missing, assertions are not executable, stage boundaries are violated, affected Feature/Case declarations are stale, or schema and traceability validation fail. Resolve material behavior conflicts before implementation. No separate manual test-case approval is required by this workflow.

### 3. Implement the product behavior

Implement the minimum change needed to satisfy the defined behavior, following existing architecture and contracts. Maintain the affected UT and formal Cases in the same increment, including follow-up edits. If implementation reveals that a requirement, product rule, Scenario, or test contract is wrong, update and validate the formal design assets before continuing. Do not silently weaken a case to fit the implementation.

### 4. Implement fixed tests and case-local bindings

Once the affected product interfaces are stable, implement each affected D1-D5 primary script with its corresponding work increment beside `test-e2e/cases/<Case-ID>/case.yaml`; keep reusable helpers under `test-e2e/infra/automation/`. Do not wait for all product work to finish before testing early increments; formal Case/acceptance design still precedes product implementation, except the existing focused-regression route. Add or update that Case's `execution.yaml` with framework, file, selector, and declared profile/asset needs. Then run full binding and traceability validation. Do not hand-edit the derived registry.

For added/changed active automated D2-D5 Cases, make preparation and cleanup explicit even for self-contained proofs. Record resource ownership, logical dependencies, cleanup/recovery and the primary responsibility domain in the design/task traceability; use nexent-test-assets' [preparation and delivery gate](../nexent-test-assets/references/test-implementation.md#preparation-and-delivery-gate). An empty family list requires a self-contained rationale and verified resource release.

For a confirmed bug, a focused failing reproduction may be implemented before the product fix when that is the clearest way to preserve the regression. Existing formal cases should be strengthened instead of duplicated when they already own the behavior.

Implement or demonstrate adequate traditional UT for the changed behavior using nexent-python-tests, even when existing UT was not broken by the change. New behavior needs appropriate success, boundary and error assertions; bugs need regression protection. An existing test may be reused when its assertions genuinely detect the defect. Keep UT outside the formal registry. For new or acceptance-modified formal Cases, apply nexent-test-assets/references/acceptance-integrity.md; test bindings and script hashes alone do not prove complete implementation.

### 5. Verify affected behavior

Before submitting or updating a product-code PR, compare the final diff with the acceptance criteria and actual assertions. Run relevant traditional UT locally and execute the affected formal D1-D5 Cases separately, including unchanged regression Cases selected from the change record. Refresh affected results after changes to product code, tests, bindings or fixtures. Passing UT or a coverage percentage alone cannot establish end-to-end behavior.

Record a justified exemption only for a non-behavior change, not an unavailable environment. CI reruns its configured UT set; GitHub required-check enforcement is external configuration and must not be claimed or changed without authority. Use fixed Playwright scripts for D4. Keep Mock and Real Smoke results distinct. Missing, unimplemented, skipped, or expected-failure required proof does not pass. Keep product, test, environment, and external-provider failures distinguishable.

Record sanitized commands, results, evidence paths, and unresolved blockers in `task.md`, or the lightweight bugfix `design.md` when that is the selected document mode. Run only the affected selection, broadening when caller/risk evidence warrants it. Do not claim API, browser, model, Agent, security, reliability, performance, or deployment acceptance from a lower layer.

### 6. Close out

Apply [Verify before reporting PASS](references/verification-guide.md#verify-before-reporting-pass) to the delivery summary and PR verification, including simple fixes.

Run the unified formal-asset validator, deterministic Excel check, affected tests, and relevant product checks. Confirm SPEC, Feature, Case, change record, scripts, case-local bindings, implementation, and evidence agree. Report changed files, Case results, remaining risks, and unverified items. Formal completion requires every current required acceptance criterion to pass.

Reconcile the current target branch before delivery/merge and repeat strict asset checks on that combined tree, including responsibility routing and preparation. Record the tested revision and preparation-test-cleanup evidence. A pass on an earlier branch revision or traditional UT alone is not a Daily startup preflight.

Report UT results/coverage independently of formal Case outcomes. Do not combine frontend and Python percentages. Preserve legacy D1 execution results while explicitly distinguishing unreviewed acceptance completeness; a PASS script does not certify missing obligations. Daily consumes locked repository assets and does not generate/promote formal tests. No workflow or remote changes are implied by this lifecycle.

## Stop conditions

Pause the affected work when a material behavior conflict remains unresolved, required access or evidence is unavailable, verification would mutate a system outside the authorized scope, or an acceptance criterion cannot be proved with the available surface. Continue safe independent work when the blocker is local.
