# AgentOS service boundary

AgentOS lets Management and Runtime deploy independently while sharing a versioned, typed capability contract. The existing services host the client and server endpoints. The protocol carries serializable resource and model bindings, scoped inputs, run state, and events over signed HTTP/JSON and SSE. Runtime resolves authorized references and builds local SDK objects. Keep live SDK instances, local workspace paths, and execution credentials out of prepared run payloads.

- Define wire operations, payloads, client transport, signing and inbound checks in the standalone `backend/agentos/` package. Keep it free of host, SDK and storage imports. Use `web/agentos_client.py` and `backend/permission/identity/agentos.py` for host configuration. Import protocol types directly from the owning agentos module. Trace the app-specific caller through `backend/agentos/client.py` to the mounted Runtime endpoint, or trace a Runtime callback to its Management handler. The receiver verifies service identity and checks the user, tenant, run, and resource scope before executing the operation.
- Gateway sends public Agent runs to Runtime. Trace ordinary chat via `backend/runtime/api/agent/conversation.py`, `runtime/agentos/conversation/ingress.py` and `runtime/agentos/conversation/projection.py`. Management-initiated runs use the signed AgentOS API. Management owns product configuration and formal evaluation orchestration. Use signed callbacks for Management-owned capabilities such as knowledge authorization.
- Keep all model administration local to Management, including credential handling, discovery, tenant cleanup, probes and metadata lookup. Use signed Model.invoke for cross-service inference. Never import the peer service or use a shared repository to bypass the API.
- For persistent runs, preserve the submission key and run ID across retries. Preserve the operation contracts for admission, terminal state, stop, and cursor replay, and keep message projection idempotent. Keep replay of existing events distinct from execution or product actions that start another run. Use [Thread lifecycle](thread-lifecycle.md) for request-owned stream cleanup.
- Use the shared AgentOS interface guide (`nexent/agentos-storageos-architecture/agentos-api-guide.md`) for implemented operations, identity, and errors. It points to the `four-service-runtime-decoupling` SPEC for architecture intent. Confirm an operation exists in the current code before using a planned capability.

## Data access during execution

Runtime uses read-only query functions in `infrastructure.rdb` to retrieve models, slots, Agent versions, subagent bindings, and knowledge base references from existing tables.

Only Management can edit drafts. For each new draft operation, declare its parameters in `agentos.ingress.creator` and use a signed callback to verify that the run is authorized to perform the operation. Never write drafts directly in Runtime or fall back to local writes if the callback fails.

In fixed-replica mode, distinguish between ordinary runs, new Creator runs, and legacy Creator runs when stopping runs or reclaiming leases. For rollout instructions, see the shared guide at `nexent/agentos-storageos-architecture/agentos-api-guide.md`.
