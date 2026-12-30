# Daily validation scope

Strict `validate_test_assets.py --phase implementation` remains the developer gate.
It fails on every finding. Daily uses `--daily-report <outside-checkout>/asset-validation.json`
instead of `--generate`; it never rewrites repository assets or silently shrinks the plan.

## Docker Daily scope

Validate every registered Case before selecting the Docker plan. List Cases requiring a live cluster
or an isolated release lab in `test-e2e/infra/config/docker-daily-exclusions.yaml`. Keep
offline Helm rendering, Docker checks and mixed Features under test. Split live
cluster acceptance into a separate Case when a contract spans both environments.
Unfiltered plan and Daily use the same exclusions. Explicit selections remain
available. The parent records the registered count and excluded IDs in
`execution_scope`. Excluded Cases never count as passes or missed runs.

After Docker preflight, validate and reload the Web Nginx configuration to resolve
the current Gateway. Verify the deployment version through the Web origin.
Inspect `d0/web-gateway.json` on failure. Other stages may proceed.
Keep generated registry and Excel views outside the operational checkout.
Use `--generate` in a development checkout when the reading views are needed.

The shared Docker deployment runs `WEB-STATIC-SMOKE-D3-001` (read-only Web
and Gateway) and `DEPLOY-WEB-IMAGE-D5-001` (temporary image containers).
Run `WEB-STATIC-ENTRY-D3-001` with the four private releases described in
its profile and `DEPLOY-WEB-STATIC-D5-001` with the offline Compose VM lab.
Keep both available through explicit Case selection. Their acceptance requires
separate results. Never substitute shared services for either lab.

## D1 case-level parallelism

The optional `d1_case_workers` setting in the test home's `config/pipeline.yaml`
defaults to `1` when omitted and accepts at most `4`. The example uses
`4`, the recommended D1 setting after host validation.

In the Local deployment, active offline D1 Cases using pytest, Vitest or a
case-local Node runner can run concurrently. Cases requiring declared shared
assets, a controlled Mock service, preparation actions or a live profile stay
serial. Set `run_serial: true` in a D1 Case's `execution.yaml` to give that Case
exclusive execution and record the reason beside the setting. Keep fixed ports,
scratch files and mutable fixtures Case-local in all
offline D1 tests. Each parallel worker owns its temporary files and cache, and
parallel Vitest invocations use one internal worker.
The runner executes adjacent eligible Cases in waves and joins all workers
before an exclusive Case, stage boundary, or deployment change. Per-Case
timeouts include preparation, execution, and cleanup, but exclude time waiting
for a preceding wave. The controller journals finished results in plan order.

For a rollout, compare the same selected Cases with two and four workers using
separate test homes and the same source. Compare Case verdicts, cleanup receipts,
elapsed time and minimum available host memory. Run targeted comparisons with
notifications disabled and without publishing Daily latest. Idle the target
before editing the live setting. Revert to `1` for the next batch if the
comparison or normal runner behavior regresses. Existing automatic resume still
requires a contiguous clean journal prefix; if a parallel wave was interrupted
and left receipts outside that prefix, inspect the retained evidence before
retrying.

## Decisions

- Unknown findings, malformed shared contracts/configuration, duplicate IDs and unsafe
  script paths stop the batch. Active locks, dirty source or a non-fast-forward update
  stop synchronization. Deployment-mode recovery journal and owner checks run in
  the synchronized worker before recovery or execution, as described below.
- Explicit `CASE_EXECUTION_MISSING`, `CASE_SCRIPT_MISSING`,
  `CASE_SELECTOR_MISSING`, `CASE_PREPARATION_MISSING` and `CASE_EXECUTION_INVALID` findings with a known owner retain that Case in the plan
  and produce a BLOCKED receipt without starting its worker.
  Invalid execution YAML, timeout, preparation or Mock declarations are scoped to
  that Case. Unsafe script paths and ambiguous script ownership remain fatal.
- Missing traditional UT references and stale derived reading views are metadata
  warnings, not proof that formal Cases cannot run. Authoritative assets still pass
  all other validation. Daily never claims UT execution from reference validation.
- `UT_SELECTORS_MISSING` on a Change with absent or empty `test_selectors` is an
  advisory Daily warning. The Change ID stays in the validation receipt, and
  coverage integrity remains incomplete while eligible Cases execute. This
  finding alone does not fail the batch. Strict implementation validation still
  rejects the missing selectors, including for a Change selected with
  `--require-ut-change`.
