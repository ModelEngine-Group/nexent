# Nexent OpenTelemetry Observability Design

Generation date: 2026-05-06
Baseline branch: the OpenTelemetry feature branch at the time of writing

## Observability Foundations

Observability asks whether a system can be understood and debugged from its runtime signals. Compared with traditional monitoring that only answers "is the system up?", observability emphasizes inferring internal state from runtime signals, helping engineers and operators answer questions such as:

- Why is the current request slow?
- Which step of the Agent failed?
- Are LLM call latency, time-to-first-token, and token rate abnormal?
- What is the complete execution chain of a user, session, or Agent?
- What input, output, tool-call, and error context was present when the problem occurred?

The industry usually splits observability into three pillars: Metrics, Logs, and Traces. They solve different problems and must be combined.

| Pillar | Core question | Typical data | Best suited for | Role in Nexent |
|--------|---------------|--------------|-----------------|----------------|
| Metrics | "Is the system abnormal overall?" | Counters, histograms, rates, quantiles | Trends, alerting, capacity planning, SLO/SLA | Track LLM request latency, TTFT, token rate, error counts, Agent step/tool calls |
| Logs | "What happened at that moment?" | Time-ordered text or structured events | Exception context, single-point debugging, auditing key behavior | Keep runtime logs and record key Agent/LLM/Tool events via span events/attributes |
| Traces | "Which steps did one request go through?" | Traces, spans, span events, upstream/downstream relations | Distributed call chains, streaming Agent execution, cross-service latency | Link HTTP endpoints, Agent runs, LLM generate, tool calls, and the final answer |

The pillars complement rather than replace each other. Metrics find problems (e.g., a rise in LLM errors); traces localize them (e.g., which tool `agent.run` was stuck on); logs add detail (stack traces, prompt summaries, tool output). For LLM agents, plain HTTP metrics cannot explain agent behavior, so Agent/LLM/Tool semantics must be written into the trace hierarchy.

## Agent Observability Industry Landscape

Agent observability is expanding from traditional APM's "are endpoints healthy and services fast?" toward "why did the agent decide this, which step introduced bad context, did tools or retrieval mislead the model, and are cost and quality under control?". The core difficulty is not a single LLM call but that one user request crosses routing, memory, planning, retrieval, tool calls, generation, final answers, and feedback, with each stage able to affect the result.

Common integration paths:

| Path | Typical approach | Best suited for | Caveats |
|------|------------------|-----------------|---------|
| Platform SDK direct | Langfuse SDK, LangSmith SDK, Datadog / New Relic SDK, framework callbacks | Quick access to one platform's capabilities (prompt management, scoring, evaluation, cost) | Stronger platform lock-in; migrating or dual-writing to other backends is costly |
| OpenTelemetry SDK to platform OTLP endpoint | The app writes OTLP HTTP/gRPC directly to Phoenix, Langfuse, LangSmith, Datadog, etc. | Keep the OTel instrumentation model while reducing local components | Auth, redaction, sampling, and multi-backend fan-out land in app config or the platform |
| OpenTelemetry Collector relay | The app writes only to the Collector; the Collector forwards to Phoenix, Langfuse, LangSmith, or enterprise APM | Unified batching, sampling, redaction, header injection, multi-backend forwarding, private deployment | One more runtime component; Collector config and availability must be maintained |
| Platform agent / gateway relay | Datadog Agent, New Relic agent, or an in-house telemetry gateway | Enterprises with existing APM infrastructure, permissions, egress, and audit requirements | Data models may be transformed by the platform; confirm AI semantic compatibility |

Public documentation of well-known agent/LLM frameworks shows a two-layer split: the framework or platform expresses agent/LLM runtime semantics, while OpenTelemetry/OTLP exports traces, metrics, and logs. Some frameworks are OTel-native, some convert through OpenInference/OpenLIT/OpenLLMetry instrumentation, and some keep a proprietary tracing SDK and forward via processors, callbacks, or platform integrations.

| Agent / platform | Native observability | Common frameworks / SDKs | OTel / OTLP path | Semantic focus | Limitations |
|------------------|----------------------|--------------------------|------------------|----------------|-------------|
| LangChain / LangGraph | LangSmith tracing, threads, feedback, evaluation for chains, graphs, runs | LangSmith SDK, LangSmith OTel, OpenTelemetry SDK, Collector | With `LANGSMITH_OTEL_ENABLED=true` produces OTel spans; LangSmith provides an OTLP traces endpoint; supports Collector fan-out | chain, graph node, LLM, tool, retriever, thread, feedback, eval | Richest LangSmith semantics; generic OTel backends need extra graph/thread/eval dimensions |
| LlamaIndex | Built-in instrumentation/callbacks; official observability page covers LlamaTrace, Phoenix, SigNoz, MLflow, Langfuse, OpenLLMetry, OpenLIT, AgentOps | OpenInference LlamaIndex instrumentation, LlamaTrace/Phoenix, Langfuse, OpenLLMetry, OpenLIT, MLflow | Phoenix/LlamaTrace, SigNoz, Langfuse, OpenLIT all export via OTel/OTLP; commonly `openinference-instrumentation-llama-index` + OTLP exporter | RAG query engine, retriever, index, agent workflow, LLM, tool, tokens, latency | Strong RAG semantics; integrations differ in attribute mapping and evaluation |
| OpenAI Agents SDK | Built-in tracing recording runner, agent, generation, function tool, guardrail, handoff, speech spans | OpenAI Traces dashboard, custom trace processors, external processors (Phoenix, MLflow, LangSmith, Langfuse, AgentOps, Datadog) | Not OTel spans by default; entering OTLP usually requires an external tracing processor or custom OTel/OTLP adapter | agent run, LLM generation, function tool, handoff, guardrail, custom events, session grouping | Complete agent semantics but needs a conversion layer to the OTel data model; sensitive input/output may be captured by default |
| AutoGen | New AutoGen has built-in tracing/observability with OpenTelemetry runtime support following agent/tool and GenAI conventions; 0.2 mainly logging and partner providers | OpenTelemetry SDK, OTLP exporter, Jaeger/Zipkin, OpenAI instrumentor, AgentOps | Configure OTel `TracerProvider` and OTLP exporter directly to send AgentChat/GroupChat events to OTel backends | Multi-agent messages, agent runtime, tools, LLM calls, group chat, message metadata | Large version differences; confirm AgentChat/Core vs legacy 0.2 logging |
| Dify | Product-internal Monitoring Dashboard and Run History for app metrics and workflow/node tracing; external Langfuse/LangSmith support | Dify built-in monitoring, Langfuse integration, LangSmith integration | Official docs mainly describe platform-to-Langfuse/LangSmith integration and field mapping | app, workflow/chatflow, node, message, dataset retrieval, tool, moderation, token, user/session | Strong product semantics for low-code apps; weaker OTLP portability than native OTel |
| CrewAI | CrewAI AMP built-in tracing via `tracing=True` or `CREWAI_TRACING_ENABLED=true` for crew/flow | CrewAI AMP, OpenLIT, Langfuse, LangSmith OTel, Langtrace, Arize Phoenix, MLflow, Opik, Weave, Portkey | OpenLIT is OTel-native with `OTEL_EXPORTER_OTLP_ENDPOINT`; LangSmith/CrewAI uses `opentelemetry-instrumentation-crewai`; Langfuse via OpenInference CrewAI instrumentation | agent, task, crew, flow, tool, LLM, task sequences, cost, latency | Many integrations with inconsistent semantics; clarify data ownership and redaction between AMP and third-party OTel |
| smolagents | Official "Inspecting runs with OpenTelemetry" adopts the OpenTelemetry standard for agent runs | `smolagents[telemetry]`, OpenInference `SmolagentsInstrumentor`, Phoenix, Langfuse, OpenTelemetry SDK | `SmolagentsInstrumentor` produces OTel spans; `OTLPSpanExporter` to Phoenix or other OTel-compatible platforms | CodeAgent, ToolCallingAgent, managed agents, tool calls, LLM interactions, multi-step execution | Lightweight with a clear OTel path; complex evaluation, feedback, and product permissions rely on the backend platform |

