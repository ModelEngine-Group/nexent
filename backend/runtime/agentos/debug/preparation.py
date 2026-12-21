# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compile debug snapshots and bind temporary Workbench grants in Runtime."""

from dataclasses import dataclass
from uuid import uuid4

from anyio import CancelScope
from contracts.agent.requests import AgentRequest, WorkbenchSessionConfig
from agentos.protocol import (
    MAX_REQUEST_BYTES,
    AgentRunSpec,
    CompatibilityConversationRun,
    DebugConversationIngress,
    PreparedEphemeralRun,
    WorkbenchDebugSkillLookup,
    WorkbenchSkillMounts,
)
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.conversation.messages import format_annotations_for_llm
from contracts.errors.exceptions import (
    RunModelControlsError,
    SnapshotCompilationError,
    UnknownMCPArgumentOverrideError,
    WorkbenchError,
)
from contracts.knowledge.scope import ResolvedKnowledgeScope
from fastapi import HTTPException
from nexent.core.concurrency import run_blocking
from nexent.core.model_service.profiles.parameter_schema import ParameterValidationError
from nexent.core.model_service.profiles.protocol_parameters import (
    OUTLET_TOKEN_LIMIT_KEYS,
)
from nexent.core.model_service.profiles.runtime_parameters import (
    merge_runtime_parameters,
)
from nexent.core.model_service.registry import model_service_references
from redis.exceptions import RedisError
from runtime.agentos.conversation.preparation import _metadata
from runtime.agentos.prepared.persisted_agent import (
    InteractiveAgentOptions,
    compile_native_conversation_snapshot,
    compile_workbench_snapshot,
    resolve_native_conversation_knowledge,
)

from nexent.core.agents.prompt.context_inputs import prepend_current_time
from permission.authorization.agent_debug import authorize_debug_version
from runtime.agentos.prepared.knowledge_tree import resolve_runtime_workbench_knowledge
from contracts.model.selection import validate_selected_record
from web.server.agentos_events import debug_preparation_events
from web.server.agent_attachment_input import build_evaluation_input
from agentos.identity import ServicePrincipal
from infrastructure.rdb.execution_models import (
    get_model_by_model_id,
    get_resolved_model_record,
)
from infrastructure.redis.workbench_debug_grant import (
    WorkbenchDebugGrantUnavailable,
    open_workbench_debug_grant,
)
from permission.authorization.workbench_plan import read_shared_workbench_records, resolve_runtime_workbench_plan


@dataclass(frozen=True)
class DebugSnapshot:
    payload: PreparedEphemeralRun
    knowledge: ResolvedKnowledgeScope | None
    workbench: WorkbenchSessionConfig | None


def _validate_debug_preferences(request: AgentRequest, actor: ServicePrincipal, overrides: dict) -> None:
    for key, values in request.model_parameter_preferences.items():
        if not key.isascii() or not key.isdecimal() or str(int(key)) != key or int(key) <= 0:
            raise RunModelControlsError("model_controls_invalid")
        model_id = int(key)
        validate_selected_record(get_model_by_model_id(model_id, actor.tenant_id))
        profile = get_resolved_model_record(
            model_id, actor.tenant_id, registered_references=model_service_references(),
        )
        if profile is None or profile.identity.model_type != "llm" or values.keys() & OUTLET_TOKEN_LIMIT_KEYS:
            raise RunModelControlsError("model_controls_invalid")
        try:
            merge_runtime_parameters(profile, overrides.get(key, {}), values)
        except ParameterValidationError as exc:
            raise RunModelControlsError("model_controls_invalid") from exc


