# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Stage a public conversation using Runtime-owned snapshots and admission."""

from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from uuid import uuid4

from contracts.agent.requests import AgentRequest, WorkbenchSessionConfig
from agentos.protocol import (
    MAX_REQUEST_BYTES,
    AgentRunReference,
    CompatibilityStop,
    PreparedAgentRun,
    PreparedTokenOrigin,
    PreparedConversationIngress,
    PreparedConversationScope,
)
from contracts.constants.constants import DEFAULT_EN_TITLE, DEFAULT_ZH_TITLE
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.conversation.messages import MessageSource, format_annotations_for_llm
from contracts.errors.codes import ErrorCode
from agentos.errors import RuntimeMetadataValidationCode
from contracts.errors.exceptions import (
    AgentNotFoundError,
    AppException,
    ForbiddenError,
    ModelNotConfiguredError,
    RunModelControlsError,
    RuntimeMetadataVersionConflict,
    SnapshotCompilationError,
    UnknownMCPArgumentOverrideError,
    ValidationError,
    WorkbenchConfigVersionConflict,
    WorkbenchError,
)
from agentos.errors import RuntimeMetadataValidationError
from contracts.knowledge.scope import (
    ConversationKnowledgeScopeRequest,
    ResolvedKnowledgeScope,
)
from agentos.runtime_metadata import (
    strip_reserved_runtime_metadata_fields,
    validate_runtime_metadata,
)
from fastapi import HTTPException
from pydantic import PrivateAttr
from nexent.core.concurrency import run_blocking
from nexent.core.model_service.profiles.outlet_storage import ProfileStorageError
from nexent.core.model_service.profiles.parameter_schema import ParameterValidationError
from nexent.core.model_service.profiles.protocol_parameters import OUTLET_TOKEN_LIMIT_KEYS
from nexent.core.model_service.profiles.runtime_parameters import merge_conversation_parameters, merge_runtime_parameters
from nexent.core.model_service.registry import model_service_references
from runtime.agentos.automation.models import classify_reply
from runtime.agentos.memory.preparation import prepare_snapshot_memory
from runtime.agentos.prepared.persisted_agent import (
    InteractiveAgentOptions,
    compile_native_conversation_snapshot,
    compile_workbench_snapshot,
    resolve_native_conversation_knowledge,
)
from runtime.agentos.lifecycle.commands import find_active
from starlette.responses import Response

from web.server.conversation_submission import submit_conversation
from nexent.core.agents.prompt.context_inputs import prepend_current_time
from nexent.core.agents.prompt.user_context import strip_current_time_prefix
from runtime.agentos.prepared.knowledge_tree import resolve_root_version, resolve_runtime_workbench_knowledge
from contracts.model.selection import validate_selected_record
from web.server.agentos_events import knowledge_scope_event_content
from web.server.agent_attachment_input import (
    build_evaluation_input,
    export_conversation_history,
)
from nexent.core.agents.orchestration.builtin_tools import AUTOMATION_PROPOSAL_TOOL
from tools.automation.chat_confirmation import route_chat_confirmation
from web.server.mcp_snapshot_headers import prepare_bound_mcp_header_metadata
from runtime.execution.monitoring_catalog import prepare_runtime_monitoring_catalog
from infrastructure.rdb import conversation_staging as store
from infrastructure.workbench_credentials import (
    conversation_mount_scope, open_workbench_config, prepare_workbench_config_input, public_workbench_config,
)
from infrastructure.rdb.agent_admission import (
    AdmissionScopeError,
    conversation_claim_scope,
    set_conversation_admission,
)
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from infrastructure.rdb.conversation_admission_state import (
    PreparedTurnConflict,
    previous_automation_invitation,
    read_pending_turn,
    read_retry_user_turn,
)
from infrastructure.rdb.conversation_history import (
    read_historical_context,
    read_northbound_input_history,
)
from infrastructure.rdb.execution_models import get_model_by_model_id, get_resolved_model_record
from permission.authorization.workbench_plan import (
    ResolvedSkillMount, read_shared_workbench_records, resolve_runtime_workbench_plan,
)
from tools.skill.versions import capture_cached_skill_files


async def _io(name, fn, *args, **kwargs):
    return await run_blocking(name, fn, *args, lane="control-io", owner="runtime", **kwargs)


def _not_owned():
    return HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"})


def _active_conflict():
    return HTTPException(
        status_code=409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"}, headers={"X-Stream-Status": "conflict"},
    )