The industry is not converging on a single observability platform but on three shapes:

- Framework-native OTel: new AutoGen, smolagents, Vercel AI SDK, Semantic Kernel reach OTLP/Collector/enterprise APM directly.
- OTel instrumentation bridges: LlamaIndex, CrewAI, LangChain/LangGraph convert framework semantics via OpenInference, OpenLIT, OpenLLMetry, LangSmith OTel.
- Proprietary tracing re-export: OpenAI Agents SDK, Dify, CrewAI AMP keep product semantics, then interoperate with OTel/LLMOps platforms via processors, callbacks, or field mapping.

For Nexent, the robust strategy is: core instrumentation generates OpenTelemetry spans directly, with span attributes compatible with OpenInference, OpenTelemetry GenAI, and Langfuse/LangSmith semantics; externally only OTLP exportability is promised, without binding business chains to any platform SDK. This reaches LLMOps platforms like Phoenix/Langfuse/LangSmith as well as generic or enterprise backends like Datadog, New Relic, Elastic, and Honeycomb.

The key is therefore neither picking a "single platform" nor forcing every chain through a Collector, but modeling telemetry as a migratable, composable, extensible structure: standard trace/metric/log at the bottom, Agent/LLM/Tool/Retriever/Session/User/Evaluation semantics on top. This avoids locking monitoring to one vendor or private SDK early in the product.

## Why OpenTelemetry

```mermaid
timeline
    title Observability framework and protocol evolution timeline
    2010 : Google publishes the Dapper paper
    2012 : Prometheus starts at SoundCloud
    2015 : Jaeger forms and grows inside Uber
    2016 : OpenTracing enters the CNCF
    2017 : OpenCensus promotes tracing + stats/metrics + tags
    2019 : OpenTracing and OpenCensus merge into OpenTelemetry
    2021 : OpenTelemetry reaches CNCF Incubating
    2022 : OpenTracing archived; OpenTelemetry Metrics ships RC and enters its GA cycle
    2023 : OpenCensus maintenance ends after July 31
    2024 : Prometheus keeps improving OpenTelemetry/OTLP interoperability
```

OpenTelemetry is today's mainstream open standard for observability, providing a unified API, SDK, semantic conventions, and the OTLP transport protocol. Nexent chose OpenTelemetry as the monitoring backbone because:

- Standardization: unified spans, events, and metrics express HTTP, Agent, LLM, and Tool signals, reducing the intrusion of platform-specific models into business code.
- Portability: the same instrumentation can be reported via OTLP to Phoenix, Langfuse, LangSmith, or any other compatible backend; switching platforms mostly changes config and Collector pipelines.
- Extensibility: the OpenTelemetry Collector forwards, filters, batches, injects auth headers, and fans out to multiple backends without touching business code.
- Mature ecosystem: FastAPI, requests, and other base components already have auto-instrumentation; Nexent only adds Agent/LLM/Tool business spans.
- No lock-in: platform SDKs can be an enhancement layer, but the core chain never depends on a single platform SDK, avoiding rewrites during platform migration or on-premise deployment.
- Fits agent scenarios: the parent-child span structure naturally expresses `agent.run -> chain step -> LLM generate/tool call -> final answer` multi-step execution.

Nexent's implementation principle: business code only produces standard OpenTelemetry signals plus a few compatibility attributes; platform differences converge into configuration, the Collector, and the display layer.

## OTel Specification Overview

"OTel specification" here means the OpenTelemetry Specification and companion specifications. It is not an SDK or a monitoring platform but a compatibility contract governing how observability data is generated, named, propagated, processed, and exported. Language SDKs, Collectors, backend platforms, and auto-instrumentation libraries implement this contract so that cross-language, cross-framework, cross-backend interoperability works.

In one sentence: the OTel specification is the standard OpenTelemetry defines for traces, metrics, and logs so that different languages, frameworks, Collectors, and backends interoperate.

The OTel specification evolves per signal. Tracing, Metrics, Logs, and Baggage are the main signals today; Profiles are in development, and Events are usually discussed as a specific form of Logs. Each mature signal comprises an API, SDK, OTLP, Collector, and instrumentation/contrib ecosystem, with semantic conventions keeping different languages and components consistent.

From an implementation perspective the spec has six practical layers:

| Area | Core concepts | Purpose |
|------|---------------|---------|
| Signals | Traces, Metrics, Logs, Baggage, Profiles | Define observability data types. Nexent focuses on Traces and Metrics; Logs are supplemented by app logs and span events; Profiles are not adopted |
| API | Tracer, Meter, Logger, Context, Propagator | Stable interfaces for business code and instrumentation; instrumentation depends only on the API, never a concrete exporter |
| SDK | TracerProvider, MeterProvider, SpanProcessor, MetricReader, Sampler, Resource | Runtime capabilities: sampling, batching, resource description, export |
| Data Model | Span, Metric, LogRecord, Resource, Instrumentation Scope | Telemetry data structures ensuring a consistent understanding across languages and platforms |
| Context Propagation | Context, SpanContext, Baggage, Propagator | Pass trace context across services, threads, async tasks, and downstream requests so chains connect |
| OTLP | OTLP HTTP, OTLP gRPC, protobuf payload | OpenTelemetry's native transport carrying traces, metrics, logs from apps or Collectors to backends |
| Semantic Conventions | Standard attribute names, span names, metric names, units, enums | Unify HTTP, database, RPC, messaging semantics; for AI, Nexent additionally aligns with OpenInference and Langfuse attributes |

