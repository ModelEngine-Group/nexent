# Nexent operations backend

The operations backend runs in its own process and image. It owns historical
trajectory queries, retrieval, administrator
cleanup settings and background summary/statistics maintenance. Runtime retains
Agent execution, capture identity, file writing and conversation-deletion hooks.

Authenticated operations also expose scope and resource inventory metadata using the existing PostgreSQL identity and permission tables.

## Local startup

Use the existing Python 3.11 backend environment. From the repository root,
with both the root and `backend/` on `PYTHONPATH`:

```shell
bash deploy/common/start-ops.sh python -m ops.launcher
```

Compose and Helm use this module command through `start-ops.sh`, which
initializes Ops storage before launching the service.

The listener binds to `0.0.0.0`; `OPS_PORT` defaults to `5016`. Configuration
reads remain centralized in `contracts/constants/environment.py`. Set
`PYTHON_DOTENV_DISABLED=1` to disable nearby dotenv loading.

Ops enables trajectory routes and managed maintenance when local capture is on,
historical reads are on, or the deployment selects the legacy `local_file`
provider. Query reads require `TRAJECTORY_READ_ENABLED=true`. With trajectory
storage features and model monitoring disabled, Ops serves health and
documentation without opening their storage clients. Operations use the existing
PostgreSQL configuration and JWT authentication.

| Endpoint | Contract |
| --- | --- |
| `/health/live` | HTTP 200 with `{"status":"alive"}` |
| `/health/ready` | HTTP 200 after local startup; HTTP 503 before startup and during shutdown |
| `/docs` | OpenAPI UI |
| `/trajectory/records` | PG-only lists, filter candidates and saved statistics |
| `/trajectory/conversations/{id}` | Conversation execution list |
| `/trajectory/conversations/{id}/snapshot` | File-backed nodes and metrics |
| `/trajectory/conversations/{id}/contents/{content_id}` | Bounded body chunks |
| `/trajectory/cleanup` | Administrator cleanup batches |
| `/trajectory/cleanup/schedule` | Read or update tenant cleanup intervals |
| `/conversation/agent_groups` and its conversations subresource | Administrator directory with `view=trajectory` |

Web sends trajectory and system configuration requests through Gateway. Gateway
uses `GATEWAY_OPS_URL` to reach Ops and attaches a request-bound identity signature.
Conversation directory requests go to Ops only with `view=trajectory`; ordinary
history and execution keep their existing routing. Roles, tenant ownership, private-cache headers,
response envelopes and opaque references retain their existing contracts.
References are process-local; multi-replica deployments need affinity or must
restart a query when its reference is unavailable.

When model monitoring is enabled, startup prepares its Elasticsearch mappings
before reporting ready.
`GET /ops/authorization`, `/ops/resources` and `/ops/scope` require a valid session.
OPS is restricted to its tenant; SU can select any tenant or all tenants. The
System configuration endpoints enforce the shared read and update grants in Ops.
Model monitoring is exposed under `/ops/v1/monitoring/models` when enabled.
The Gateway forwards `/api/ops/v1/monitoring/` to Ops with a signed session identity.

## Model monitoring setup

Monitoring is enabled by default. Normal Compose and Helm deployment creates
the independent Ops database and applies its versioned migrations automatically;
no separate database or SQL command is required. Ops uses the existing
`POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER` and `NEXENT_POSTGRES_PASSWORD`
directly. Only the database name differs: the default is `POSTGRES_DB` plus
`_ops` (`nexent_ops` with the standard configuration). `OPS_POSTGRES_DB` can
override the name; no separate Ops server or credentials are configured.

The shared launcher applies business migrations first in `migrate` mode, then
creates and migrates Ops storage. `wait` consumers wait for both schemas; the
Ops process keeps business SQL off and initializes only its own database.
Concurrent initializers serialize database creation and reuse the migration
ledger and lock. Existing data is preserved. Initialization failure prevents
application startup. Names equal to the business database or longer than 63
UTF-8 bytes are rejected before Ops SQL runs.

