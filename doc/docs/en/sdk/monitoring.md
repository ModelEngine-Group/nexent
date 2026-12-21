# Nexent Agent Observability (OTLP)

Enterprise-grade observability for AI agents using OpenTelemetry OTLP protocol. Ships with integrations for Arize Phoenix, Langfuse, and LangSmith, and can forward to any OTLP-compatible backend.

## Architecture

```
NexentAgent ──► OpenTelemetry SDK ──► OTLP Collector ──► Arize Phoenix / Langfuse / LangSmith / OTLP Backend
     │                                        │
     │   OpenInference Semantics              │
     │   (llm.*, agent.* attributes)          │
     └────────────────────────────────────────┘
```

## Quick Start

```bash
cd deploy
bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider otlp
```

## Local Deployment Forms

The Docker deployment script supports several forms through `--monitoring-provider`, all using the OpenTelemetry Collector as the single entry point. Services only send OTLP to the Collector and never need to know the backend platform differences.

| Form | Command | Included services | Use case |
|------|---------|-------------------|----------|
| `otlp` | `bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider otlp` | OpenTelemetry Collector | Validate instrumentation only, or forward to an external cloud platform |
| `phoenix` | `bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider phoenix` | Collector + Phoenix | Local trace debugging, OpenInference attribute inspection, experiment analysis |
| `langfuse` | `bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider langfuse` | Collector + Langfuse Web/Worker + Postgres + ClickHouse + MinIO + Redis | Full local LLMOps experience: sessions/users/feedback/cost analysis |
| `langsmith` | `bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider langsmith` | OpenTelemetry Collector | Forward traces to the online LangSmith platform |

You can also set the default form in `deploy/env/monitoring.env`:

```bash
MONITORING_PROVIDER=phoenix
```

> A `local_file` form also exists: with `MONITORING_PROVIDER=local_file` the backend injects a local span capture and writes traces to local files, no external OTLP platform needed. OTLP metric export is disabled automatically in this mode, and the switch is `LOCAL_FILE_MONITORING_ENABLED` (default `true`).

### Local Phoenix

Phoenix local deployment uses the `arizephoenix/phoenix` image, with the UI on port `6006`, the gRPC OTLP port mapped to `4319`, and data persisted in the `phoenix-data` Docker volume.

```bash
cd deploy
bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider phoenix
```

Access points:

- Phoenix UI: `http://localhost:6006`
- Collector OTLP HTTP: `http://localhost:4318`
- Collector OTLP gRPC: `localhost:4317`

When the Nexent backend runs inside the Docker network:

```bash
ENABLE_TELEMETRY=true
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http
OTEL_EXPORTER_OTLP_METRICS_ENABLED=false
```

When the backend runs directly on the host, change the endpoint to `http://localhost:4318`.

### Local Langfuse

Langfuse local deployment uses the v3 architecture: Web, Worker, Postgres, ClickHouse, MinIO, Redis. The default UI port is `3001`; the initial project and API keys come from `monitoring.env`.

```bash
cd deploy
bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider langfuse
```

Access points:

- Langfuse UI: `http://localhost:3001`
- Default admin: `admin@nexent.com` / `nexent@4321`
- Default project keys: `pk-lf-nexent-local` / `sk-lf-nexent-local`

The deploy script auto-generates `Basic base64(public_key:secret_key)` when `LANGFUSE_OTLP_AUTH_HEADER` is empty, and points the Collector at `http://langfuse-web:3000/api/public/otel`. The local default keys are for development only; production deployments must replace `LANGFUSE_NEXTAUTH_SECRET`, `LANGFUSE_SALT`, `LANGFUSE_ENCRYPTION_KEY`, database passwords, and object-storage keys.

The frontend top-bar monitoring entry URL is controlled by `MONITORING_DASHBOARD_URL`, and the roles that can see it by `MONITORING_DASHBOARD_ALLOWED_ROLES` (see the environment variable table below).

## AI Observability Platforms

### Arize Phoenix

Arize Phoenix provides AI-specific observability with OpenInference semantic support.

**Configuration:**