### Signals

OTel abstracts observability data into signals. Each has an independent API and data model but shares Resource, Context, and propagation.

- Traces: parent-child related spans describing one logical operation. Nexent uses traces for the `agent.run` → LLM → Tool → Final Answer chain.
- Metrics: counters, histograms, gauges describing aggregated trends and distributions. Nexent uses metrics for LLM latency, TTFT, token rate, and errors.
- Logs: discrete events as LogRecords or traditional log integration. Nexent does not export the Logs signal as the main chain today but supplements error context via app logs and span events.
- Baggage: cross-process key-value context for tenant, user, or experiment labels that participate in filtering and correlation. Control cardinality and sensitive data.
- Profiles: code-level resource profiling, still maturing in OpenTelemetry. Nexent does not collect profiles to avoid extra runtime overhead.

Nexent's current strategy: Traces first, because agent runs need parent-child spans; Metrics retained for trends, alerting, and dashboards; Logs carried by app logs and span events, with a Collector Logs pipeline possible later.

### API and SDK

OTel separates API and SDK:

- The API is the stable interface instrumentation depends on: `trace.get_tracer()`, `start_as_current_span()`, `meter.create_counter()`.
- The SDK is the runtime implementation: providers, span/metric processing, sampling, batch export, error handling.

Library code depends only on the API; the app configures the SDK at startup. Nexent's SDK instrumentation follows this model: business functions only create spans, events, and metrics; whether it is enabled, where it exports, and HTTP vs gRPC are decided by `MonitoringConfig` and environment variables.

This layering defines Nexent's boundary:

- Business code never creates exporters or references platform clients like Phoenix or Langfuse.
- The initialization layer creates the SDK provider, resource, processors, readers, and exporters.
- Platform differences are expressed through provider profiles, OTLP endpoints, headers, and Collector pipelines.

### Resource and Instrumentation Scope

Resource describes the telemetry source: service name, version, instance, deployment environment, project. Nexent writes:

- `service.name`: default `nexent-backend`
- `service.version`: currently fixed to `1.0.0`
- `service.instance.id`: currently fixed to `nexent-instance-1`
- `telemetry.provider`: current provider profile, e.g. `otlp`, `phoenix`, `langfuse`, `langsmith`
- `project.name`: written when `MONITORING_PROJECT_NAME` is configured

Instrumentation Scope describes the instrumentation library or module producing telemetry. If distinguishing the Nexent SDK, FastAPI auto-instrumentation, and third-party libraries becomes necessary later, scope-level filtering can help.

### Context Propagation

The core of tracing is context propagation. After a request enters through HTTP, downstream Agent steps, LLM calls, and tool calls must stay in the same trace context for the monitoring UI to show correct parent-child hierarchy.

OTel Context is an immutable, execution-scoped container carrying the current span, baggage, and other cross-cutting data. Propagators encode that context at request boundaries (e.g., HTTP headers) for downstream restoration. For Nexent, in-process async, generator, thread, and tool-call context matters more than cross-service header propagation.

Key handling:

- Business entry binds `AgentRunMetadata` once, holding tenant, user, agent, conversation, query, language, memory, and other request-level metadata.
- The SDK creates the top-level `agent.run` span in `NexentAgent.agent_run_with_observer`, and Agent loop, LLM, and Tool lifecycles inherit context automatically.
- `monitor_endpoint` remains a compatibility API and low-level escape hatch, no longer the recommended way to add business instrumentation.
- Agent, LLM, and Tool spans write unified OpenInference and Nexent custom attributes, avoiding binding business traces to a single platform's fields.

### Semantic Conventions

Semantic conventions define the naming and meaning of common telemetry fields: HTTP method, URL, status code, error type, metric units, etc. Their value is a shared understanding across services, languages, and platforms.

Nexent uses three layers:

- OTel general semantics: service, resource, HTTP auto-instrumentation, metric instruments, and other base fields.
- OpenInference semantics: AI span types such as `openinference.span.kind=AGENT|CHAIN|LLM|TOOL|RETRIEVER`, matching Phoenix and similar AI observability platforms.

When platform displays differ, Nexent keeps generic OpenTelemetry / OpenInference semantics for business spans and does not write platform-specific fields.

### OTLP and the Collector Pipeline

OTLP is OpenTelemetry's native transport over HTTP and gRPC. The Nexent backend only sends data to an OTLP endpoint; backend platform differences are handled by the Collector.

A Collector pipeline has three parts:

- Receiver: accepts OTLP traces/metrics/logs from applications.
- Processor: batching, memory limits, resource attribute enrichment, filtering, sampling.
- Exporter: forwards data to Phoenix, Langfuse, LangSmith, or other OTLP-compatible backends.

OTLP is request/response style: the client sends an export request; the server returns success, partial success, or failure. Nexent currently supports:

- OTLP HTTP: the default protocol, friendly to gateways, cloud platforms, and local Collectors.
- OTLP gRPC: suited to internal networks and higher-throughput scenarios.
- Base endpoint and signal endpoints: configure a base endpoint and let the SDK derive `/v1/traces` and `/v1/metrics`, or configure signal-specific endpoints directly to avoid path re-joining.

The benefit: app-side config stays stable, and platform migration / on-premise deployment mostly changes Collector config. For example, the `langsmith` form forwards traces to online LangSmith; the `phoenix` form forwards to Phoenix; the `otlp` form validates that data is produced via the debug exporter first.

## Design Goals

Nexent's monitoring capability uses OpenTelemetry as the backbone; the SDK and backend only generate standard spans, events, and metrics and export via OTLP. Phoenix, Langfuse, LangSmith, and standard OTLP backends plug in as configurable exporters; business code is not bound to a single platform.

Core goals:

- Keep trace context during streaming agent runs, covering the API, service preparation, the Agent async generator, the Agent thread, streaming LLM output, Python interpreter execution, real tool calls, and the final answer.
- Describe Agent/LLM/Tool/Retriever semantics via OpenInference attributes so one instrumentation serves multiple OTLP backends.
- Support the `otlp`, `phoenix`, `langfuse`, `langsmith` provider profiles.
- Uniformly control backend export config, local deployment forms, and the frontend monitoring entry via environment variables.
- Support base and signal-specific endpoints, avoiding `/v1/traces` and `/v1/metrics` path re-joining.
- FastAPI/requests auto-instrumentation is configurable; ASGI `receive/send` noise in streaming endpoints is suppressed by default.