# First-turn failures are delivered after the HTTP response has started.
# Only public categories may cross the receipt and SSE boundaries.
_FIRST_TURN_ERROR_CODES = {
    "model_capacity_not_configured", "model_not_available", "model_unavailable",
    "model_controls_invalid", "model_type_invalid", "RUNTIME_SKILL_FORBIDDEN",
    "RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE", "WORKBENCH_CONFIG_VERSION_CONFLICT",
    "WORKBENCH_KNOWLEDGE_UNAVAILABLE", "CHAT_METADATA_VERSION_CONFLICT",
}


def first_turn_error_code(exc) -> str | None:
    if isinstance(exc, RuntimeMetadataVersionConflict) or (
        isinstance(exc, AppException) and exc.error_code == ErrorCode.CHAT_METADATA_VERSION_CONFLICT
    ):
        return "CHAT_METADATA_VERSION_CONFLICT"
    if isinstance(exc, WorkbenchConfigVersionConflict):
        return "WORKBENCH_CONFIG_VERSION_CONFLICT"
    if isinstance(exc, HTTPException) and isinstance(exc.detail, dict):
        code = exc.detail.get("code")
    elif isinstance(exc, WorkbenchError):
        code = exc.code
    else:
        return None
    return code if isinstance(code, str) and code in _FIRST_TURN_ERROR_CODES else None


def _preparation_error(exc):
    if isinstance(exc, ModelNotConfiguredError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, (AdmissionScopeError, ForbiddenError)):
        return _not_owned()
    if isinstance(exc, PreparedTurnConflict):
        return _active_conflict()
    if isinstance(exc, RuntimeMetadataVersionConflict):
        return AppException(ErrorCode.CHAT_METADATA_VERSION_CONFLICT, details={"current_version": exc.current_version})
    if isinstance(exc, WorkbenchConfigVersionConflict):
        return HTTPException(
            status_code=409, detail={"code": "WORKBENCH_CONFIG_VERSION_CONFLICT", "current_version": exc.current_version},
        )
    if isinstance(exc, WorkbenchError):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code})
    if isinstance(exc, RunModelControlsError):
        return HTTPException(status_code=exc.status_code, detail=exc.to_detail())
    if isinstance(exc, SnapshotCompilationError):
        if isinstance(exc.__cause__, UnknownMCPArgumentOverrideError):
            return HTTPException(status_code=400, detail=str(exc.__cause__))
        return HTTPException(status_code=422, detail="Agent resources could not be prepared for AgentOS")
    if isinstance(exc, ValidationError):
        return HTTPException(status_code=422, detail=str(exc))
    return None


def _metadata(request, conversation, *, policy, northbound=False):
    version = conversation.get("runtime_metadata_version") or 0
    if request.metadata is None:
        return strip_reserved_runtime_metadata_fields(conversation.get("runtime_metadata")), version
    if conversation and request.expected_metadata_version not in (None, version):
        raise RuntimeMetadataVersionConflict(version)
    try:
        validate_runtime_metadata(request.metadata)
    except RuntimeMetadataValidationError as exc:
        code = (ErrorCode.CHAT_METADATA_TOO_LARGE if exc.code == RuntimeMetadataValidationCode.METADATA_TOO_LARGE
                else ErrorCode.CHAT_METADATA_INVALID)
        raise AppException(code, details={"reason": exc.code.value}) from exc
    if not northbound and not policy.get("allow_chat_metadata", False):
        raise AppException(ErrorCode.CHAT_METADATA_NOT_ALLOWED)
    return strip_reserved_runtime_metadata_fields(request.metadata), version + 1


@dataclass(frozen=True)
class ConversationSnapshot:
    snapshot: PreparedAgentRun
    knowledge: ResolvedKnowledgeScope | None
    workbench: WorkbenchSessionConfig | None
    previous_workbench_version: int
    workbench_skills: tuple[ResolvedSkillMount, ...] = ()


class _LocalPreparedConversationIngress(PreparedConversationIngress):
    """Carry the captured Skill files only within the owning Runtime process."""

    _workbench_skills: tuple[ResolvedSkillMount, ...] = PrivateAttr(default=())