```bash
MONITORING_PROVIDER=phoenix
OTEL_EXPORTER_OTLP_ENDPOINT=https://app.phoenix.arize.com/s/YOUR_SPACE
OTEL_EXPORTER_OTLP_AUTHORIZATION="Bearer YOUR_PHOENIX_API_KEY"
OTEL_EXPORTER_OTLP_PROTOCOL=http
OTEL_EXPORTER_OTLP_METRICS_ENABLED=false
```

**Features:**
- LLM trace visualization with prompt/completion
- Token-level performance metrics
- Agent step tracing
- Cost analysis

### Langfuse

Langfuse offers prompt management and LLM observability with OTLP support.

**Configuration:**

```bash
MONITORING_PROVIDER=langfuse
OTEL_EXPORTER_OTLP_ENDPOINT=https://cloud.langfuse.com/api/public/otel

LANGFUSE_PUBLIC_KEY=pk-xxx
LANGFUSE_SECRET_KEY=sk-xxx

OTEL_EXPORTER_OTLP_AUTHORIZATION=Basic BASE64_ENCODED_KEY
OTEL_EXPORTER_OTLP_LANGFUSE_INGESTION_VERSION=4
```

Generate the encoded key:

```bash
echo -n "$LANGFUSE_PUBLIC_KEY:$LANGFUSE_SECRET_KEY" | base64
```

**Features:**
- Prompt versioning and management
- Session-based trace grouping
- User feedback collection
- Model cost tracking

> Since v2.5.0, context management and prompt cache hit metrics (context/cache metrics) are also exposed, which can be used to evaluate compression effectiveness and caching benefits.

### LangSmith

LangSmith supports online OTLP trace ingestion through the OpenTelemetry endpoint. Nexent can send traces to a local Collector first, and the Collector forwards them to LangSmith.

**Collector forwarding:**

```bash
cd deploy
[ -f env/monitoring.env ] || cp env/monitoring.env.example env/monitoring.env
vim env/monitoring.env

MONITORING_PROVIDER=langsmith
LANGSMITH_API_KEY=lsv2_xxx
LANGSMITH_PROJECT=nexent
LANGSMITH_OTLP_TRACES_ENDPOINT=https://api.smith.langchain.com/otel/v1/traces

bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider langsmith
```

Nexent backend configuration when it sends OTLP to the Collector:

```bash
ENABLE_TELEMETRY=true
MONITORING_PROVIDER=langsmith
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http
OTEL_EXPORTER_OTLP_METRICS_ENABLED=false
```