## Tech Stack

| Category | Implementation |
|----------|----------------|
| Standard framework | OpenTelemetry API/SDK |
| Export protocol | OTLP HTTP, OTLP gRPC |
| Trace exporter | `opentelemetry-exporter-otlp` HTTP/gRPC trace exporter |
| Metric exporter | `opentelemetry-exporter-otlp` HTTP/gRPC metric exporter |
| Auto-instrumentation | FastAPI instrumentation, requests instrumentation; requests off by default |
| AI semantics | OpenInference attributes, Langfuse OTel attributes, Nexent custom business attributes |
| Agent framework | SmolAgents `CodeAgent` extension, Nexent `CoreAgent`, `NexentAgent` |
| Configuration | Environment variables |
| Collector | `otel/opentelemetry-collector-contrib`, supporting the debug, Phoenix, Langfuse, LangSmith deployment forms |

## Overall Architecture

```mermaid
flowchart LR
  Backend[Nexent Backend / SDK] --> OTel[OpenTelemetry TracerProvider / MeterProvider]
  OTel --> Exporter[OTLP Trace / Metric Exporter]
  Exporter --> Collector[OpenTelemetry Collector]
  Collector --> Phoenix[Arize Phoenix]
  Collector --> Langfuse[Langfuse]
  Collector --> LangSmith[LangSmith]
  Collector --> Other[OTLP Backend]

  Backend --> FastAPI[FastAPI Auto Instrumentation]
  Backend --> Manual[Manual AI Spans]
  Manual --> OI[OpenInference Attributes]
  Manual --> LF[Nexent Custom Attributes]
```

## Configuration Model

### Environment Variables

The deploy script reads `MINIO_IMAGE` from the selected image-source config, shared by the Nexent and Langfuse MinIO services.

| Variable | Default | Description |
|----------|---------|-------------|
| `ENABLE_TELEMETRY` | `false` | Monitoring master switch |
| `MONITORING_PROVIDER` | `otlp` | Monitoring provider and deployment form: `otlp`, `phoenix`, `langfuse`, `langsmith`; plus the `local_file` local-capture form |
| `MONITORING_DASHBOARD_URL` | empty | Frontend top-bar monitoring entry URL; the backend only reads and passes it through |
| `MONITORING_DASHBOARD_ALLOWED_ROLES` | `SU` | Roles allowed to see the monitoring entry, comma-separated; empty hides it from every role. The frontend hard-excludes the `SPEED` role |
| `MONITORING_PROJECT_NAME` | empty | Platform project name; when unset, no project-name attribute is written |
| `OTEL_SERVICE_NAME` | `nexent-backend` | OpenTelemetry service name |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://localhost:4318` | OTLP base endpoint |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | empty | Optional trace-specific endpoint |
| `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` | empty | Optional metric-specific endpoint |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | `http` | `http` or `grpc` |
| `OTEL_EXPORTER_OTLP_HEADERS` | empty | Generic `key=value,key2=value2` headers |
| `OTEL_EXPORTER_OTLP_AUTHORIZATION` | empty | `Authorization` header, commonly Phoenix bearer auth and Langfuse Basic Auth |
| `OTEL_EXPORTER_OTLP_X_API_KEY` | empty | `x-api-key` header for platforms that require it |
| `OTEL_EXPORTER_OTLP_LANGFUSE_INGESTION_VERSION` | empty | Langfuse ingestion version, e.g. `4` |
| `LANGSMITH_API_KEY` | empty | LangSmith API key; mapped to `x-api-key` for direct backend export, injected into the exporter header for Collector forwarding |
| `LANGSMITH_PROJECT` | empty | Optional LangSmith project header |
| `LANGSMITH_OTLP_TRACES_ENDPOINT` | `https://api.smith.langchain.com/otel/v1/traces` | Collector trace endpoint for online LangSmith |
| `OTEL_EXPORTER_OTLP_METRICS_ENABLED` | `true` | Whether to export metrics |
| `MONITORING_INSTRUMENT_REQUESTS` | `false` | Whether to enable requests auto HTTP client spans |
| `MONITORING_FASTAPI_EXCLUDED_URLS` | empty | FastAPI auto-instrumentation excluded URLs, comma-separated regex |
| `MONITORING_FASTAPI_EXCLUDE_SPANS` | `receive,send` | Exclude ASGI internal `receive/send` spans; keep the default for streaming endpoints |
| `OTEL_COLLECTOR_VERSION` | `0.151.0` | Local OpenTelemetry Collector Contrib image version |
| `PHOENIX_VERSION` | `15` | Local Phoenix image version |
| `LANGFUSE_VERSION` | `3` | Local Langfuse Web/Worker image version |
| `LANGFUSE_POSTGRES_VERSION` | `15-alpine` | Local Langfuse Postgres image version |
| `LANGFUSE_CLICKHOUSE_VERSION` | `26.3-alpine` | Local Langfuse ClickHouse image version |
| `LANGFUSE_REDIS_VERSION` | `alpine` | Local Langfuse Redis image version |

## Endpoint Rules

The HTTP exporter accepts two input forms:

- base endpoint: `https://cloud.langfuse.com/api/public/otel`
- signal endpoint: `https://cloud.langfuse.com/api/public/otel/v1/traces`

The SDK derives the final address per signal:

| Input | Trace endpoint | Metric endpoint |
|-------|----------------|-----------------|
| `https://host/api/public/otel` | `https://host/api/public/otel/v1/traces` | `https://host/api/public/otel/v1/metrics` |
| `https://host/api/public/otel/v1/traces` | unchanged | `https://host/api/public/otel/v1/metrics` |
| `https://host/api/public/otel/v1/metrics` | `https://host/api/public/otel/v1/traces` | unchanged |

## Platform Integration

### Pure OTLP / Self-managed Collector

```bash
MONITORING_PROVIDER=otlp
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http
```

The frontend top-bar monitoring entry no longer maps UI ports and paths per provider in code. The backend reads `MONITORING_DASHBOARD_URL` and `MONITORING_DASHBOARD_ALLOWED_ROLES` and returns them via `/monitoring/status`; when the URL is empty or the current role is not allowed, the frontend hides the entry. For example, the local Phoenix form can set in `deploy/env/monitoring.env`:

```bash
MONITORING_PROVIDER=phoenix
MONITORING_DASHBOARD_URL=http://localhost:6006
MONITORING_DASHBOARD_ALLOWED_ROLES=SU
```

### Phoenix

Phoenix recognizes AI span types via OpenInference attributes; the core field is `openinference.span.kind`.