def _validate_explicit_preferences(preferences, tenant_id, *, agent=None):
    allowed = (agent or {}).get("model_ids") or []
    overrides = (agent or {}).get("model_params_override") or {}
    references = model_service_references()
    for key, values in preferences.items():
        if not key.isascii() or not key.isdecimal() or len(key) > 19 or key.startswith("0") or int(key) > 2**63 - 1:
            raise RunModelControlsError("model_controls_invalid")
        outlet_id = int(key)
        if allowed and outlet_id not in allowed:
            raise ModelNotConfiguredError()
        validate_selected_record(get_model_by_model_id(outlet_id, tenant_id))
        profile = get_resolved_model_record(outlet_id, tenant_id, registered_references=references)
        if profile is None or profile.identity.model_type != "llm" or values.keys() & OUTLET_TOKEN_LIMIT_KEYS:
            raise RunModelControlsError("model_controls_invalid")
        try:
            if entry := overrides.get(key):
                merge_runtime_parameters(profile, entry, values)
            else:
                merge_conversation_parameters(profile, values)
        except ParameterValidationError as error:
            raise RunModelControlsError("model_controls_invalid") from error


def initial_model_preferences(request, tenant_id, version):
    """Only persist verified choices before preparation. Leave execution errors to the worker."""
    selected, preferences = request.model_id, request.model_parameter_preferences
    if selected is None and not preferences:
        return None, {}
    try:
        agent = None if request.entrypoint == "workbench" else search_agent_info_by_agent_id(
            request.agent_id, tenant_id, version,
        )
        # Explicit parameters already validate their model and the Agent allowlist.
        if selected is not None and str(selected) not in preferences:
            allowed = (agent or {}).get("model_ids") or []
            if allowed and selected not in allowed:
                return None, {}
            validate_selected_record(get_model_by_model_id(selected, tenant_id))
        if preferences:
            _validate_explicit_preferences(preferences, tenant_id, agent=agent)
    except (AgentNotFoundError, ForbiddenError, ProfileStorageError, RunModelControlsError):
        return None, {}
    return selected, preferences