For direct backend-to-LangSmith export, set `OTEL_EXPORTER_OTLP_ENDPOINT=https://api.smith.langchain.com/otel`, `LANGSMITH_API_KEY`, and optionally `LANGSMITH_PROJECT`.

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `ENABLE_TELEMETRY` | `false` | Enable/disable monitoring |
| `OTEL_EXPORT_TRAJECTORY_CONTENT` | `false` | When local capture and remote tracing are both enabled, send new Agent trajectories to the configured OTLP receiver with the archived spans and redacted bodies, including prompts, model responses and tool inputs and outputs. Set it in `deploy/env/monitoring.env` for Docker or use `global.monitoring.exportTrajectoryContent` for Helm. |
| `MONITORING_PROVIDER` | `otlp` | Provider profile: `otlp`, `phoenix`, `langfuse`, `langsmith`; plus `local_file` (local capture, see Local Deployment Forms) |
| `MONITORING_DASHBOARD_URL` | (empty) | Browser-accessible monitoring UI URL used by the frontend top bar |
| `MONITORING_DASHBOARD_ALLOWED_ROLES` | `SU` | Comma-separated roles allowed to see the dashboard entry (empty hides it from every role). The frontend hard-excludes the `SPEED` role, so the entry never shows in speed mode even if listed |
| `MONITORING_PROJECT_NAME` | (empty) | Observability platform project name; when unset, no project-name attribute is written |
| `MONITORING_TRACE_CONTENT_MODE` | `summary` | Trace payload mode: `summary` records bounded previews plus metadata, `metrics` records only structure/size metadata, `full` keeps full payloads subject to `MONITORING_TRACE_MAX_CHARS` |
| `MONITORING_TRACE_MAX_CHARS` | `4000` | Maximum characters for each payload preview written to trace attributes |
| `MONITORING_TRACE_MAX_ITEMS` | `20` | Maximum dict keys/list items included in payload previews |
| `OTEL_SERVICE_NAME` | `nexent-backend` | Service identifier |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://localhost:4318` | OTLP base endpoint; SDK derives `/v1/traces` and `/v1/metrics` |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | (empty) | Optional trace-specific endpoint |
| `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` | (empty) | Optional metric-specific endpoint |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | `http` | Protocol: `http` or `grpc` |
| `OTEL_EXPORTER_OTLP_HEADERS` | (empty) | Generic auth headers (comma-separated) |
| `OTEL_EXPORTER_OTLP_AUTHORIZATION` | (empty) | `Authorization` header, commonly used by Phoenix bearer auth and Langfuse |
| `OTEL_EXPORTER_OTLP_X_API_KEY` | (empty) | `x-api-key` header for platforms that require it |
| `OTEL_EXPORTER_OTLP_LANGFUSE_INGESTION_VERSION` | (empty) | Langfuse ingestion version, for example `4` |
| `OTEL_EXPORTER_OTLP_METRICS_ENABLED` | `true` | Whether to export OTLP metrics |
| `LANGSMITH_API_KEY` | (empty) | LangSmith API key; mapped to the `x-api-key` OTLP header |
| `LANGSMITH_PROJECT` | (empty) | Optional LangSmith project header |
| `LANGSMITH_OTLP_TRACES_ENDPOINT` | `https://api.smith.langchain.com/otel/v1/traces` | Collector trace endpoint for online LangSmith |
| `LOCAL_FILE_MONITORING_ENABLED` | `true` | Enables local conversation archives and can run alongside remote OTLP export. |
| `MONITORING_FASTAPI_INCLUDED_URLS` | (empty) | FastAPI auto-instrumentation include-only URL patterns (comma-separated regex); takes precedence over excludes |
| `MONITORING_EXCLUDED_ELASTICSEARCH_OPERATIONS` | `search,indices.stats,…` | Elasticsearch operations excluded from spans (set explicitly empty to disable the filter) |
| `MONITORING_EXCLUDED_SPAN_NAMES` | `knowledge.process.submit,knowledge.upload.batch` | Span names excluded by name (set explicitly empty to disable the filter) |
| `TELEMETRY_SAMPLE_RATE` | `1.0` | Span sampling rate (0-1) |
| `ENABLE_MODEL_MONITORING` | `true` | Enable model-call records (DB records + OpenAI client interception) |
| `MODEL_MONITORING_BATCH_SIZE` | `100` | Batch size for model-call record writes |
| `MODEL_MONITORING_FLUSH_INTERVAL_SECONDS` | `30` | Flush interval for model-call records (seconds) |

With full trajectory export enabled, Runtime sends each batch after the local archive confirms its write. Bodies stored in local blocks travel inline. Runtime logs a warning if the queue is full or delivery fails after bounded retries. The delivery queue is in memory. Restarting the service does not replay historical archives.

## Code Integration

### Agent Boundary Context

At the request boundary, business code only binds the resolved user and Agent metadata once. The SDK then creates Agent, LLM, and Tool spans from the runtime lifecycle:

```python
from nexent.monitor.agent_observability import AgentRunMetadata
# Backend services obtain the configured monitoring_manager from the infrastructure bootstrap layer
from web.server.monitoring.bootstrap import monitoring_manager

monitoring_manager.bind_agent_context(AgentRunMetadata(
    tenant_id=tenant_id,
    user_id=user_id,
    agent_id=agent_request.agent_id,
    conversation_id=agent_request.conversation_id,
    query=agent_request.query,
    is_debug=agent_request.is_debug,
    language=language,
))
```

`monitor_endpoint` is still kept as a compatibility API and low-level escape hatch, but it is no longer the recommended way to add normal Agent observability.

### Trace Payload Policy