```bash
MONITORING_PROVIDER=phoenix
OTEL_EXPORTER_OTLP_ENDPOINT=https://app.phoenix.arize.com/s/YOUR_SPACE
OTEL_EXPORTER_OTLP_AUTHORIZATION="Bearer YOUR_PHOENIX_API_KEY"
OTEL_EXPORTER_OTLP_METRICS_ENABLED=false
MONITORING_PROJECT_NAME=nexent-production
```

### Langfuse

Langfuse's OTLP HTTP base endpoint is `/api/public/otel` with Basic Auth. Real-time ingestion should carry `x-langfuse-ingestion-version=4`.

```bash
MONITORING_PROVIDER=langfuse
OTEL_EXPORTER_OTLP_ENDPOINT=https://cloud.langfuse.com/api/public/otel
OTEL_EXPORTER_OTLP_AUTHORIZATION="Basic BASE64_PUBLIC_SECRET"
OTEL_EXPORTER_OTLP_LANGFUSE_INGESTION_VERSION=4
OTEL_EXPORTER_OTLP_METRICS_ENABLED=false
```

The current implementation only writes generic OpenTelemetry / OpenInference / Nexent attributes; apart from `langfuse.trace.name` (needed for trace-name propagation) no other `langfuse.*` span attributes are written, and Langfuse receives generic spans via OTLP.

### LangSmith

LangSmith's online OTLP trace endpoint is `https://api.smith.langchain.com/otel/v1/traces` with `x-api-key` header auth, and a `Langsmith-Project` header selects the project. The recommendation is still to have the Nexent backend report to the local Collector, which injects the LangSmith API key and forwards traces:

```bash
MONITORING_PROVIDER=langsmith
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http
OTEL_EXPORTER_OTLP_METRICS_ENABLED=false
```

The Collector side configures `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, and `LANGSMITH_OTLP_TRACES_ENDPOINT`. The LangSmith form currently forwards traces only; metrics stay in the Collector debug pipeline.

## Local Deployment Design

Local deployment selects a form via the Docker deploy script's `--monitoring-provider`. All forms keep the OpenTelemetry Collector as the entry point; the Nexent backend reports to `http://otel-collector:4318` (in-network) or `http://localhost:4318` (host), and platform differences only appear in Collector exporters and the local service combination.

| Form | Collector config | Local services | Data destination | Notes |
|------|------------------|----------------|------------------|-------|
| `otlp` | `otel-collector-config.yml` | Collector | debug exporter | Minimal form to validate span/metric production, or manually edit the config to forward to a cloud platform |
| `phoenix` | `otel-collector-phoenix-config.yml` | Collector + Phoenix | `http://phoenix:6006/v1/traces` | The Phoenix container provides both the UI and OTLP HTTP/gRPC trace collection, good for local trace debugging |
| `langfuse` | `otel-collector-langfuse-config.yml` | Collector + Langfuse Web/Worker + Postgres + ClickHouse + MinIO + Redis | `http://langfuse-web:3000/api/public/otel/v1/traces` | Langfuse v3 has multiple components, good for validating full LLMOps capability |
| `langsmith` | `otel-collector-langsmith-config.yml` | Collector | `https://api.smith.langchain.com/otel/v1/traces` | Online LangSmith trace analysis; the API key is configured only in the Collector environment |

Startup commands:

```bash
cd deploy
bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider otlp
bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider phoenix
bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider langfuse
bash deploy.sh docker --components infrastructure,monitoring --monitoring-provider langsmith
```

Deploy script responsibilities:

- Create or reuse `nexent_network` (the network name declared by all compose files).
- Generate `monitoring.env` from `monitoring.env.example` on first start.
- Select the Docker Compose profile based on `MONITORING_PROVIDER` (or the `--monitoring-provider` argument).
- Set `OTEL_COLLECTOR_CONFIG_FILE` per deployment form.
- In the local Langfuse form, the deploy script always generates the Basic Auth header from the init project's public/secret keys (overwriting stale values) into `LANGFUSE_OTLP_AUTH_HEADER`.
- The online LangSmith form requires `LANGSMITH_API_KEY` and validates it at startup, so the Collector does not silently drop unauthorized traces.

### Phoenix Local Form

Phoenix uses the `arizephoenix/phoenix` image and exposes:

| Port | Purpose |
|------|---------|
| `6006` | Phoenix UI and OTLP HTTP `/v1/traces` |
| `4319` | Mapped to in-container gRPC OTLP `4317`, avoiding conflicts with the Collector gRPC port |

Compose sets `PHOENIX_WORKING_DIR=/mnt/data` and mounts the `phoenix-data` volume so traces survive local restarts. The Collector uses the `otlphttp/phoenix` exporter with the base endpoint `http://phoenix:6006`; the Collector appends `/v1/traces` per OTLP HTTP rules.

### Langfuse Local Form

Langfuse v3 local deployment splits into application containers and storage components:

| Component | Purpose |
|-----------|---------|
| `langfuse-web` | UI, API, OTLP HTTP ingestion |
| `langfuse-worker` | Async consumption and processing of trace events |
| `langfuse-postgres` | Transactional metadata |
| `langfuse-clickhouse` | trace/observation/score analytics data |
| `langfuse-minio` | S3-compatible object storage for events and large objects |
| `langfuse-redis` | Queues and cache |

Init parameters come from `LANGFUSE_INIT_*`, creating an init project with id `nexent` and name `Nexent` plus local API keys (key values carry the `-local` suffix). The Collector uses the `otlphttp/langfuse` exporter with endpoint `http://langfuse-web:3000/api/public/otel`, carrying:

```yaml
headers:
  Authorization: ${env:LANGFUSE_OTLP_AUTH_HEADER}
  x-langfuse-ingestion-version: "4"
```

Default keys are for local validation only. Production or shared environments must replace auth keys, database passwords, object-storage keys, and `LANGFUSE_ENCRYPTION_KEY`, and add backup, HA, and upgrade strategies.

## Span Semantic Mapping

| Nexent scenario | OpenInference |
|-----------------|---------------|
| Agent entry | `openinference.span.kind=AGENT` |
| Service preparation, streaming generation, thread execution, normal steps | `openinference.span.kind=CHAIN` |
| LLM calls | `openinference.span.kind=LLM` |
| Tool calls | `openinference.span.kind=TOOL` |
| Retrieval calls | `openinference.span.kind=RETRIEVER` |

Context attributes:

| Attribute | Description |
|-----------|-------------|
| `input.value` / `output.value` | OpenInference input/output |
| `metadata` | OpenInference JSON metadata |
| `session.id` / `user.id` | OpenInference session and user |
| `tag.tags` | OpenInference tags |

## Instrumentation Inventory