def _compile_turn(payload, request, reference, actor, *, conversation, boundary, confirmation, northbound=False, saved_user=None, now=None):
    user, tenant = actor.user_id, actor.tenant_id
    model_id = request.model_id if request.model_id is not None else conversation.get("selected_model_id")
    preferences = request.model_parameter_preferences or conversation.get("model_parameter_preferences")
    history = None
    input_history = request.history
    if conversation:
        history_boundary = {"before_message_index": boundary} if saved_user is None else {}
        saved = read_historical_context(
            reference.conversation_id, saved_user.message_id if saved_user else None, user, tenant, **history_boundary,
        )
        if saved is None:
            raise ForbiddenError("Conversation history boundary is not accessible")
        history = export_conversation_history(saved, user, tenant)
        if northbound:
            input_history = read_northbound_input_history(reference.conversation_id, boundary, user, tenant)
            if input_history is None:
                raise ForbiddenError("Conversation history boundary is not accessible")
    workbench = plan = knowledge = None
    old_workbench_version = conversation.get("workbench_config_version") or 0
    workbench_changed = False
    if request.entrypoint == "workbench":
        current = conversation.get("workbench_config")
        if conversation and request.expected_workbench_config_version != old_workbench_version:
            raise WorkbenchConfigVersionConflict(old_workbench_version, public_workbench_config(current))
        credential_scope = conversation_mount_scope(user, reference.conversation_id)
        supplied = WorkbenchSessionConfig.model_validate(prepare_workbench_config_input(
            request.workbench.model_dump(mode="json") if request.workbench is not None else None,
            current, credential_scope,
        ))
        workbench, plan = resolve_runtime_workbench_plan(supplied, actor, capture_files=capture_cached_skill_files)
        workbench_changed = workbench.model_dump(mode="json") != open_workbench_config(current, credential_scope)
        root = plan.root.identity
        policy = plan.root.published_snapshot
        if workbench.knowledge_scope is not None:
            records = read_shared_workbench_records(plan, tenant)
            knowledge = resolve_runtime_workbench_knowledge(
                workbench.knowledge_scope, root.agent_id, root.version_no,
                tenant_id=tenant, user_id=user, request_tool_params=request.tool_params,
                **({"runtime_records": records} if records is not None else {}),
            )
    else:
        version = resolve_root_version(request.agent_id, tenant, request.version_no, is_debug=False)
        policy = search_agent_info_by_agent_id(
            request.agent_id, tenant, request.version_no or 0,
        ) if request.metadata is not None and not northbound else {}
        selection = request.knowledge_scope
        if selection is None and isinstance(conversation.get("knowledge_scope"), dict):
            selection = ConversationKnowledgeScopeRequest.model_validate(conversation["knowledge_scope"])
        if selection is not None:
            knowledge = resolve_native_conversation_knowledge(
                selection, request.agent_id, version, actor, tool_params=request.tool_params,
            )
            if conversation and request.knowledge_scope is not None:
                denied = sorted({item["source"] for item in knowledge[0].warnings
                                 if item["code"] == "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE"})
                if denied:
                    raise ValidationError(f"Some selected knowledge bases are unavailable or inaccessible: {', '.join(denied)}.")
    if request.model_parameter_preferences:
        agent = None if workbench is not None else search_agent_info_by_agent_id(request.agent_id, tenant, version)
        _validate_explicit_preferences(request.model_parameter_preferences, tenant, agent=agent)
    metadata, metadata_version = _metadata(request, conversation, policy=policy, northbound=northbound)
    scope = PreparedConversationScope(
        **reference.model_dump(), automation_proposal_only=True if confirmation or request.entrypoint == "automation" else None,
        historical_context=history, runtime_metadata=metadata, runtime_metadata_version=metadata_version,
        token_origin=PreparedTokenOrigin(source="api_key" if northbound else "interactive"),
        workbench_config_version=old_workbench_version + int(workbench_changed) if workbench is not None else None,
    )
    user_query = strip_current_time_prefix(request.query) if request.retry_user_message_id is not None else request.query
    query = prepend_current_time(
        format_annotations_for_llm(user_query, request.annotations), now.tzinfo if now else None,
        language=payload.language, now=now,
    )
    try:
        resolved_input = build_evaluation_input(query, request.minio_files, input_history, user, tenant)
    except PermissionError as exc:
        raise HTTPException(403, detail={"code": "AGENTOS_ATTACHMENT_FORBIDDEN"}) from exc
    if query != request.query:
        resolved_input = resolved_input.model_copy(update={"user_query": user_query})
    options = {
        "model_id": model_id, "tool_params": request.tool_params, "model_parameter_preferences": preferences,
        "language": payload.language, "knowledge": knowledge, "local_skill_versions": True,
        "interactive": InteractiveAgentOptions(
            enable_planning=bool(request.enable_plan), enable_automation_proposal=request.enable_automation_tool and bool(query),
            requested_output_tokens=request.requested_output_tokens, context_policy=request.context_policy,
        ),
    }
    if workbench is None:
        snapshot = compile_native_conversation_snapshot(
            request.agent_id, version, scope, resolved_input, actor,
            northbound_run=northbound, **options,
        )
    else:
        snapshot = compile_workbench_snapshot(
            workbench, scope, resolved_input, actor, plan=plan, deny_unavailable_knowledge=False, **options,
        )
    if resolved_input.attachment_refs:
        from runtime.agentos import shell_files, shell_session

        if shell_session.grant_for(snapshot, actor):
            from infrastructure.object_storage.client import minio_client

            try:
                shell_files.plan_inputs(
                    snapshot, actor, minio_client, creating=request.conversation_id is None, preflight=True,
                )
            except PermissionError as exc:
                raise HTTPException(403, detail={"code": "AGENTOS_ATTACHMENT_FORBIDDEN"}) from exc
    catalog = prepare_runtime_monitoring_catalog(tenant)
    if catalog is not None:
        snapshot = snapshot.model_copy(update={"monitoring_mcp_servers": catalog})
    if northbound and request.metadata is not None:
        headers = prepare_bound_mcp_header_metadata(request.metadata, snapshot.resource, tenant)
        if headers is not None:
            snapshot = snapshot.model_copy(update={"mcp_header_metadata": headers})
    return ConversationSnapshot(
        snapshot, knowledge[0] if knowledge else None, workbench, old_workbench_version,
        workbench_skills=plan.root_skills if plan is not None else (),
    )