The deployment role needs database creation permission when the target does not
exist and schema creation permission for migration. Existing databases can be
managed by a role without database creation permission. Set
`OPS_MONITORING_ENABLED=false` to skip Ops initialization and collection;
explicit false remains effective during upgrades. Producers stage sanitized
batches in the Ops database. Ops owns the
Elasticsearch mappings, writer and publisher. Give its Elasticsearch identity
template management and monitoring-index permissions, including document
deletion on `monitoring-daily-*`. The service uses the
configured Elasticsearch endpoint and `OPS_MONITORING_TIMEZONE` for statistic
dates.

Model monitoring shares the existing SDK request and response observations.
Legacy records keep their existing defaults, while Ops preserves missing provider
usage so coverage can be measured. ModelService and the monitored legacy OpenAI
chat client share physical attempt measurements with local Trace. A recorded
attempt span and its ES fact carry the same fact identity. Facts can include the
native `trace_id` and `span_id`, and publish even when local Trace is disabled.

Model trends include every requested day. Dates without a publication return null
metrics. Refresh returns HTTP 409 with `message.code=MONITORING_DATES_UNCOVERED`
and `message.missing_dates` when the requested scope has no confirmed source for
those dates.
Unconfirmed failed Elasticsearch batches mark affected query scopes stale until
they recover and the replacement statistics are published.

Shared collection lives in `contracts.monitoring`; producer services do not
import or package Ops business modules. Register producer schemas in
`contracts.monitoring.facts.FACT_MODELS`. Ops consumes those same schemas.

Define a `MonitoringKind` with the typed fact and Elasticsearch fields. Supply
a reducer when daily publication is available. Add the kind to `MONITORING_KINDS` in
`ops.services.monitoring.lifespan`. Ops installs the compatible mappings on its shared
indices at startup. The two monitoring tables are shared, with date state and
publication tracked per tenant and kind. SDK callers submit sanitized events
through `nexent.monitor.facts.emit_fact`; the backend producer owns transport
and retries. Readers use `Monitoring.publication_snapshot` to pin the published
documents for the duration of a query.

The Ops worker starts an hourly sweep of superseded daily aggregation documents.
It keeps the current PostgreSQL publication for each tenant, kind and date, and
skips dates that have no publication. In-flight queries hold an Elasticsearch
snapshot through the read. Fact documents are outside this cleanup.

The first implementation starts each tenant's coverage at its first observed fact.
It uses a single source generation and page-number queries. Configure fact
retention and coordinate PostgreSQL and Elasticsearch snapshots at deployment.
Snapshot-bound pagination is follow-up work.

## Main Agent fact sample

The main Agent worker collects facts when Ops monitoring is enabled. It emits
the start revision before the core adapter runs and measures that call with a
monotonic clock. The terminal revision uses those timestamps and is offered
after worker cleanup. Trajectory capture can be disabled independently.

With the monitoring producer configured, submit an execution's revisions through
the same SDK entry point. Keep the execution ID, start timestamp, initiating
groups and resource identity stable across revisions. This sample crosses a UTC
month boundary, so both revisions belong in the October facts index.

```python
from uuid import uuid4

from nexent.monitor.facts import emit_fact

run_id = str(uuid4())
started = {
    "tenant_id": "sample-tenant",
    "fact_kind": "agent",
    "fact_id": run_id,
    "call_context_id": run_id,
    "root_run_id": run_id,
    "agent_run_id": run_id,
    "agent_id": 21,
    "agent_version_no": 3,
    "is_root": True,
    "initiator_group_ids": [12, 13],
    "started_at": "2026-10-31T23:59:59.800Z",
    "record_revision": 1,
    "outcome": "started",
}
finished = dict(
    started, record_revision=2, outcome="succeeded",
    ended_at="2026-11-01T00:00:00.150Z", duration_ms=350,
)
emit_fact(started)
emit_fact(finished)
emit_fact(finished)
```