| Instrumentation | Location | Type | Content | Purpose |
|-----------------|----------|------|---------|---------|
| FastAPI auto spans | `MonitoringManager.setup_fastapi_app` | HTTP server | route, method, status, duration | API entry latency and error localization |
| FastAPI `receive/send` exclusion | `fastapi_exclude_spans` | Noise config | default `receive,send` | Avoid flooding traces with `unknown POST /agent/run http ...` from SSE streaming endpoints |
| requests auto spans | `MonitoringConfig.instrument_requests` | HTTP client | External request URL, method, status | Off by default; enable when analyzing external HTTP dependencies |
| `AgentRunMetadata` | backend `build_agent_run_context` boundary (backend/management/services/agent/context.py) | context | tenant, user, agent, conversation, query, language, memory, file count | Business layer binds the request context once; later spans inherit it automatically in the SDK |
| `agent.run` | `NexentAgent.agent_run_with_observer` | AGENT | query, session, user, tenant, agent, metadata, tags | Top-level business trace for one agent run |
| `agent.run.loop` | `NexentAgent.agent_run_with_observer` | CHAIN | Agent loop, steps, final output | Track the actual agent execution lifecycle |
| `{display_name or model_id}.generate` | `sdk/nexent/core/models/openai_llm.py` | LLM / generation | model, temperature, top_p, messages, input/output, tokens, TTFT, chunk count | LLM performance, cost, output, and exception analysis |
| `python_interpreter` | `sdk/nexent/core/agents/cores/smolagents/core_agent.py` | TOOL | generated code, step number, execution output and logs | Observe CodeAgent interpreter execution |
| Real tool names | `sdk/nexent/core/agents/cores/smolagents/agent.py` (wrapped uniformly in `create_single_agent`) | TOOL | local/MCP/langchain/builtin tool input/output | Observe real tool availability, latency, errors, and input/output |
| `monitor_endpoint` | SDK compatibility API | AGENT / CHAIN | custom operation, parameters, errors | Low-level escape hatch; not recommended for new business instrumentation |
| `start_agent_run` / `trace_agent_step` / `trace_retriever_call` | SDK public API | AGENT / CHAIN / RETRIEVER | Agent metadata, input/output, session, user | SDK lifecycle instrumentation and limited custom hierarchy instrumentation |
| `trace_tool_call` | SDK public API | TOOL | tool name, input, output, duration, errors | SDK user-defined tool instrumentation |

### Event Inventory

| Span / location | Event | Main attributes | Purpose |
|-----------------|-------|-----------------|---------|
| `agent.run` | `agent.run.started` / `agent.run.completed` / `agent.run.error` | `error.*` | Observe the start, end, and exceptions of one agent run |
| LLM span | `completion_started` / `first_token_received` / `token_generated` / `completion_finished` / `model_stopped` / `error_occurred` | `model_id`, `temperature`, `top_p`, `message_count`, `total_duration`, `output_length`, `chunk_count`, `error.*` | Analyze model parameters, streaming timing, stops, and exceptions |
| Tool span | span attributes `agent.tool.input` / `agent.tool.output` | JSON strings, `agent.tool.duration_ms`, `error.*` | Analyze tool input/output, duration, and exceptions |

## Metrics

| Metric | Type | Dimensions | Purpose |
|--------|------|------------|---------|
| `llm.request.duration` | histogram | model, operation | LLM request latency |
| `llm.token.generation_rate` | histogram | model | tokens/s |
| `llm.time_to_first_token` | histogram | model | TTFT |
| `llm.token_count.prompt` | counter | model | Input token cost |
| `llm.token_count.completion` | counter | model | Output token cost |
| `llm.error.count` | counter | model, operation | LLM error rate |
| `agent.step.count` | counter | agent, step type, tool | Agent step and tool call volume |
| `agent.error.count` | counter | agent, error type | Agent exception statistics |

## Agent Run Data Flow

```mermaid
flowchart TD
  U[User] --> FE[Frontend Chat]
  FE --> API[POST /agent/run]
  API --> HTTP[FastAPI HTTP span: hideable]
  API --> Bind[Bind AgentRunMetadata]
  Bind --> Mem[Resolve memory switch]
  Mem --> GS[generate_stream enable_memory=true/false]
  GS --> AR[agent_run async generator]
  AR --> Thread[agent_run_thread]
  Thread --> NX[NexentAgent / CoreAgent]
  NX --> A0[agent.run span: AGENT]
  A0 --> Step[agent.run.loop: CHAIN]
  Step --> LLM[Model.generate: LLM / generation]
  Step --> PY[python_interpreter: TOOL]
  PY --> Tool[Real local / MCP / langchain / builtin tool: TOOL]
  LLM --> Attr1[OpenInference + Nexent attrs]
  Tool --> Attr1
  Attr1 --> OTel[OpenTelemetry Tracer/Meter Provider]
  OTel --> Collector[OTLP Collector]
  Collector --> Phoenix[Phoenix]
  Collector --> Langfuse[Langfuse]
  Collector --> LangSmith[LangSmith]
  Collector --> Other[OTLP Backend]
```

Expected platform tree structure:

```text
agent.run                         agent
└─ agent.run.loop                  chain
   ├─ Model.generate               llm / generation
   ├─ python_interpreter           tool
   │  └─ RealTool                  tool
```

<!-- TODO(image): optionally add a real Phoenix or Langfuse screenshot of the agent.run hierarchy tree to compare with the text tree above; save as doc/docs/en/sdk/assets/agent-run-hierarchy.png -->

The FastAPI HTTP span can stay at the top for an API perspective, or be hidden from AI trace views via `MONITORING_FASTAPI_EXCLUDED_URLS=/agent/run`.

## Monitoring Page Structure (Planned)

> Note: the product currently integrates external observability platforms via OTLP and provides an ops-side monitoring dashboard (`frontend/app/[locale]/ops/dashboard/`). The diagram below depicts the target form of an in-product agent monitoring page built on the same OTel attributes; it is future work, not a shipped capability.

```mermaid
flowchart TB
  Page[Agent Monitoring Page] --> Filters[Filters: time / tenant / user / agent / session / model / status]
  Page --> KPIs[KPIs: success rate / P95 / TTFT / tokens/s / token cost / tool errors]
  Page --> TraceList[Trace list: agent / session / user / status / duration / tokens / model / last error]
  Page --> Detail[Trace detail]
  Detail --> Waterfall[Span waterfall: agent / chain / llm / tool]
  Detail --> Timeline[Agent timeline: preparation / memory / LLM / tools / final answer]
  Detail --> LLMPanel[LLM panel: prompt / output / token / TTFT / generation rate]
  Detail --> ToolPanel[Tool panel: tool name / input / output / duration / errors]
  Detail --> Session[Session and user context]
  Detail --> Raw[Raw OTel attributes and events]
  Detail --> Eval[Feedback, scores, and evaluation]
```