- `FEATURE_RESPONSIBILITY_UNRESOLVED` and known-Case
  `CASE_RESPONSIBILITY_UNRESOLVED` are metadata warnings for missing or ambiguous
  routing. Workers still execute, including the unassigned Cases; preserve their
  UNASSIGNED/AMBIGUOUS attribution and never guess a person. A planned Feature with
  no Cases is also a warning. Strict developer design/implementation validation
  still rejects every unresolved route. Missing or malformed shared routing
  configuration, invalid domain references, placeholder contacts and invalid
  patterns remain fatal; unknown Case scopes are never downgraded.
- `CASE_ID_FORMAT_INVALID` on a known Case is a metadata warning. The existing
  ID, stage, binding and declared status remain unchanged, including Cases already
  blocked for another reason. Strict design/implementation validation still rejects
  nonstandard new IDs. Daily never renames Cases or extends the frozen legacy list.
  Duplicate IDs, directory/ID mismatch, schema-invalid IDs or stages, script path
  escape and unreadable/modified naming catalogs remain fatal. An embedded ID stage
  contradicting the declared stage is a separate contract conflict, not this format
  warning.
- Shared missing helpers are inspected for every referring Case. Runtime preparation
  dependency failures retain the existing BLOCKED_BY_DEPENDENCY behavior; no
  dependency edges are inferred from titles, Change membership or failure keywords.

The launcher, selector, worker and deployment campaign use the same typed policy.
Execution checks only common configuration and its dedicated Python interpreter
before starting the batch. `doctor` (including existing `doctor --live` deployment
hooks) checks common environment readiness. Explicit `doctor --full` includes
complete dependency diagnostics;
an unavailable browser, jsdom dependency or unused business profile does not stop
independent Cases. Each known Node framework is checked once per execution group,
and affected Cases receive BLOCKED receipts with the actual prerequisite reason.
Opaque custom scripts and Python imports report dependency errors in their own
workers. No dependency failure is counted as PASS.

Daily provisions every usable catalog fixture and records unavailable inputs without
overwriting user-owned files. Missing, conflicting or unreadable ordinary fixtures
block only Cases that declare or directly reference them, using the same selection
rules as targeted runs. D0 still saves the full inventory; blocked Case receipts
name the unavailable fixture. Strict operator `static_assets.py apply` still rejects
unready inputs. Malformed catalogs, unsafe paths/symlinks, damaged shared provision
state and failed integrity checks remain batch errors, not Case skips.

For newly recorded `BLOCKED` and `BLOCKED_BY_DEPENDENCY` results, the suite saves
`cases/<Case-ID>/block-diagnostic.json` before publishing the result. It records
the decision phase, worker start state, plan eligibility, reason and related
batch-relative artifacts. A planning decision may be the only evidence for a
Case that never started. Dashboard summaries reconstructed for older batches
are derived from existing records and are not runner receipts.

The parent validates the full registry; each worker inspects only its requested Case.
Source/configuration fingerprints remain checked before every Case and finalization.
Dependency/cache directories are pruned before walking the tree, not filtered after
traversing their contents. This reduces repeated scanning without weakening byte
change detection. Clean-source and environment-recovery checks remain required.

## Shared Docker and Core deployment groups

Use the test machine's existing Docker service for Daily and targeted Core
validation. Starting another `dockerd` in the host network namespace can remove
the main daemon's default bridge even when the two daemon sockets and data
directories differ. D0 checks that the local default bridge exists before the
build. A running application container is insufficient evidence that Docker can
attach a new build container to that bridge.

Run Local and Jiuwen in separate, consecutive deployment groups against the same
Compose deployment. The campaign verifies the active Core after each switch and
restores Local before releasing the deployment lock. Cases marked `both` require
both Core executions. Cases marked `roundtrip` also verify behavior after the
return to Local. Count one result per Case and retain each group's receipt.

### Private Jiuwen fixtures

Use a dedicated test actor. Keep fixture JSON outside the checkout, readable
only by the test runner. Set the following keys in the machine's daily.env.
Use the Management container for probes and the Runtime container for sandbox
checks. Disable automatic memory on these test agents before publishing so a
follow-up that must use only saved history cannot invoke search_memory.

- NEXENT_JIUWEN_CONCURRENCY_CONFIG points to a JSON file with container,
  source_agent_id and model_id. Pin three distinct published sandbox children.
  Each returns its own labelled arithmetic result once per new task.