async def _stage_claimed(payload, request, actor, *, northbound=False, first_job=None):
    user, tenant = actor.user_id, actor.tenant_id
    scope = conversation_claim_scope(user, tenant, payload.idempotency_key, northbound=northbound)
    try:
        saved_user = first_job.source if first_job is not None else None
        created = request.conversation_id is None
        if created and request.clarification_response is not None:
            raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Clarification requires an existing conversation")
        if created:
            conversation_id = (
                first_job.reference.conversation_id if first_job is not None
                else await _io("prepared-turn-sequence", store.allocate_conversation_id)
            )
            conversation, boundary = {}, 0
        else:
            conversation_id = request.conversation_id
            conversation = await _io("prepared-turn-conversation", store.read_conversation_preparation_state, conversation_id, user, tenant)
            if conversation is None:
                raise _not_owned()
            if isinstance(conversation.get("workbench_config"), dict) != (request.entrypoint == "workbench"):
                raise HTTPException(status_code=403, detail="Conversation belongs to a different chat entrypoint")
            if request.retry_user_message_id is None:
                boundary = await _io("prepared-turn-boundary", store.next_message_index, conversation_id, user, tenant)
            else:
                saved_user = await _io(
                    "prepared-turn-retry-source", read_retry_user_turn, conversation_id, user, tenant,
                    request.retry_user_message_id, request.retry_message_index,
                    strip_current_time_prefix(request.query), request.minio_files,
                )
                boundary = saved_user.message_index
        reference = AgentRunReference(conversation_id=conversation_id, run_id=payload.claimed_run_id)
        confirmation = None
        if (
            not created and request.enable_automation_tool and not request.minio_files
            and not request.annotations and request.clarification_response is None
            and (saved_user is None or saved_user.message_source == MessageSource.CHAT)
        ):
            async def previous(conversation_id, tenant_id, user_id, index):
                if index > 0:
                    return await _io("automation-previous-invitation", previous_automation_invitation,
                                     conversation_id, tenant_id, user_id, index)
                return None

            confirmation = await route_chat_confirmation(
                request.query, conversation_id, tenant, user, boundary,
                request.model_id or conversation.get("selected_model_id"), previous_invitation=previous, classify_reply=classify_reply,
            )
        turn_time = None
        if request.retry_user_message_id is not None and saved_user is not None:
            turn_time = saved_user.memory_turn_time
        else:
            try:
                zone = ZoneInfo(payload.timezone) if payload.timezone else timezone.utc
            except (ValueError, ZoneInfoNotFoundError):
                zone = timezone.utc
            turn_time = datetime.now(zone).replace(microsecond=0)
        prepared = await _io(
            "prepared-turn-snapshot", _compile_turn, payload, request, reference, actor,
            conversation=conversation, boundary=boundary, confirmation=confirmation, northbound=northbound, now=turn_time,
            **({"saved_user": saved_user} if saved_user is not None else {}),
        )
        snapshot = prepared.snapshot
        if not snapshot.automation_proposal_only:
            snapshot = await prepare_snapshot_memory(snapshot, actor, new_conversation=created)
        if not created and (await find_active(CompatibilityStop(conversation_id=conversation_id), actor)).run_id is not None:
            raise _active_conflict()
        user_turn, opening_events = _turn_record(request, prepared, snapshot, conversation, confirmation)
        if turn_time is not None:
            user_turn["memory_turn_time"] = turn_time.isoformat(timespec="seconds")
        if payload.metrics_started_ns is not None:
            user_turn["metrics_started_ns"] = payload.metrics_started_ns
        initial_title = (DEFAULT_EN_TITLE if payload.language == "en" else DEFAULT_ZH_TITLE) if created else None
        if northbound and created:
            initial_title = "New Conversation"
        await _io(
            "prepared-turn-stage", store.stage_turn, scope, reference, user, tenant, boundary, user_turn,
            initial_title=initial_title, selected_model_id=None if northbound else request.model_id,
            model_parameter_preferences=request.model_parameter_preferences,
            **({"saved_user": saved_user, "retry_user": first_job is None} if saved_user is not None else {}),
            **({"first_lease": first_job.lease, "first_opening_events": opening_events} if first_job is not None else {}),
        )
        staged = _LocalPreparedConversationIngress(
            snapshot=snapshot, created=created, opening_events=opening_events, workbench_version=snapshot.workbench_config_version,
            source_user_message_id=saved_user.message_id if saved_user else None,
            source_user_message_index=saved_user.message_index if saved_user else None,
        )
        staged._workbench_skills = prepared.workbench_skills
        return staged
    except Exception as exc:
        if first_job is None:
            await _io(
                "prepared-turn-reject-claim", set_conversation_admission, scope, payload.claimed_run_id, user, tenant,
                conversation_id=None, journal_available=False,
            )
        error = _preparation_error(exc)
        if error is not None:
            raise error from exc
        raise