Platforms cannot be compared only on "can they receive traces". For agent scenarios the more important questions are whether they understand LLM/Agent semantics, support evaluation and feedback, fit local deployment, and can merge with existing enterprise APM. Comparison of platforms Nexent may integrate:

| Platform | Type | Deployment | Main integration | AI / Agent semantics | Metrics / Logs | Evaluation / feedback | Best for | Current Nexent adaptation |
|----------|------|------------|------------------|----------------------|----------------|-----------------------|----------|---------------------------|
| Phoenix | AI-native observability / experiment analysis | Cloud or self-hosted | OTLP, OpenInference, Phoenix SDK | Great OpenInference match for LLM, retriever, agent, tool semantics | Focus on traces and experiment analysis; generic infra monitoring is not core | eval, datasets, experiment analysis | Local trace debugging, RAG/LLM quality analysis, OpenInference validation | Writes OpenInference attributes; supports the local Phoenix stack and OTLP forwarding |
| Langfuse | LLMOps / prompt & trace platform | Cloud or self-hosted | OTLP, Langfuse SDK, API | Complete support for trace, observation, session, user, prompt, metadata | LLM-app dashboards; generic infra monitoring is not the focus | score, feedback, eval, prompt management | LLM apps needing prompt management, sessions, feedback, and cost loops | Supports the local Langfuse stack and OTLP forwarding; business spans write no `langfuse.*` attributes (except `langfuse.trace.name`) |
| LangSmith | LangChain / LangGraph ecosystem observability & evaluation | Cloud-first | LangSmith SDK, OTLP endpoint | Fits LangChain/LangGraph run, thread, feedback, evaluation ecosystems | App traces and evaluation focus; not a generic APM | Strong evaluation, datasets, feedback, regression testing | LangChain/LangGraph users or online evaluation loops | Supports Collector-injected `x-api-key` and `Langsmith-Project` trace forwarding |
| Grafana Tempo + Grafana | Generic trace backend / dashboards | Self-hosted or cloud | OTLP, Jaeger, Zipkin, commonly via Collector | No built-in LLM/Agent semantics; needs dashboards and attribute conventions | Grafana ecosystem combines Prometheus, Loki, Tempo | No native LLM evaluation; external systems needed | Private/local deployments with existing Grafana/Prometheus/Loki | Reachable via standard OTLP/Collector forwarding; no bundled local stack |
| Zipkin | Lightweight distributed tracing | Self-hosted | Zipkin API, usually via a Collector exporter | Understands generic traces/spans only, no LLM/Agent semantics | No metrics/logs platform | No evaluation | Minimal local trace queries, validating forwarding, low-cost debugging | Reachable via standard OTLP/Collector forwarding; no bundled local stack |
| Datadog LLM Observability | Full-stack APM + LLM observability | Cloud / Agent | Datadog SDK, Agent, OTel/OTLP | LLM app traces, prompt/completion, cost, quality, safety | Strong full-stack metrics/logs/traces/APM/infra | LLM evaluations, quality and safety monitoring | Datadog shops bringing AI apps into unified production monitoring | Reachable via standard OTLP/Collector or platform SDK; no bundled local stack |
| New Relic AI Monitoring | Full-stack APM + AI monitoring | Cloud / Agent | New Relic agent, OTel/OTLP | LLM app performance, errors, cost, model interactions | Full APM, infra, logs, browser/mobile ecosystem | AI monitoring and analysis; evaluation depth depends on the platform | New Relic shops focused on production and unified alerting | Reachable via standard OTLP/Collector or platform agent; no bundled local stack |
| Elastic Observability | Full-stack observability / search analytics | Cloud or self-hosted | Elastic APM agent, OTel/OTLP, EDOT | LLM observability and OTel semantics; merges AI traces with logs, metrics, search | Strong logs, metrics, traces, search analytics | Monitoring/analysis/dashboard focus; business evaluation loops need extra design | Elastic Stack users valuing log search, private deployment, unified search | Reachable via OTLP/Collector; no bundled local stack |
| Honeycomb | Event-driven observability / high-cardinality analysis | Cloud | OTLP, OpenTelemetry SDK, Events API / libhoney | High-cardinality trace/event analysis; AI semantics via attributes and OTel GenAI conventions | Strong trace/event and metric analysis; logs usually event-based | No complete LLMOps evaluation loop | High-dimensional slicing by tenant, user, agent, tool | Reachable via OTLP/Collector; no bundled local stack |
| Nexent in-product page | In-product business observability | Self-built | Reuses OTel attributes and business databases | Best understanding of tenant, session, agent config, permissions, versions, business actions | Needs self-built metrics, query, storage, alerting | Can deeply integrate with product feedback, scoring, evaluation | In-product closed loop, permission isolation, end-user or operator-facing monitoring | Currently integrates external platforms via OTLP; an in-product page can later be built on the same attributes |

Platforms fall into three groups:

- AI-native platforms answer "why did the agent answer this way, are prompt/tool/retrieval effective, how is quality evaluated" — for development debugging and LLMOps loops.
- Generic trace backends answer "is the chain complete, which step is slow, is deployment lightweight and private" — for local debugging and private infrastructure.
- Full-stack APM answers "is the production system healthy overall, how do AI services join unified enterprise monitoring, alerting, and audit" — for teams with existing enterprise monitoring.

A simplified selection matrix:

| Scenario | Preferred platforms | Why | Cost |
|----------|---------------------|-----|------|
| Local development, quick trace viewing | Phoenix, Langfuse, pure OTLP | Simple self-hosting; quickly validates span hierarchy, Collector forwarding, attributes | Limited support for quality evaluation, prompt management, business loops |
| RAG / Agent quality analysis | Phoenix, Langfuse, LangSmith | Better understanding of prompt, completion, retriever, tool, session, feedback, eval | Large semantic differences between platforms; keep OTel attributes migratable |
| Enterprise production monitoring | Datadog, New Relic, Elastic, Honeycomb | Merges with services, infrastructure, logs, metrics, alerting, permissions | AI semantics must be filled in via OTel GenAI/OpenInference/custom attributes |
| In-product user-facing monitoring | Nexent in-product page + external trace backend | Combines tenant, permissions, agent config, sessions, feedback, product actions | Requires self-built query, aggregation, permission isolation, visualization |

Nexent's strategy is therefore not to bind to one platform but to use OpenTelemetry/OTLP and compatible semantic attributes as the backbone: local forms default to Phoenix, Langfuse, LangSmith, and pure OTLP; online or enterprise environments can forward the same traces to LangSmith, Datadog, New Relic, Elastic, Honeycomb, or any other OTLP-compatible backend.