- NEXENT_IMAGE_AGENT_ID selects an agent with analyze_image. Use an owned
  upload and its saved user message for NEXENT_IMAGE_SOURCE_MESSAGE_ID and
  NEXENT_IMAGE_USER_ID. NEXENT_IMAGE_EXPECTED_FACT must describe the image.
  NEXENT_IMAGE_MODEL_ID is a saved vlm record, even if the same provider
  also offers the model as an llm.
- NEXENT_REAL_HITL_CONFIG selects a published clarification source using
  container, source_agent_id and core (jiuwen). NEXENT_SKILL_FILES_CONFIG
  selects a docx source using container, source_agent_id, user_id and two
  distinct saved model_ids.
- NEXENT_RESOURCE_ACCEPTANCE_CONFIG specifies container, user_id, skill_source,
  knowledge_source, child_model and parent_model. Use knowledge_id to scope
  retrieval to a private indexed F1 rules fixture. Set mcp_identity to the
  matching test identity to register the worker's date tool and journal its
  deletion. Existing sites can keep a registered mcp_tool_id instead.
- Set NEXENT_JIUWEN_FULL_SANDBOX_IMAGE to the cached full sandbox image
  containing Node and docx when Local uses a lightweight image. Only the
  Jiuwen group with a document case uses the Runtime override. The deployment
  controller verifies the original sandbox image again on return to Local.

### A2A retries and mode switch failures

The A2A retry group runs only CTR-038 and CTR-043. Under the deployment lock,
the runner reads the Management configuration snapshot after Local preflight.
It uses the test operations account through Gateway to set only
`A2A_AGENT_INVOCATION_TIMEOUT_SECONDS` to 10 seconds, verifies the snapshot,
and restores the recorded timeout before the next group. The original value
may differ from the default. Check `a2a-retry-timeout/timeout-restoration.json`
for the readback. If a private backup still contains `a2a-pending.json`,
reconcile the original and live settings before recovery. A concurrent change
is never overwritten automatically.

After a mode switch failure, inspect the group's `switch-failure.json`.
Execution continues only after verified Local recovery. Affected Cases have
`BLOCKED_BY_DEPENDENCY` receipts and the batch cannot pass. A failed rollback,
source change or interrupted worker still stops the campaign.

## Retrying a failed deployment

The scheduled `daily-launch.py` holds the test-home Daily lock and checkout
deployment lock, then excludes active fault-operation children while synchronizing
develop. It does not restore configuration or validate recovery backups before
fetching a repair. Dirty/divergent source and active locks still prevent updates.

The freshly synchronized worker verifies its inherited locks and revision before
checking owner exit, complete backup index/checksums, exact
owned paths, Local baseline and absence of unrelated configuration edits. A failed
check prevents recovery, deployment and Case execution; it does not undo the code
update or delete any marker. If execution aborts before Local restoration, the
campaign records that abort before starting restoration. When restoration is
interrupted, the next Daily can use that record after verifying the recorded
owner has exited. A stale `RUNNING` status without abort evidence still blocks
automatic recovery. Legacy journals require a terminal prior-batch receipt.
The worker saves the old journal and current configuration privately under
`runtime/daily-recovery/`, then restores only the four owned configuration files.
It can also revalidate a before-image already prepared by an older supervisor
without creating another backup. Prior reports, original backups and
business data/volumes remain intact. Historical business-result files are not
deployment-recovery authority and may be missing or damaged without blocking a
validated redeploy. Their original evidence remains untouched. Active locks,
validated configuration backups and prior-batch terminal or abort evidence
remain mandatory. The legacy `recovery_cases` catalog field is optional and no longer
participates in scheduling or Case-reference validation.

After upgrading from an older launcher, verify the execution checkout was actually
updated. Older versions may reject historical D5 TIMEOUT/CLEANUP_FAILED results
before reaching Git synchronization, so merging a repair into develop alone will
not update that machine. In an idle maintenance window, preserve configuration and
recovery evidence, check the real fault state, and synchronize the clean checkout
before starting a fresh launcher. Do not delete recovery markers to force an upgrade.