def compile_debug_snapshot(request: AgentRequest, payload: CompatibilityConversationRun, actor: ServicePrincipal) -> DebugSnapshot:
    workbench = request.workbench if request.entrypoint == "workbench" else None
    if workbench is None and (request.entrypoint is not None or not request.agent_id):
        raise HTTPException(status_code=422, detail="Agent resources could not be prepared for AgentOS")
    knowledge = None
    plan = None
    if workbench is None:
        version = request.version_no if request.version_no is not None else 0
        agent = authorize_debug_version(request.agent_id, version, actor.user_id, actor.tenant_id)
        if request.knowledge_scope is not None:
            knowledge = resolve_native_conversation_knowledge(
                request.knowledge_scope, request.agent_id, version, actor, tool_params=request.tool_params,
            )
    else:
        workbench, plan = resolve_runtime_workbench_plan(workbench, actor, is_debug=True)
        root = plan.root.identity
        agent = plan.root.published_snapshot
        if workbench.knowledge_scope is not None:
            records = read_shared_workbench_records(plan, actor.tenant_id)
            knowledge = resolve_runtime_workbench_knowledge(
                workbench.knowledge_scope, root.agent_id, root.version_no, tenant_id=actor.tenant_id,
                user_id=actor.user_id, request_tool_params=request.tool_params,
                **({"runtime_records": records} if records is not None else {}),
            )
    metadata, _ = _metadata(request, {}, policy=agent)
    _validate_debug_preferences(request, actor, (agent.get("model_params_override") or {}) if plan is None else {})
    query = prepend_current_time(
        format_annotations_for_llm(request.query, request.annotations), payload.timezone, language=payload.language,
    )
    run_input = build_evaluation_input(query, request.minio_files, request.history, actor.user_id, actor.tenant_id)
    if query != request.query:
        run_input = run_input.model_copy(update={"user_query": request.query})
    options = {
        "model_id": request.model_id, "tool_params": request.tool_params, "language": payload.language,
        "knowledge": knowledge, "model_parameter_preferences": request.model_parameter_preferences, "debug": True,
        "interactive": InteractiveAgentOptions(
            enable_planning=bool(request.enable_plan), context_policy=request.context_policy,
            requested_output_tokens=request.requested_output_tokens,
        ),
    }
    if plan is None:
        compiled = compile_native_conversation_snapshot(
            request.agent_id, version, None, run_input, actor, authorized_agent=agent, **options,
        )
    else:
        compiled = compile_workbench_snapshot(
            workbench, None, run_input, actor, plan=plan, deny_unavailable_knowledge=False, **options,
        )
    snapshot = PreparedEphemeralRun(
        **compiled.model_dump(include=set(AgentRunSpec.model_fields)), run_id=uuid4().hex,
        runtime_metadata=metadata, debug=True, workbench_debug=True if plan is not None else None,
        native_knowledge=True if plan is None and knowledge is not None else None,
    )
    return DebugSnapshot(snapshot, knowledge[0] if knowledge is not None else None, workbench)


async def prepare_debug_conversation(payload: CompatibilityConversationRun, actor: ServicePrincipal) -> DebugConversationIngress:
    request = AgentRequest.model_validate(payload.request)
    if len(payload.model_dump_json().encode()) > MAX_REQUEST_BYTES:
        raise HTTPException(status_code=413, detail={"code": "AGENTOS_REQUEST_TOO_LARGE"})
    if (not request.is_debug or payload.resume or payload.idempotency_key is not None
            or payload.claimed_run_id is not None or payload.invocation is not None or payload.user_message != "new"):
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"})
    if request.entrypoint == "workbench" and not ENABLE_AGENT_WORKBENCH:
        raise HTTPException(status_code=404, detail={"code": "WORKBENCH_DISABLED"})
    try:
        prepared = await run_blocking(
            "runtime-debug-snapshot", compile_debug_snapshot, request, payload, actor, lane="control-io", owner="runtime",
        )
    except RunModelControlsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_detail()) from exc
    except WorkbenchError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from exc
    except SnapshotCompilationError as exc:
        if isinstance(exc.__cause__, UnknownMCPArgumentOverrideError):
            raise HTTPException(status_code=400, detail=str(exc.__cause__)) from exc
        raise HTTPException(status_code=422, detail="Agent resources could not be prepared for AgentOS") from exc
    snapshot = prepared.payload
    events = debug_preparation_events(prepared)
    grant = None
    if prepared.workbench is not None and snapshot.resource.workbench_skill_refs:
        grant = WorkbenchDebugSkillLookup(
            run_id=snapshot.run_id, agent_id=snapshot.resource.agent_id, agent_version=snapshot.resource.version_no,
        )
        mounts = WorkbenchSkillMounts(mounts=[mount.model_dump(mode="json") for mount in prepared.workbench.skill_mounts])
        try:
            with CancelScope(shield=True):
                await run_blocking(
                    "open-workbench-debug-grant", open_workbench_debug_grant, grant, actor, mounts,
                    lane="control-io", owner="runtime",
                )
        except (RedisError, WorkbenchDebugGrantUnavailable) as exc:
            raise HTTPException(status_code=503, detail={"code": "AGENTOS_WORKBENCH_SCOPE_UNAVAILABLE"}) from exc
    return DebugConversationIngress(
        snapshot=snapshot, opening_events=events, grant=grant,
        preserve_image_grant=any(
            binding.tool_id == "ind_aidp_search" and binding.version == "4" for binding in snapshot.resource.tools
        ),
    )