Recommended path:

1. Short term: OTLP integration with Phoenix/Langfuse/LangSmith for debugging and analysis.
2. Mid term: add trace deep-links, lightweight metric overviews, and exception aggregation to Nexent.
3. Long term: build an in-product monitoring page by tenant, session, and agent version, keeping OTLP dual-write capability.

## Resolved Design Risks

| Risk | Resolution |
|------|------------|
| High business-layer instrumentation coupling | Business entry only binds `AgentRunMetadata`; Agent/LLM/Tool semantic spans moved down into the SDK lifecycle |
| `/v1/traces` path re-joining | The SDK supports base and signal endpoints with automatic normalization |
| Collector headers incompatible across platforms | The Collector is debug-only by default; platform forwarding splits `Authorization`, `x-api-key`, and `x-langfuse-ingestion-version` configs |
| Phoenix shows endpoints but not agents | The SDK marks the top-level `agent.run` as AGENT and the inner `agent.run.loop` as CHAIN |
| Floods of `unknown POST /agent/run http ...` in Phoenix/Langfuse | FastAPI ASGI `receive/send` spans excluded by default; requests instrumentation off by default; `/agent/run` HTTP span hideable |
| Heavy Langfuse field coupling | No `langfuse.*` span attributes written (except `langfuse.trace.name` for trace-name propagation); OTLP forwarding and OpenInference semantics only |
| LLM span invisible or missing output | LLM spans named `{display_name or model_id}.generate` and write `output.value` |
| Missing tool spans | local/MCP/langchain/builtin tools wrapped uniformly in `NexentAgent.create_single_agent`, plus a `python_interpreter` span in `CoreAgent` |
| Unit tests missed the SDK lifecycle path | Added tests for AgentRunMetadata and Agent/chain, LLM/Tool context inheritance |

## Usage Suggestions

To see only the agent business chain:

```bash
MONITORING_FASTAPI_EXCLUDE_SPANS=receive,send
MONITORING_FASTAPI_EXCLUDED_URLS=/agent/run
MONITORING_INSTRUMENT_REQUESTS=false
```

To see both the API entry and the agent business chain:

```bash
MONITORING_FASTAPI_EXCLUDE_SPANS=receive,send
MONITORING_FASTAPI_EXCLUDED_URLS=
MONITORING_INSTRUMENT_REQUESTS=false
```

To investigate external HTTP dependencies:

```bash
MONITORING_INSTRUMENT_REQUESTS=true
```

## References

- OpenTelemetry Collector: https://opentelemetry.io/docs/collector/
- OpenTelemetry OTLP Specification: https://opentelemetry.io/docs/specs/otlp/
- OpenTelemetry GenAI Semantic Conventions: https://opentelemetry.io/docs/specs/semconv/gen-ai/
- OpenInference Semantic Conventions: https://arize-ai.github.io/openinference/spec/semantic_conventions.html
- LangSmith Trace with OpenTelemetry: https://docs.langchain.com/langsmith/trace-with-opentelemetry
- LangGraph Observability: https://docs.langchain.com/langgraph-platform/langsmith-observability
- LlamaIndex Observability: https://docs.llamaindex.ai/en/stable/module_guides/observability/
- LlamaIndex OpenTelemetry Integration: https://docs.llamaindex.ai/en/stable/api_reference/observability/otel/
- OpenAI Agents SDK Tracing: https://openai.github.io/openai-agents-python/tracing/
- Semantic Kernel Telemetry: https://learn.microsoft.com/en-us/semantic-kernel/concepts/enterprise-readiness/observability/telemetry-with-console
- CrewAI Tracing: https://docs.crewai.com/en/observability/tracing
- CrewAI OpenTelemetry Export: https://docs.crewai.com/en/enterprise/guides/capture_telemetry_logs
- CrewAI OpenLIT Integration: https://docs.crewai.com/en/observability/openlit
- AgentOps CrewAI Integration: https://docs.agentops.ai/v1/integrations/crewai
- AutoGen Agent Observability: https://microsoft.github.io/autogen/stable/user-guide/agentchat-user-guide/agent-observability.html
- AutoGen Tracing and Observability: https://microsoft.github.io/autogen/stable/user-guide/agentchat-user-guide/tracing.html
- Dify Monitoring Dashboard: https://docs.dify.ai/en/use-dify/monitor/analysis
- Dify Langfuse Integration: https://docs.dify.ai/en/use-dify/monitor/integrations/integrate-langfuse
- Dify LangSmith Integration: https://docs.dify.ai/en/use-dify/monitor/integrations/integrate-langsmith
- Dify Agent Node: https://docs.dify.ai/en/guides/workflow/node/agent
- smolagents Inspecting runs with OpenTelemetry: https://huggingface.co/docs/smolagents/en/tutorials/inspect_runs
- smolagents Phoenix tracing guide: https://huggingface.co/blog/smolagents-phoenix
- Vercel AI SDK Telemetry: https://ai-sdk.dev/docs/ai-sdk-core/telemetry
- Haystack Tracing: https://docs.haystack.deepset.ai/docs/tracing
- Phoenix Setup Tracing: https://arize.com/docs/phoenix/tracing/how-to-tracing/setup-tracing
- Phoenix Setup OTEL: https://arize.com/docs/phoenix/tracing/how-to-tracing/setup-tracing/setup-using-phoenix-otel
- Phoenix Authentication: https://arize.com/docs/phoenix/deployment/authentication
- Phoenix Self-Hosting: https://arize.com/docs/phoenix/self-hosting
- Phoenix Docker Deployment: https://arize.com/docs/phoenix/self-hosting/deployment-options/docker
- Langfuse OpenTelemetry: https://langfuse.com/integrations/native/opentelemetry
- Langfuse Self-Hosting: https://langfuse.com/self-hosting
- Langfuse Docker Compose: https://langfuse.com/self-hosting/local
- Langfuse Overview: https://langfuse.com/docs
- LangSmith OpenTelemetry: https://docs.langchain.com/langsmith/otel-gateway-trace-redaction
- Datadog LLM Observability: https://docs.datadoghq.com/llm_observability/
- New Relic AI Monitoring: https://docs.newrelic.com/docs/ai-monitoring/intro-to-ai-monitoring/
- Elastic OpenTelemetry: https://www.elastic.co/docs/solutions/observability/apm/opentelemetry/
- Elastic EDOT data streams: https://www.elastic.co/docs/reference/opentelemetry/data-streams
- Honeycomb Send Data: https://docs.honeycomb.io/send-data/
- Honeycomb for LLMs: https://docs.honeycomb.io/send-data/llm/