The fixed case `OPS-AGENT-FACTS-D3-001` sends these revisions in separate
batches and reads back the same ES document after each write. The shared
publisher groups Agent executions by start day, tenant, initiating groups
and Agent ID. It writes the execution count, exact duration sum and number of
ended executions with a measured duration. A measured zero is a valid sample.

### Child Agent capture

Internal child executions reuse `SubAgentToolWrapper`'s existing invocation ID
as `fact_id`, `agent_run_id` and `call_context_id`. The wrapper records the
enclosing execution as `monitoring_parent_run_id`, preserves the root execution
and initiating group snapshot, and selects the child's configured resource and
version. Child facts have `is_root=false`, `parent_run_id` and `root_run_id`.
Nested children point to their immediate parent. Two actual calls of the same
child resource have different execution IDs.

`orchestration.children.invoke_child` measures `adapter.run` through the same
observation used by the main Agent. Validation and preparation precede this
measurement, and terminal reporting follows Adapter cleanup. The existing typed
`RunResult` supplies completed, failed or stopped status. Exceptions and
cancellation retain the child's existing propagation behavior. A run stopped
before entering the measured boundary emits no Agent fact.

Child capture uses the public fact sink independently of trajectory recording.
Start, terminal and replay retain the same execution identity. The shared writer,
daily publication and Agent queries count main and child executions separately.
Parent duration includes the time spent waiting for its child calls, while each
child retains its independently measured duration. The D3 case executes a main
Agent calling one child twice and compares all three facts with daily and query
metrics before and after terminal replay.

## Agent summary query

Use `GET /ops/v1/monitoring/agents/summary` directly on Ops or
`/api/ops/v1/monitoring/agents/summary` through the Web proxy. Supply a session
bearer token with `ops.dashboard:read`. Ops operators are scoped to their own
tenant. Super Admin can select a tenant or omit `tenant_id` for all tenants.

The Gateway registry exposes Agent list, summary, trends and rankings as
session-only routes to Ops, using the same signed identity boundary as models.

`start_date` and `end_date` are inclusive dates in the Ops monitoring timezone.
The range can cover up to 366 days. Repeat `group_ids` to match any of those
initiating groups. A record matching multiple groups contributes once.
`agent_id` selects a single Agent.

```http
GET /ops/v1/monitoring/agents/summary?tenant_id=example&start_date=2026-11-18&end_date=2026-11-18&group_ids=12&group_ids=13&agent_id=21
Authorization: Bearer <session-token>
```

```json
{
  "data": {
    "execution_count": 2,
    "avg_duration_ms": 250.0,
    "duration_sample_count": 2,
    "succeeded_count": 1,
    "failed_count": 1,
    "success_rate": 0.5
  },
  "data_as_of": "2026-11-18T08:40:00+00:00",
  "coverage_state": "covered",
  "is_stale": false
}
```

The endpoint reads the latest published version and averages the total duration
over all selected duration samples. A covered selection with zero matches
returns zero executions and samples and a null average. An uncovered
selection returns null metrics. Partial coverage can report the published
subset, and `is_stale` indicates that source changes or failed writes are pending.

Summary, resource metrics and daily trends include `succeeded_count`,
`failed_count` and `success_rate`. An explicit `succeeded` terminal fact counts
as success. Explicit `failed` and `timed_out` terminal facts count as failure,
including results with missing timing fields. Cancelled,
ongoing and unknown outcomes enter neither result counter. The ratio is
`succeeded_count / (succeeded_count + failed_count)` in the range 0 through 1,
with null for a zero denominator. Selected dates and groups merge integer
counts before division. Main and child results belong to their own executions.
An execution's duration alone never establishes a timeout.