The old journal remains pending through synchronization, asset validation and
doctor. A new deployment campaign then adopts responsibility with its own backup
and pending journal. It builds/deploys the latest synchronized revision, requires
preflight and runtime-mode verification before starting ordinary Cases. The Web
readiness probe checks HTTP, while mode verification checks Gateway and the
Management and Runtime containers that consume the mode settings. A build failure
before deployment skips Local recovery when no previous recovery was adopted.
A failed initial deployment without a mode change restores its backed-up config
and retains its journal for the next verified deployment. After a mode switch or
adoption of an earlier recovery, Local restoration, service readiness and
deployment-mode checks must pass before clearing the unchanged journal.
Reports preserve the primary failure and record any separate recovery failure.
Jiuwen and TFP use the same environment recovery checks. Verify the restored
Core and any changed workspace mounts, then finish managed fixture cleanup.
Only planned dual-Core roundtrip Cases run their declared restore-local phase.
Run `PW-KB-LOCAL-01` once in its ordinary D4 group when selected. Its result
and `DERIVED_VIEW_STALE` warnings stay in the campaign report without gating
the deployment switch or Local recovery.
FAIL/TIMEOUT/CLEANUP_FAILED remains a failed result without suppressing independent
Cases. A fault-injection pending journal is retained
as evidence, not used as an admission or continuation gate by the launcher, Case
coordinator or deployment campaign. It does not block build, redeploy, later groups
or completion of Local configuration restoration. Existing service/mode preflight
still checks actual deployment readiness; individual Cases retain their own dependency
and fault-operation checks. The journal is never deleted merely to make a new batch
pass, and original FAIL/TIMEOUT/CLEANUP_FAILED outcomes remain unchanged.

Targeted runs and resume do not gain deployment-mode recovery permission. An active
fault-operation lock, an active deployment owner, damaged/missing backups, path
redirection, changed unrelated configuration, dirty/divergent source or missing
explicit deployment hooks still stop execution. No marker is deleted merely to
let a launch proceed. These offline framework checks do not certify a live redeploy:

```text
python -m pytest -p no:nexent_formal_pytest test-e2e/infra/tools/tests/test_daily_recovery.py
```

Default implementation validation checks explicit preparation on every active
D2-D5 binding; no per-Case opt-in flag is needed. A self-contained proof declares
empty families after dependency/cleanup analysis. Daily suppresses the worker only
for the affected Case when that declaration is missing or invalid. Invalid shared
configuration remains fatal. Developer strict validation rejects both types of
Case finding before delivery.

## Fresh execution after synchronization

The supervisor retains the test-home Daily lock and checkout deployment lock
through synchronization and until a fresh `daily-worker.py` interpreter exits.
An explicitly selected validation branch is allowed through `--branch`; the
scheduled workflow remains pinned to develop. Branch/ref validation, clean
checkout, fast-forward-only fetch and exact remote HEAD checks also apply to
validation branches; selecting one does not disable any execution gate.
Only the supervisor fetches/fast-forwards. The worker checks the expected HEAD,
branch, clean checkout and inherited OS lock handles before any execution. There
is no unlocked handoff and no public skip-lock flag. Nested deployment operations
reuse the worker's verified lease. Linux shares the held flock descriptors;
Windows explicitly inherits only the selected handles while the supervisor
retains its byte locks. The supervisor forwards a catchable interruption and waits
for the coordinator's recovery/finalization before closing its own locks.

Both execution and notification helpers use the fixed virtual-environment Python,
with a launch-specific bytecode-cache prefix and bytecode writes disabled. This
avoids reusing either in-memory modules or timestamp-valid `.pyc` files from the
previous checkout. The worker never fetches again. Recovery's `protected_write`
is in independent `recovery_io.py`, so preparing a repair cannot import a cached
deployment executor before synchronization.

If the supervisor prepared an old Local recovery journal, the worker revalidates
that journal, receipt, private before-image path and exact restored config bytes,
then reconstructs its own recovery context without overwriting the original
backup. Old markers remain until the existing redeploy, service-readiness and
deployment-mode checks succeed. An exit without a matching terminal launch receipt becomes INCOMPLETE,
including a zero exit; it never implies successful test execution. A failed
worker also leaves a redacted traceback in `worker-error.log` when it can save one.
The fresh notification helper and the worker use the same launch/batch receipts,
so a supervisor fallback cannot blindly resend a delivered/uncertain message.

Offline process and recovery regressions live in `tests/test_daily_process.py`.
They include pending recovery with a deliberately cached old executor, real child
process/lock inheritance, same-size/timestamp stale bytecode, invalid leases,
source drift, abnormal exit and interruption. They do not build, deploy, send
messages, clear real markers or execute business Cases. Hard host/process death
still cannot guarantee in-process notification; Windows supervision assumes the
supervisor remains alive until its child has finished.