def _turn_record(request, prepared, snapshot, conversation, confirmation):
    automation = None
    if request.enable_automation_tool and any(tool.tool_id == AUTOMATION_PROPOSAL_TOOL for tool in snapshot.resource.tools):
        params = prepared.knowledge.tool_params if prepared.knowledge is not None else request.tool_params
        automation = {
            "agent_id": snapshot.resource.agent_id, "agent_version_no": snapshot.resource.version_no,
            "model_id": snapshot.models.llm.model_id if prepared.workbench else request.model_id,
            "tool_params": params.model_dump(mode="json") if params else None, "has_attachments": bool(request.minio_files),
        }
        if confirmation is not None:
            automation.update(confirm_from_chat=True, confirmation_action=confirmation.action,
                              confirmation_proposal_id=confirmation.proposal_id)
    if (request.entrypoint == "automation" or confirmation) and automation is None:
        raise HTTPException(status_code=422, detail={"code": "AUTOMATION_PROPOSAL_UNAVAILABLE"})
    data = {
        "query": strip_current_time_prefix(request.query), "minio_files": request.minio_files,
        "chat_mode": "planning" if request.enable_plan else "execution",
        "agent_id": snapshot.resource.agent_id, "automation": automation,
    }
    if request.edited_from_message_id is not None:
        data["edited_from_message_id"] = request.edited_from_message_id
    if request.annotations is not None:
        data["annotations"] = [item.model_dump(mode="json") for item in request.annotations]
    if snapshot.memory_enabled:
        data["memory_agent_id"] = snapshot.resource.agent_id
    if request.clarification_response is not None:
        data["clarification_response"] = request.clarification_response.model_dump(mode="json")
    if request.metadata is not None:
        data["metadata_update"] = {"expected_version": snapshot.runtime_metadata_version - 1, "value": snapshot.runtime_metadata}
    events = []
    if prepared.workbench is not None:
        config = prepared.workbench.model_dump(mode="json")
        data["workbench_update"] = {
            "config": config, "expected_version": prepared.previous_workbench_version, "version": snapshot.workbench_config_version,
        }
        if snapshot.resource.workbench_skill_refs:
            data["workbench_skill_root"] = {
                "agent_id": snapshot.resource.agent_id, "version_no": snapshot.resource.version_no,
            }
        events.append({"type": "workbench_config_resolved", "content": {
            "config_version": snapshot.workbench_config_version, "schema_version": config["schema_version"],
            "mode": config["mode"], "agent_mounts": config["agent_mounts"],
        }})
    else:
        previous = conversation.get("knowledge_scope")
        data["knowledge_update"] = {
            "expected": previous,
            "value": prepared.knowledge.desired_scope if request.knowledge_scope is not None and prepared.knowledge else previous,
        }
    if prepared.knowledge is not None:
        events.append({"type": "knowledge_scope_resolved", "content": knowledge_scope_event_content(prepared.knowledge)})
    return data, events


async def prepare_conversation(payload, actor) -> PreparedConversationIngress | Response:
    request = AgentRequest.model_validate(payload.request)
    if len(payload.model_dump_json().encode()) > MAX_REQUEST_BYTES:
        raise HTTPException(status_code=413, detail={"code": "AGENTOS_REQUEST_TOO_LARGE"})
    if (payload.resume or request.is_debug or payload.claimed_run_id is not None
            or payload.invocation is not None or payload.user_message != "new"):
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"})
    if (request.entrypoint != "workbench" and not request.agent_id) or (
        request.conversation_id is not None and request.conversation_id <= 0
    ):
        if request.conversation_id and request.conversation_id > 0:
            try:
                if await _io("prepared-turn-pending", read_pending_turn, request.conversation_id, actor.user_id, actor.tenant_id):
                    raise _active_conflict()
            except AdmissionScopeError:
                pass
        raise HTTPException(status_code=422, detail="Agent resources could not be prepared for AgentOS")
    if request.entrypoint == "workbench" and not ENABLE_AGENT_WORKBENCH:
        raise HTTPException(status_code=404, detail={"code": "WORKBENCH_DISABLED"})
    return await stage_local_conversation(payload, request, actor)


async def stage_local_conversation(payload, request, actor, *, northbound=False, northbound_chat=None):
    result = None

    async def dispatch(claim, _user, _tenant):
        nonlocal result
        result = await _stage_claimed(claim, request, actor, northbound=northbound)
        return Response(status_code=200)

    claimed = payload if payload.idempotency_key is not None else payload.model_copy(
        update={"idempotency_key": f"prepared-{uuid4().hex}"},
    )
    response = await submit_conversation(
        claimed, actor.user_id, actor.tenant_id, dispatch, owner="runtime",
        northbound_chat=northbound_chat,
        include_claim_headers=not northbound and (request.entrypoint != "workbench" or payload.idempotency_key is not None),
    )
    return result if result is not None else response