Ops adds the new long counters to existing daily index mappings at startup.
Previously published daily rows missing these counters keep their existing
execution and duration metrics, with unknown result counts and a null success
rate. Normal recomputation of a changed day fills the result counters from
source facts. Existing historical publications require recomputation before
their success metrics become available.

## Agent first-answer timing

Agent summary, directory metrics and daily trends include nullable `avg_ttft_ms`
and `ttft_sample_count`. The interval starts at the actual Adapter run and ends
at its first nonblank public answer fragment. Each child uses its own execution.
Tools, thinking, empty-answer placeholders and SSE replay create no sample.
No measured answer returns null, while a measured zero remains zero. Daily
statistics use the execution start date; range queries divide combined timing
sums by combined sample counts. Historical rows without timing remain unmeasured.
Directory sorting accepts `sort_by=avg_ttft_ms`.

## Agent Token usage

Agent summary responses include `tokens` and `token_status` beside `data`.
Each item in the Agent directory and each day in Agent trends has its own
`tokens` and `token_status`. Directory and trend responses also include the
overall `token_status` for the requested scope.

```json
{
  "tokens": {
    "input_tokens": {"value": "130", "known_count": 3, "eligible_count": 4, "coverage_rate": 0.75},
    "output_tokens": {"value": "5", "known_count": 3, "eligible_count": 4, "coverage_rate": 0.75},
    "total_tokens": {"value": "135", "known_count": 3, "eligible_count": 4, "coverage_rate": 0.75}
  },
  "token_status": {
    "data_as_of": "2026-11-19T08:00:00+00:00",
    "coverage_state": "partial",
    "is_stale": false
  }
}
```

Tokens come from published model request statistics, filtered by tenant,
initiating groups, optional Agent ID and model request start dates in the Ops
timezone. A request belongs to the Agent that actually sends it. Child usage
belongs to the child, and the combined total counts each request once. A row
needs both an Agent ID and the model reducer's execution association flag.
Historical attributed usage can appear without a current Agent catalog entry
or Agent fact, with `is_current=false` and unavailable execution metrics.

The three fields reuse the model monitoring structures. `value` is the decimal
string sum of known provider usage. An entirely missing field has null `value`,
zero `known_count`, the actual attributed request count as `eligible_count` and
zero `coverage_rate`. Reported zero increments the known count. Values are
independent per field. A covered zero-use selection returns string zero with
zero known/eligible counts and null reporting coverage. An uncovered selection
with no published usage returns null Token fields.

`token_status` describes the model publication and collection coverage. Reporting
coverage remains in each Token field. Pending model revisions and failed model
batches mark Token data stale independently of Agent publication. Failed batches
in the requested date range conservatively mark that range's day views stale.
All selected tenants' model batch failures are read in one scoped SQL query.
An empty tenant selection skips that query. Legacy batches without affected
dates retain their existing failure indication.
The normal publication tick clears pending revisions once published. Clicking
refresh reads these latest published results. Counts and duration keep their
Agent execution start-day semantics, so their daily window can differ from
the model request window.

## Reading large trajectories

The Web client sends `progressive=true` on snapshot and content requests.
When a read needs more work, HTTP 200 carries a `data` object with
`preparing=true`, `processed_bytes`, `total_bytes` and an opaque `resume_cursor`.
Repeat the original request with this cursor until the normal page or content
chunk arrives. Keep the page cursor, snapshot, node, content range and limit
unchanged. Omitting `progressive` preserves the synchronous response contract.

Ops reauthorizes each request, opens the published execution read-only and
checks the file identity. A cold snapshot parses and hashes the same bytes in
steps of up to 4 MiB, bounded by `TRAJECTORY_QUERY_MAX_BYTES`. The response
contains only progress until the checksum and subtree projection are complete.
Subsequent pages reuse the verified node index and hydrate selected previews
and their ancestors. A cold content reader with a different file identity
verifies the archive in steps before returning the requested UTF-8 range.