Tool input/output, retriever output, and the OpenInference `input.value` / `output.value` attributes share the same payload policy. By default Nexent writes a bounded preview plus structured metadata such as `type`, `size_chars`, `item_count`, `truncated`, and `keys`. Memory search spans intentionally record only result summaries and statistics, not full memory text bodies.

Agent context metrics are emitted from the SDK lifecycle. Each action step records an `agent.step.metrics` event with estimated context tokens, compression calls, cache hits, compression ratio, and token threshold. The final Agent span also receives aggregate step count, max context size, average compression ratio, total compression calls, and cache hit totals.

### Model Call Records

Beyond OTLP traces, the SDK also persists each model call as a database record (controlled by `ENABLE_MODEL_MONITORING`, on by default): an OpenAI client interceptor captures request/response fingerprints and per-attempt details, and `MonitoringRecordBuffer` flushes them in batches for the backend monitoring APIs. Batch size and flush interval are controlled by `MODEL_MONITORING_BATCH_SIZE` and `MODEL_MONITORING_FLUSH_INTERVAL_SECONDS`.

### LLM Call Monitoring

```python
@monitoring_manager.monitor_llm_call("gpt-4", "chat_completion")
def call_llm(messages, **kwargs):
    return llm_response
```

### Agent Step Tracing

```python
with monitoring_manager.trace_agent_step("agent.run.loop", step_type="agent_loop") as span:
    result = execute_tool()
    monitoring_manager.set_tool_output(result)
```

### Tool Call Tracing

```python
with monitoring_manager.trace_tool_call("web_search", "agent_name", {"query": "test"}) as span:
    results = search_web("test")
    monitoring_manager.set_tool_output({"results": results})
```

### Retriever Call Tracing

Knowledge-base search tools are classified as retriever spans automatically by the SDK. Custom retriever integrations can use the same semantics directly:

```python
with monitoring_manager.trace_retriever_call("knowledge_base_search", "agent_name", {"query": "test"}) as span:
    documents = search_knowledge_base("test")
    monitoring_manager.set_retriever_output(documents)
```

### Phoenix Custom Hierarchy Instrumentation

To make Phoenix display an `agent -> chain -> llm/retriever/tool` hierarchy, use the SDK Agent lifecycle entry points together with the OpenInference span-kind helpers:

```python
from nexent.monitor.agent_observability import AgentRunMetadata, get_monitoring_manager

monitoring_manager = get_monitoring_manager()

metadata = AgentRunMetadata(
    tenant_id="tenant_id",
    user_id="user_id",
    agent_id=1,
    conversation_id=1001,
    agent_name="TestAgent",
    query="hello",
)

with monitoring_manager.start_agent_run(metadata):
    with monitoring_manager.trace_agent_step("Step 0", metadata, step_type="agent_loop"):
        with monitoring_manager.trace_llm_request("OpenAIModel.generate", "gpt-4"):
            result = call_llm()

        with monitoring_manager.trace_retriever_call(
            "knowledge_base_search",
            "TestAgent",
            {"query": "hello"},
        ):
            documents = search_knowledge_base("hello")
            monitoring_manager.set_retriever_output(documents)

        monitoring_manager.set_openinference_output({"answer": result})
```

The `agent`, `chain`, `llm`, `retriever`, and `tool` labels on the left of Phoenix come from `openinference.span.kind`. Spans must be created through nested `with` blocks for Phoenix to render them as a tree.

These methods only write generic OpenInference / Nexent attributes; apart from `langfuse.trace.name` (needed for trace-name propagation) no Langfuse-specific span fields are written. The Langfuse provider still receives traces through the OTLP endpoint, and display/filtering relies on generic OTLP/OpenInference attributes.

## OpenInference Semantic Attributes

The system uses OpenInference semantic conventions for AI-specific observability:

### LLM Attributes

| Attribute | Description |
|-----------|-------------|
| `llm.model_name` | Model identifier (e.g., `gpt-4`) |
| `llm.operation.name` | Operation type (e.g., `chat_completion`) |
| `llm.token_count.prompt` | Input token count |
| `llm.token_count.completion` | Output token count |
| `llm.invocation_parameters` | Model parameters (JSON) |
| `llm.time_to_first_token` | TTFT in seconds |