## Accounting

`asset-validation.json` is saved with the launch and execution batch, including
campaign profiles. Summary exposes `asset_validation` and `coverage_integrity`.
A warning-only run may have every Case PASS and `execution_complete=true`, but its
overall status is FAILED and coverage integrity is INCOMPLETE. BLOCKED Cases stay
in the denominator and have acceptance_status=INCOMPLETE. No historical result is
rewritten. D6 and the sanitized publication bundle retain the validation receipt.

## D4 time limits

D4 uses up to 600 seconds per Case by default. A lower pipeline
`case_timeout_seconds` applies automatically. Use the Case's
`execution.yaml` `timeout_seconds` for an explicit budget for a longer
journey. Preparation counts against this budget. The outer worker allows
60 more seconds for Playwright to save evidence and for owned cleanup.

The shared chat helper allows 300 seconds by default for one SSE response
to close and its UI to settle, using a single deadline for both. A Case can
supply a different per-turn deadline for a documented scenario. Build and
deployment hooks use the independent pipeline `command_timeout_seconds`.

## Terminal reports and notifications

Daily sends a terminal report when a run succeeds, fails or is interrupted. A
failed environment recovery check must not suppress notification. The report states the
execution status, saved reason, result counts and recovery state, distinguishing
restored configuration from passed deployment-mode and service checks. Missing recovery
evidence is reported as unverified, never as a healthy environment. Partial runs
retain `NOT_EXECUTED` and the original nonzero exit status.

The launcher also covers synchronization, asset-validation and doctor failures
before a batch exists, plus catchable interruption/SIGTERM. Once the executor
creates a batch, an explicit callback records its directory in the launch receipt;
the launcher uses that batch's notification receipt rather than an unrelated
`repository-latest.json`. This prevents duplicate launch/batch messages. If the
detailed report could not be rendered, the notification uses saved terminal
metadata and labels the missing details explicitly.

The formal `report.md` includes terminal metadata and known-credential redaction
when generated, and is written atomically. Notifications send that same file;
an already-current sanitized report is not rewritten and no duplicate payload is
created. Older reports may have their terminal section refreshed and credentials
redacted in place before sending. Only a missing, empty or unreadable report, or a
failed preparation of that file, produces `notification-report.md`: a clearly
labelled exception notification built from saved terminal records. Raw result
receipts, logs, screenshots and Trace evidence remain unchanged.
`notification.json` records `SENDING`, `SENT`,
`UNKNOWN` or `NOT_CONFIGURED`. Concurrent sends use a per-record lock; existing
or corrupt receipts are never blindly retried. Transport timeout or uncertainty
does not change the test outcome. Explicit `notify: false` remains respected.
Missing/invalid pipeline configuration does not prevent an alert if an existing
notification destination and CLI can still be loaded from machine-local env.

Only complete, safely restored campaigns may update the formal shared latest
report. Notification of an incomplete run does not replace that report or imply
all tests passed. SIGKILL, host power loss and unavailable credentials/transport
cannot guarantee delivery from the terminated process; no external watchdog or
automatic resend is introduced here.

This framework-only change is covered by offline notification, launcher,
orchestration, recovery and publication UT. It changes no product behavior or
formal D1-D5 acceptance contract, so no product UT or formal Case is added just
for a stage quota. Tests substitute message sending, deployment and remote Git;
local process/Git mechanics use isolated temporary fixtures.

```text
python -m pytest -p no:nexent_formal_pytest test-e2e/infra/tools/tests/test_terminal_notifications.py
```

Offline checks:

```text
python -m pytest -p no:nexent_formal_pytest test-e2e/infra/tools/tests/test_daily_validation.py
```

The formal pytest plugin is disabled only for framework UT so they do not require
machine-local business credentials. It remains enabled for actual formal Cases.

The legacy catalog `recovery_cases` list is retained for format compatibility; it no
longer schedules extra startup/finalization business tests or makes them a gate.

The `tfp` profile switches the Runtime sandbox and monitoring configuration for
`TFP-D3-001` and `TFP-D4-001` only. See the [TFP fixture setup](../../automation/shared/tool_fastpath_fixture.md)
for machine-local inputs. Verify the original workspace mount and monitoring
configuration on return to Local without adding business Cases to the batch.