The parser closes archive descriptors between requests. After reading the last
byte, Ops can still return progress while it resolves ancestry, computes subtree
metrics and orders the nodes. Keep following the latest cursor until the first
page arrives. Switching replicas can require replaying the verified prefix. A
cold replica reports `catchup_id` and `catchup_bytes` while the displayed
high-water mark remains unchanged. Closing the viewer stops further requests.

Small executions use an in-memory index. After 2,048 spans or 4 MiB of encoded
or estimated stored metadata, Ops uses a private temporary SQLite database.
Provide writable local temporary storage to the Ops process. Each database
has a 256 MiB page limit. At most eight indexes can be open per process,
including at most four completed indexes in the snapshot cache. Allow extra
space for sorting. Consumed native records are released in batches and page
requests fetch just the selected nodes and ancestors. The reader still enforces
the 100,000-span limit, 32 MiB retained metadata budget, 16 MiB parser workspace
and per-request deadline. Paused jobs have a combined estimated budget of
192 MiB and expire after 120 seconds idle. Completed snapshots have a 30-minute
cache lifetime. Ops sweeps expired entries between statistics rounds and
releases temporary files after the last active reader finishes.

For inline bodies, Ops records sparse seek offsets at valid JSON and UTF-8
boundaries. Up to 64 strings per process retain at most 4,096 pairs of offsets
each. A cold process or an evicted index may need to decode the prefix again.
The viewer renders long raw bodies in a moving window of three 64 KiB chunks.
Model previews switch to this window after reading more than 1 MiB. Copying
uses the visible range and search uses the locally cached chunks.

The records client splits an oversized page into smaller aligned pages.
Conversation responses fit execution and message prefixes within 2 MiB and
advance the two cursors independently. Node responses keep the existing limit
of 500 nodes including ancestors and 8 MiB. An indivisible item that exceeds
its page budget returns a specific error.

## Storage and process resources

Both Runtime and ops must see the same `TRAJECTORY_ROOT_DIR`, default
`/mnt/nexent-data/trajectory`. Runtime provisions and writes archives. Ops reads
those files, updates PG projections and performs retention cleanup using the
existing per-tenant intervals and cross-process file locks. Multi-node deployments
require the existing `shared_directory` storage mode and a shared filesystem
supporting the required lock/atomic-replace behavior.

Ops owns its ThreadManager query/cleanup lanes and three managed background
services: maintenance, summary compensation and statistics refresh. Capture
publication occurs in another process, so summary compensation discovers durable
archives through its bounded scan, restarting a completed scan after 60 seconds.
Readiness describes local resource startup; it does not poll PostgreSQL on each
health request. Shutdown stops owned services and releases process-local query
references.

Apply `deploy/sql/migrations/v2.9.2_005_trajectory_ttft_samples.sql` before
starting updated services. The nullable array in each execution summary stores
all verified model TTFT values in milliseconds, including zero and repeated
values. An empty array means no samples. NULL on a readable execution means
pending. Ops automatically backfills pending rows in UUID order, in pages of
`TRAJECTORY_TTFT_BACKFILL_BATCH` (default 1000). Each batch commits separately.
File reads use `TRAJECTORY_SUMMARY_MAX_BYTES` per execution and never hold a
database transaction or a conversation writer lock. Missing, corrupt and
over-budget archives contribute no samples and stay eligible for retry.
Restarting resumes from remaining NULL rows. The first scan may take longer.

The statistics worker polls tenant versions and active memberships after a
60-second pause between rounds. It skips unchanged scopes until a retry is due,
a process restart or a 24-hour recheck. Global statistics use the same stored
samples as tenant statistics. Successful backfill batches update the global
input version in the same round. Concurrent business writes remain visible
to subsequent rounds. PostgreSQL computes continuous percentiles on
individual samples. Expiration removes TTFT from the distribution but preserves
database duration facts. The list counts authorized matching
conversations in PostgreSQL. Cards use the background statistics snapshots.
Only the list transaction turns off PostgreSQL JIT compilation. The statement
timeout remains two seconds.