### Agent Attributes

| Attribute | Description |
|-----------|-------------|
| `agent.name` | Agent identifier |
| `agent.step.name` | Step name (e.g., `web_search`) |
| `agent.step.type` | Step type: `tool_call`, `retriever`, `agent_loop`, `protocol`, `verification`, `sandbox_warmup` |
| `agent.tool.name` | Tool name |
| `agent.tool.input` | Tool input preview using the configured trace payload policy |
| `agent.tool.input.*` | Structured tool input metadata: type, size, item count, truncation, keys |
| `agent.tool.output` | Tool output preview using the configured trace payload policy |
| `agent.tool.output.*` | Structured tool output metadata: type, size, item count, truncation, keys |
| `agent.tool.success` | Whether the tool call completed successfully |
| `agent.tool.duration_ms` | Tool call duration |
| `retriever.name` | Retriever name |
| `retrieval.query` | Retriever query |
| `retrieval.results.count` | Retriever result count |
| `retrieval.top_score` | Highest numeric result score when available |
| `retriever.input.*` | Structured retriever input metadata |
| `retriever.output` | Retriever output preview using the configured trace payload policy |
| `retriever.output.*` | Structured retriever output metadata |
| `context.tokens.estimated_input` | Estimated context input tokens per Agent step event |
| `context.tokens.uncompressed_estimated` | Estimated uncompressed context tokens per Agent step event |
| `context.compression.calls` | Compression calls per Agent step event |
| `context.compression.cache_hits` | Compression cache hits per Agent step event |
| `context.compression.ratio` | Compression ratio per Agent step event |

## Metrics

| Metric | Description |
|--------|-------------|
| `llm.request.duration` | Request latency |
| `llm.token.generation_rate` | Tokens per second |
| `llm.time_to_first_token` | TTFT |
| `llm.token_count.prompt` | Input tokens |
| `llm.token_count.completion` | Output tokens |
| `agent.step.count` | Agent step count |
| `agent.error.count` | Agent errors |
| `llm.error.count` | LLM request error count |

## Collector Configuration

By default, the OpenTelemetry Collector only logs data through the debug exporter. This avoids forwarding data back into itself when no external backend is configured. To forward through the Collector, add a platform exporter:

```yaml
exporters:
  otlphttp/langsmith:
    traces_endpoint: https://api.smith.langchain.com/otel/v1/traces
    headers:
      x-api-key: YOUR_LANGSMITH_API_KEY
      Langsmith-Project: nexent

service:
  pipelines:
    traces:
      exporters: [otlphttp/langsmith, debug]
```

Local Phoenix and Langfuse each use a dedicated Collector configuration:

- `deploy/docker/assets/monitoring/otel-collector-phoenix-config.yml`
- `deploy/docker/assets/monitoring/otel-collector-langfuse-config.yml`
- `deploy/docker/assets/monitoring/otel-collector-langsmith-config.yml`

See `deploy/docker/assets/monitoring/otel-collector-config.yml` for the base debug-only configuration.

## Graceful Degradation

When OpenTelemetry dependencies are not installed, monitoring gracefully disables:

```python
uv pip install nexent          # Basic package - no monitoring
uv pip install nexent[performance]  # With OTLP support
```

All monitoring methods work without errors when disabled - decorators pass through, context managers yield None.

## Troubleshooting

### No data appearing

1. Check `ENABLE_TELEMETRY=true` in `deploy/env/monitoring.env`
2. Verify OTLP endpoint is reachable
3. Check authentication headers are correct

### Connection errors

1. Test endpoint: `curl -v $OTEL_EXPORTER_OTLP_ENDPOINT/v1/traces`
2. Verify protocol matches endpoint (`http` vs `grpc`)
3. Check Collector logs: `docker logs nexent-otel-collector`

### Wrong attributes

1. Verify OpenInference attributes in platform UI
2. Check span attribute naming: `llm.model_name` not `model_name`
3. Review platform-specific attribute requirements