Check `trajectory.statistics_round` for elapsed time and scope outcomes,
`trajectory.statistics_refresh` for sample and backfill counts, and
`trajectory.statistics_archive_skipped` for up to three problem runs per scope.
A failed database query, lost archive mount during backfill or invalidated
scope preserves the last published snapshot. Check
`trajectory.statistics_refresh_deferred` and `trajectory.statistics_publish_skipped`.

After schema migration, stop old writers and run this in the Ops image with the
trajectory archive mounted. It writes and verifies PostgreSQL summaries.

```shell
python -m deploy.sql.tools.ops.backfill_trajectory_summaries
```

Apply `v2.9.2_003_trajectory_reply_links.sql` before upgrading Ops. The periodic
summary scan then fills verified legacy question and answer references, including
unrated replies. If the original user message ID is absent, the scan can use a
verified root AgentOS run ID and the committed projection receipt for the same
tenant, user and conversation. An ambiguous chat turn stays unlinked. No feedback, message content or AgentOS identity is copied.
The list reads current feedback directly from PostgreSQL.

To inspect one tenant or conversation in the configured Ops environment, run
from the backend directory. Omit `--conversation` for the full tenant.

```shell
python -m ops.scripts.backfill_trajectory_reply_links --tenant TENANT_ID --conversation 19
python -m ops.scripts.backfill_trajectory_reply_links --tenant TENANT_ID --conversation 19 --apply
```

The default previews the eligible count. With `--apply`, `links` counts committed
references. Each conversation commits independently. Reruns skip existing links.
The automatic worker may finish between a preview and an explicit apply.

### Agent directory, trends and rankings

All three routes use the same session authorization, date range, tenant,
initiating `group_ids` and optional `agent_id` as the Agent summary. They read
the latest published snapshot on every request. The Web proxy adds `/api`.

| Route | Response `data` |
| --- | --- |
| `GET /ops/v1/monitoring/agents` | `items`, `total`, `current_agent_count` |
| `GET /ops/v1/monitoring/agents/trends` | Daily metrics in ascending date order, with per-day `coverage_state` |
| `GET /ops/v1/monitoring/agents/rankings` | Up to five Agents by `metric`: `execution_count` (default), `total_tokens` or `success_rate`, descending |

Directory parameters are `search`, `sort_by` (`execution_count`,
`avg_duration_ms`, `avg_ttft_ms`, `total_tokens` or `success_rate`),
`descending` (default true), `page` (default 1) and
`page_size` (default 20, maximum 100). Search matches either current name or
display name, case-insensitively. Sort precedes pagination, ties use tenant
and Agent ID, and unknown metrics sort last in both directions. Ordering uses
authorized, filtered per-resource aggregates before pagination. Total Tokens
are compared as exact integers; success rates use merged result counts across
the selected dates. Missing values remain null and are distinct from zero.

The [Agent frontend handoff](agent-monitoring-api.md) lists the four current
page integration routes, field mappings and request/response examples.
Rankings reuse the list's filtered resource aggregates and stable ordering,
exclude null values and preserve valid zero. Success-rate ranking items add
`metrics.success_sample_count`, the merged succeeded plus failed count.
Only Token ranking reads and returns Token data and publication status;
default count and success-rate ranking remain independent of that dependency.
Count, total-Token and success-rate Top 5 are implemented. Northbound
interfaces are live: the same monitoring router is mounted a second time under
`/nb/v1/monitoring` (API-key identity, tenant locked to the key's owner,
responses wrapped in the partner envelope by
`ops/api/northbound/envelope.py`, refresh actions audited and rate limited);
the gateway exposure snapshot registers the 24 mirror rows with
`credential_kinds=["api_key"]` and `monitoring.*` capability ids. See
the monitoring design in the shared document workspace (`nexent/management-platform-monitoring/northbound-monitoring-api.md`).

Each resource includes `tenant_id`, `agent_id`, `is_current` and `metrics`.
Current metadata includes `name`, `display_name`, `model_ids`,
`configured_group_ids` and `current_version_no`. Configured groups describe
the current resource. The historical group filter uses the initiating group
snapshot of the execution. Active draft rows count once per current Agent,
independently of date, initiating group and name search. An optional Agent
selection also scopes this count. Historical usage for an absent catalog
entry remains in the list with `is_current=false` and without current names.

`metrics` contains `execution_count`, `avg_duration_ms`, `duration_sample_count`,
`succeeded_count`, `failed_count` and `success_rate`. Resource metrics are null when the selected tenant
and dates lack complete coverage and no matching observations are available.
Complete zero-use resources report zero executions and a null average.
Trends include every requested date. Unknown dates have null metrics, and
partially covered days retain their observed values and a `partial` label.
All responses include `data_as_of`, `coverage_state` and `is_stale`.

```http
GET /ops/v1/monitoring/agents?start_date=2026-11-19&end_date=2026-11-19&group_ids=12&group_ids=13&page=1&page_size=20&sort_by=execution_count&descending=true
Authorization: Bearer <session-token>
```

## Deployment

Normal Docker and Kubernetes application selection includes ops. Docker ops
loads both `deploy/env/.env` and `deploy/env/monitoring.env`, mounts the shared
logs and trajectory directories, and publishes `${OPS_PORT:-5016}`. Gateway
uses the corresponding `GATEWAY_OPS_URL`.

Build the local Ops image with `bash deploy/images/build.sh --ops --version latest --load`.
The Ops Dockerfile installs the `ops` dependency group from `backend/pyproject.toml` and declares its copied source paths.
The deployment uses `NEXENT_OPS_IMAGE` for Ops and `NEXENT_MANAGEMENT_IMAGE`
for both the Management and MCP backend containers. `NEXENT_MCP_DOCKER_IMAGE`
selects the image for separately provisioned MCP proxy containers.

To recreate just Ops after deployment, use the same Compose file as the
installation. For production, substitute `docker-compose.prod.yml` below.

```shell
docker compose --env-file deploy/env/.env --env-file deploy/docker/.env.generated \
  -p nexent -f deploy/docker/compose/docker-compose.yml up -d --no-deps nexent-ops
```

Ops joins the application's `nexent_network`. Kubernetes mounts the logs
PVC and, when trajectories are enabled, the trajectory PVC plus existing shared
configuration/secrets. Ops reads its database and signature settings from the
shared ConfigMap and Secret in both modes. The normal deployment generator
sets Gateway `opsUrl` from `OPS_PORT`; direct Helm overrides must set that
address consistently with the Ops Service port. SQL startup stays disabled in ops.

Application, Uvicorn and access logs use `infrastructure.logging`, console and
rotating persistent files. The file path is `LOG_DIR/ops/nexent_ops.log`; Kubernetes
uses a per-pod log directory to avoid concurrent rotation.

## Code boundaries

- `backend/ops/launcher.py`: launcher.
- `ops/api/`: HTTP routes and application composition.
- `ops/services/trajectory/`: query parsing, file retrieval and maintenance orchestration.
- `ops/db/trajectory/`: authorized catalogs, list/statistics SQL and cleanup configuration.
- `ops/lifecycle/concurrency.py`, `ops/lifecycle/lifespan.py`: process-owned resources.
- `management/db/trajectory/`: shared ORM and transactional capture/projection writes.
- `sdk/nexent/monitor/trajectory/`: shared trajectory file formats and processing.
- `backend/runtime/execution/trajectory_capture.py`: Runtime capture wiring.

Ops shares authentication and authorization through permission/ and reads data through infrastructure/rdb/. Resource inventory
selects metadata fields explicitly and excludes credentials and content.
