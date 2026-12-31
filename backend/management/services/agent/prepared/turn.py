# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Own prepared public turns and reconcile Runtime output through signed AgentOS."""

from contracts.conversation.messages import NO_ASSISTANT_MESSAGE
from infrastructure.rdb import conversation_admission_state
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from agentos.protocol import REPLAY_COUNT_HEADER, AgentMessageRunLookup, AgentResume, AgentRunLookup, AgentRunReference, AgentStop, PreparedAgentRun, PreparedTokenOrigin
from contracts.constants.constants import DEFAULT_EN_TITLE, DEFAULT_ZH_TITLE
from contracts.conversation.messages import MessageSource
from contracts.knowledge.scope import ResolvedKnowledgeScope
from agentos.runtime_metadata import strip_reserved_runtime_metadata_fields
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import (
    AppException,
    ForbiddenError,
    ModelNotConfiguredError,
    RunModelControlsError,
    RuntimeMetadataVersionConflict,
    ValidationError,
    WorkbenchConfigVersionConflict,
    WorkbenchError,
)
from agentos.errors import ConversationRunError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from nexent.core.agents.orchestration.builtin_tools import AUTOMATION_PROPOSAL_TOOL
from infrastructure.rdb.agent_admission import AdmissionScopeError, conversation_claim_scope, set_conversation_admission
from infrastructure.rdb.conversation_turn_metrics import finalize_turn_metrics, read_turn_metrics
from management.db.conversation import prepared_turn as store
from management.db.conversation.repository import get_conversation
from infrastructure.rdb.conversation_projection import get_prepared_projection_receipt
from web.server.agentos_events import knowledge_scope_event_content, present_legacy_journal
from management.services.agent.runtime.events import present_public_resume
from nexent.core.agents.prompt.user_context import strip_current_time_prefix
from management.services.agent.preparation.evaluation_snapshot import prepare_conversation_snapshot, prepare_native_knowledge
from management.services.agent.prepared.projection import acknowledge_projection, resume_assistant_projection
from management.services.automation.confirmation import route_chat_confirmation
from nexent.core.concurrency import run_blocking

if TYPE_CHECKING:
    from management.services.agent.workbench import PreparedWorkbench

logger = logging.getLogger(__name__)
_STAGED_TIMEOUT = timedelta(minutes=1)
_ACTIVE = {"starting", "running"}
_REJECTED_STATUS = {400, 401, 403, 404, 409, 413, 422, 429}


async def _io(name, fn, *args, **kwargs):
    return await run_blocking(name, fn, *args, lane="control-io", owner="management", **kwargs)


def is_prepared_candidate(payload, request):
    return bool(
        not payload.resume and not request.is_debug
        and (request.entrypoint == "workbench" or request.agent_id)
        and (request.conversation_id is None or request.conversation_id > 0)
    )


def with_submission_key(payload):
    return payload if payload.idempotency_key is not None else payload.model_copy(
        update={"idempotency_key": f"prepared-{uuid4().hex}"},
    )


def _not_owned():
    return ConversationRunError(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"})


def active_turn_conflict():
    return ConversationRunError(
        status_code=409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"},
    )


def _metadata_conflict(error):
    return AppException(ErrorCode.CHAT_METADATA_VERSION_CONFLICT, details={"current_version": error.current_version})


def _workbench_conflict(error: WorkbenchConfigVersionConflict) -> ConversationRunError:
    return ConversationRunError(status_code=409, detail={
        "code": "WORKBENCH_CONFIG_VERSION_CONFLICT", "current_version": error.current_version,
    })


async def _prepare_workbench(request, conversation_id, user_id, tenant_id):
    from management.services.agent.workbench import prepare_portable_workbench

    conversation = None
    if conversation_id is not None:
        conversation = await _io("prepared-workbench-owner", get_conversation, conversation_id,
                                 user_id=user_id, tenant_id=tenant_id)
        if conversation is None:
            raise _not_owned()
        if not isinstance(conversation.get("workbench_config"), dict):
            raise ConversationRunError(status_code=403, detail="Conversation belongs to a different chat entrypoint")
    return await _io("prepared-workbench-plan", prepare_portable_workbench, request, conversation, user_id, tenant_id)


def _definitive_rejection(error):
    if error.status_code in _REJECTED_STATUS:
        return True
    if error.status_code == 503:
        try:
            payload = json.loads(error.content)
            return payload["detail"]["code"] in {
                "AGENTOS_EVENT_STORE_UNAVAILABLE",
                "AGENTOS_SANDBOX_OWNERSHIP_UNKNOWN",
            }
        except (TypeError, ValueError, KeyError):
            pass
    return False


async def reject_unstaged_turn(payload, user_id, tenant_id):
    scope = conversation_claim_scope(user_id, tenant_id, payload.idempotency_key)
    await _io("prepared-turn-reject-claim", set_conversation_admission, scope, payload.claimed_run_id, user_id, tenant_id,
              conversation_id=None, journal_available=False)


@dataclass(frozen=True)
class StagedConversationTurn:
    turn: store.PreparedTurn
    snapshot: PreparedAgentRun
    created: bool
    workbench: "PreparedWorkbench | None"
    knowledge: ResolvedKnowledgeScope | None


async def stage_conversation_turn(
    payload, request, user_id, tenant_id, *, find_active_run, metadata_from_northbound=False,
    northbound_run: bool = False,
    saved_user: store.SavedUserTurn | None = None,
    omitted_user: bool = False,
    metrics_started_ns: int | None = None,
) -> StagedConversationTurn | None:
    """Authorize and stage a conversation without admitting its execution."""
    if omitted_user and (request.conversation_id is not None or request.is_debug or saved_user is not None):
        raise ValueError("Only an internal new conversation can omit its user message")
    run_id = payload.claimed_run_id
    scope = conversation_claim_scope(user_id, tenant_id, payload.idempotency_key)
    initial_title = None
    try:
        conversation_id = request.conversation_id
        retry_user = saved_user is None and request.retry_user_message_id is not None
        if retry_user:
            saved_user = await _io(
                "prepared-turn-retry-source", conversation_admission_state.read_retry_user_turn,
                conversation_id, user_id, tenant_id, request.retry_user_message_id, request.retry_message_index,
                strip_current_time_prefix(request.query), request.minio_files,
            )
        if conversation_id is None and request.clarification_response is not None and not omitted_user:
            raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Clarification requires an existing conversation")
        workbench = None
        native_conversation = None
        if request.entrypoint == "workbench":
            workbench = await _prepare_workbench(request, conversation_id, user_id, tenant_id)
            if workbench is None:
                return None
        elif conversation_id is not None:
            native_conversation = await _io(
                "prepared-knowledge-owner", get_conversation, conversation_id, user_id=user_id, tenant_id=tenant_id,
            )
            if native_conversation is None:
                raise _not_owned()
            if isinstance(native_conversation.get("workbench_config"), dict):
                raise ConversationRunError(status_code=403, detail="Conversation belongs to a different chat entrypoint")
        previous_scope = native_conversation.get("knowledge_scope") if native_conversation is not None else None
        native_knowledge = None
        if workbench is None and (request.knowledge_scope is not None or isinstance(previous_scope, dict)):
            native_knowledge = await _io(
                "prepared-native-knowledge", prepare_native_knowledge, request, native_conversation, user_id, tenant_id,
            )
        if conversation_id is None:
            conversation_id = await _io("prepared-turn-sequence", store.allocate_conversation_id)
            request = request.model_copy(update={"conversation_id": conversation_id})
            boundary = 2 * sum(item.role == "user" for item in request.history or []) if omitted_user else 0
            initial_title = DEFAULT_EN_TITLE if payload.language == "en" else DEFAULT_ZH_TITLE
            options = {"new_conversation": True}
            if omitted_user:
                options["preserve_shared_reasoning"] = True
        else:
            if saved_user is None:
                boundary = await _io("prepared-turn-boundary", store.next_message_index,
                                     conversation_id, user_id, tenant_id)
                options = {"before_message_index": boundary}
            else:
                boundary = saved_user.message_index
                options = {"current_user_message_id": saved_user.message_id}
            if native_conversation is not None:
                options["owned_conversation"] = native_conversation
        if metadata_from_northbound:
            options["metadata_from_northbound"] = True
        if northbound_run:
            options["northbound_run"] = True
        if workbench is not None:
            options["workbench"] = workbench
        if native_knowledge is not None:
            options["native_knowledge"] = native_knowledge
        chat_confirmation = None
        if (
            initial_title is None and request.enable_automation_tool and not request.minio_files
            and not request.annotations and request.clarification_response is None
            and (saved_user is None or saved_user.message_source == MessageSource.CHAT)
        ):
            selected_model_id = request.model_id or (native_conversation or {}).get("selected_model_id")
            chat_confirmation = await route_chat_confirmation(
                request.query, conversation_id, tenant_id, user_id, boundary, selected_model_id,
            )
        if chat_confirmation:
            options["automation_confirmation"] = True
        reference = AgentRunReference(conversation_id=conversation_id, run_id=run_id)
        snapshot = await prepare_conversation_snapshot(
            request, reference, user_id, tenant_id, language=payload.language, timezone=payload.timezone,
            token_origin=PreparedTokenOrigin(source="api_key" if northbound_run else "interactive"), **options,
        )
        if snapshot is None:
            return None
        if (initial_title is None
                and await find_active_run(reference.conversation_id, user_id, tenant_id) is not None):
            raise active_turn_conflict()
        knowledge = workbench.knowledge if workbench is not None else (
            native_knowledge.resolution if native_knowledge is not None else None
        )
        automation = None
        if request.enable_automation_tool and any(
            tool.tool_id == AUTOMATION_PROPOSAL_TOOL for tool in snapshot.resource.tools
        ):
            tool_params = knowledge.tool_params if knowledge is not None else request.tool_params
            automation = {
                "agent_id": snapshot.resource.agent_id,
                "agent_version_no": snapshot.resource.version_no,
                "model_id": snapshot.models.llm.model_id if workbench is not None else request.model_id,
                "tool_params": tool_params.model_dump(mode="json") if tool_params else None,
                "has_attachments": bool(request.minio_files),
            }
            if chat_confirmation:
                automation["confirm_from_chat"] = True
                automation["confirmation_action"] = chat_confirmation.action
                automation["confirmation_proposal_id"] = chat_confirmation.proposal_id
        if (request.entrypoint == "automation" or chat_confirmation) and automation is None:
            raise ConversationRunError(status_code=422, detail={"code": "AUTOMATION_PROPOSAL_UNAVAILABLE"})
        creation = {"initial_title": initial_title} if initial_title is not None else {}
        if initial_title is not None:
            if request.model_id is not None:
                creation["selected_model_id"] = request.model_id
            if request.model_parameter_preferences:
                creation["model_parameter_preferences"] = request.model_parameter_preferences
        if omitted_user:
            creation["omitted_user"] = True
        if saved_user is not None:
            creation["saved_user"] = saved_user
        if retry_user:
            creation["retry_user"] = True
        user_turn = {
            "query": strip_current_time_prefix(request.query), "minio_files": request.minio_files,
            "chat_mode": "planning" if request.enable_plan else "execution",
            "agent_id": snapshot.resource.agent_id if workbench is not None else request.agent_id,
            "automation": automation,
        }
        if request.edited_from_message_id is not None:
            user_turn["edited_from_message_id"] = request.edited_from_message_id
        if request.annotations is not None:
            user_turn["annotations"] = [item.model_dump(mode="json") for item in request.annotations]
        if snapshot.memory_enabled:
            user_turn["memory_agent_id"] = snapshot.resource.agent_id
        if request.clarification_response is not None and not omitted_user:
            user_turn["clarification_response"] = request.clarification_response.model_dump(mode="json")
        if workbench is not None:
            user_turn["workbench_update"] = {
                "config": workbench.config.model_dump(mode="json"), "expected_version": workbench.previous_version,
                "version": workbench.version,
            }
            if snapshot.resource.workbench_skill_refs:
                user_turn["workbench_skill_root"] = {
                    "agent_id": snapshot.resource.agent_id, "version_no": snapshot.resource.version_no,
                }
        else:
            desired_scope = (
                knowledge.desired_scope if request.knowledge_scope is not None and knowledge is not None else previous_scope
            )
            user_turn["knowledge_update"] = {"expected": previous_scope, "value": desired_scope}
        if request.metadata is not None:
            user_turn["metadata_update"] = {
                "expected_version": snapshot.runtime_metadata_version - 1,
                "value": strip_reserved_runtime_metadata_fields(request.metadata),
            }
        if metrics_started_ns is not None:
            user_turn["metrics_started_ns"] = metrics_started_ns
        turn = await _io("prepared-turn-stage", store.stage_turn, scope, reference, user_id, tenant_id, boundary,
                         user_turn, **creation)
    except Exception as exc:
        await reject_unstaged_turn(payload, user_id, tenant_id)
        if isinstance(exc, ModelNotConfiguredError):
            raise ConversationRunError(status_code=403, detail=str(exc)) from exc
        if isinstance(exc, (AdmissionScopeError, ForbiddenError)):
            raise _not_owned() from exc
        if isinstance(exc, store.PreparedTurnConflict):
            raise active_turn_conflict() from exc
        if isinstance(exc, RuntimeMetadataVersionConflict):
            raise _metadata_conflict(exc) from exc
        if isinstance(exc, WorkbenchConfigVersionConflict):
            raise _workbench_conflict(exc) from exc
        if isinstance(exc, WorkbenchError):
            raise ConversationRunError(status_code=exc.status_code, detail={"code": exc.code}) from exc
        if isinstance(exc, RunModelControlsError):
            raise ConversationRunError(status_code=exc.status_code, detail=exc.to_detail()) from exc
        if isinstance(exc, ValidationError):
            raise ConversationRunError(status_code=422, detail=str(exc)) from exc
        raise

    return StagedConversationTurn(
        turn=turn, snapshot=snapshot, created=initial_title is not None, workbench=workbench, knowledge=knowledge,
    )


async def start_turn(
    payload, request, user_id, tenant_id, client, *, include_journal_controls=True, metadata_from_northbound=False,
    northbound_run: bool = False,
    saved_user: store.SavedUserTurn | None = None,
    omitted_user: bool = False,
    complete_answer: bool = False,
    metrics_started_ns: int | None = None,
):
    staged = await stage_conversation_turn(
        payload, request, user_id, tenant_id, find_active_run=client.find_active_run,
        metadata_from_northbound=metadata_from_northbound, northbound_run=northbound_run,
        saved_user=saved_user, omitted_user=omitted_user,
        metrics_started_ns=metrics_started_ns,
    )
    if staged is None:
        return None
    turn = staged.turn
    try:
        admitted = await client.start_prepared_run(staged.snapshot, user_id, tenant_id)
    except RuntimeUpstreamError as exc:
        if _definitive_rejection(exc):
            await _io("prepared-turn-rejected", store.close_turn, turn)
        if exc.status_code == 409:
            exc.headers["X-Stream-Status"] = "conflict"
        raise
    if admitted != turn.reference:
        raise RuntimeServiceUnavailableError("AgentOS returned a different conversation run")
    confirmed = await confirm_conversation_turn(turn, client)
    return await _stream_turn(
        confirmed, client, metadata_version=staged.snapshot.runtime_metadata_version, created=staged.created,
        include_journal_controls=include_journal_controls, workbench=staged.workbench, knowledge=staged.knowledge,
        complete_answer=complete_answer,
    )


async def confirm_conversation_turn(turn: store.PreparedTurn, client) -> store.PreparedTurn:
    """Commit the staged conversation after Runtime acknowledges admission."""
    try:
        confirmed = await _io("prepared-turn-confirm", store.confirm_turn, turn)
    except (AdmissionScopeError, store.PreparedTurnConflict, RuntimeMetadataVersionConflict,
            WorkbenchConfigVersionConflict, WorkbenchError) as exc:
        await _cancel_unbound_turn(client, turn)
        if isinstance(exc, AdmissionScopeError):
            raise _not_owned() from exc
        if isinstance(exc, RuntimeMetadataVersionConflict):
            raise _metadata_conflict(exc) from exc
        if isinstance(exc, WorkbenchConfigVersionConflict):
            raise _workbench_conflict(exc) from exc
        if isinstance(exc, WorkbenchError):
            raise ConversationRunError(status_code=exc.status_code, detail={"code": exc.code}) from exc
        raise active_turn_conflict() from exc
    if confirmed is None:
        raise RuntimeServiceUnavailableError("Prepared conversation admission is no longer pending")
    return confirmed


async def _cancel_unbound_turn(client, turn):
    try:
        await client.stop_run(
            AgentStop(**turn.reference.model_dump(), prevent_start=True), turn.user_id, turn.tenant_id,
        )
    except RuntimeUpstreamError as exc:
        if exc.status_code != 404:
            raise
    await _io("prepared-turn-unbound", store.close_turn, turn)


def conversation_opening_events(workbench, knowledge):
    opening_events = []
    if workbench is not None:
        opening_events.append({"type": "workbench_config_resolved", "content": {
            "config_version": workbench.version,
            "schema_version": workbench.config.schema_version,
            "mode": workbench.config.mode,
            "agent_mounts": [mount.model_dump(mode="json") for mount in workbench.config.agent_mounts],
        }})
    if knowledge is not None:
        opening_events.append({"type": "knowledge_scope_resolved", "content": knowledge_scope_event_content(knowledge)})
    return opening_events


async def _stream_turn(
    turn, client, *, metadata_version=None, resumed=False, created=False, include_journal_controls=True,
    workbench=None, knowledge=None, complete_answer=False,
):
    reference = turn.reference
    cursor = AgentResume(**reference.model_dump())
    upstream = await client.resume(cursor, turn.user_id, turn.tenant_id)

    async def on_terminal():
        try:
            metrics = await finish_conversation_projection(turn, client)
        except Exception as exc:
            logger.warning("Deferred terminal conversation projection run_id=%s error=%s",
                           reference.run_id, type(exc).__name__)
            return False
        if isinstance(metrics, dict) and turn.assistant_message_id is not None:
            return {"assistant_message_id": turn.assistant_message_id, "turn_metrics": metrics}
        return True

    opening_events = conversation_opening_events(workbench, knowledge)
    response = present_public_resume(
        upstream, cursor, turn.user_id, on_terminal=on_terminal, created=created,
        include_journal_controls=include_journal_controls, opening_events=opening_events,
        complete_answer=complete_answer,
    )
    if workbench is not None:
        response.headers["X-Workbench-Config-Version"] = str(workbench.version)
    response.headers["conversation_id"] = str(reference.conversation_id)
    source_user_message_id = getattr(turn, "source_user_message_id", None)
    if source_user_message_id is not None:
        response.headers["X-User-Message-Id"] = str(source_user_message_id)
        response.headers["X-User-Message-Index"] = str(turn.message_index - 1)
    if include_journal_controls:
        response.headers["run_id"] = reference.run_id
    if metadata_version is not None:
        response.headers["X-Runtime-Metadata-Version"] = str(metadata_version)
    if resumed and response.status_code == 200:
        response.headers["X-Stream-Status"] = "resumed"
    return response


async def find_pending_turn(conversation_id, user_id, tenant_id):
    try:
        return await _io("prepared-turn-lookup", store.pending_turn, conversation_id, user_id, tenant_id)
    except AdmissionScopeError:
        # No pending run is visible. Preserve the compatibility route's denial.
        return None


async def resolve_cursorless_resume(conversation_id, user_id, tenant_id, client):
    try:
        current = await _io("prepared-turn-cursorless-resume", store.read_cursorless_resume,
                            conversation_id, user_id, tenant_id)
    except AdmissionScopeError as exc:
        raise ConversationRunError(status_code=403, detail="Conversation is not accessible to the current identity") from exc
    except WorkbenchError as exc:
        raise ConversationRunError(status_code=exc.status_code, detail={"code": exc.code}) from exc
    if isinstance(current, store.LegacyResumeReceipt):
        state = await _inspect_legacy_run(conversation_id, current.run_id, user_id, tenant_id, client)
        current = _confirmed_legacy_status(conversation_id, current, state)
    elif isinstance(current, store.LegacyTerminalMessage):
        lookup = AgentMessageRunLookup(conversation_id=conversation_id, assistant_message_id=current.assistant_message_id)
        try:
            state = await client.inspect_run(lookup, user_id, tenant_id)
        except RuntimeUpstreamError as exc:
            if exc.status_code not in {404, 422, 503}:
                raise
            state = None
        current = _confirmed_legacy_status(conversation_id, current, state)
    return current


async def resume_cursorless(conversation_id, user_id, tenant_id, client):
    current = await resolve_cursorless_resume(conversation_id, user_id, tenant_id, client)
    if current == NO_ASSISTANT_MESSAGE:
        return {"status": None, "message": "Stream already None: no_assistant_message"}
    if isinstance(current, str):
        return {"status": current, "message": f"Stream already {current}: backend_{current}"}
    if current is not None:
        return await resume_turn(current, client)
    return await _resume_tracked_legacy(conversation_id, user_id, tenant_id, client)


def _confirmed_legacy_status(conversation_id, message, state):
    if state is not None and (state.conversation_id, state.assistant_message_id, state.status) == (
        conversation_id, message.assistant_message_id, message.status,
    ):
        return message.status
    return None


async def _inspect_legacy_run(conversation_id, run_id, user_id, tenant_id, client):
    try:
        state = await client.inspect_run(AgentRunLookup(conversation_id=conversation_id, run_id=run_id), user_id, tenant_id)
    except RuntimeUpstreamError as exc:
        if exc.status_code in {404, 503}:
            return None
        raise
    if (state.conversation_id, state.run_id) != (conversation_id, run_id):
        raise RuntimeServiceUnavailableError("AgentOS returned a different run")
    return state


async def find_legacy_resume_cursor(conversation_id, user_id, tenant_id, client):
    try:
        run_id = await client.find_active_run(conversation_id, user_id, tenant_id)
    except RuntimeUpstreamError as exc:
        if exc.status_code in {404, 503}:
            return None
        raise
    if run_id is None:
        return None
    state = await _inspect_legacy_run(conversation_id, run_id, user_id, tenant_id, client)
    if state is None or state.assistant_message_id is None:
        return None
    try:
        last_unit = await _io("legacy-run-resume-index", store.read_legacy_resume_index,
                              conversation_id, state.assistant_message_id, user_id, tenant_id)
    except AdmissionScopeError as exc:
        raise ConversationRunError(status_code=403, detail="Conversation is not accessible to the current identity") from exc
    if last_unit is None:
        return None

    return AgentResume(conversation_id=conversation_id, run_id=run_id), last_unit


async def _resume_tracked_legacy(conversation_id, user_id, tenant_id, client):
    replay = await find_legacy_resume_cursor(conversation_id, user_id, tenant_id, client)
    if replay is None:
        return None
    cursor, last_unit = replay
    run_id = cursor.run_id
    response = await client.resume(cursor, user_id, tenant_id)
    if response.status_code not in {200, 404, 410, 503}:
        return response
    try:
        count = int(response.headers.get(REPLAY_COUNT_HEADER, "-1"))
    except ValueError:
        count = -1
    if response.status_code == 200 and count >= 0 and response.headers.get("X-AgentOS-Run-ID") == run_id:
        return present_legacy_journal(response, run_id, last_unit, count)
    if response.background is not None:
        await response.background()
    return None


async def terminal_metrics_for_resume(reference, user_id, tenant_id, client):
    saved = await _io("prepared-turn-read-metrics", read_turn_metrics, reference, user_id, tenant_id)
    if saved is not None:
        return saved
    turn = await find_pending_turn(reference.conversation_id, user_id, tenant_id)
    if turn is not None and turn.reference.run_id == reference.run_id and turn.assistant_message_id is not None:
        try:
            metrics = await finish_conversation_projection(turn, client)
        except Exception as exc:
            logger.warning("Deferred resumed projection run_id=%s error=%s", reference.run_id, type(exc).__name__)
            return False
        if metrics is not None:
            return {"assistant_message_id": turn.assistant_message_id, "turn_metrics": metrics}
    return await _io("prepared-turn-read-metrics", read_turn_metrics, reference, user_id, tenant_id) or True


async def resume_turn(turn, client):
    if turn.assistant_message_id is None:
        return {"status": "streaming", "message": "Waiting for Runtime admission"}
    return await _stream_turn(turn, client, resumed=True)


async def finish_conversation_projection(turn, client):
    reference = turn.reference
    source = MessageSource(getattr(turn, "message_source", MessageSource.CHAT))
    receipt = await _io(
        "prepared-turn-receipt", get_prepared_projection_receipt,
        projection_run_id=reference.run_id, conversation_id=reference.conversation_id,
        message_index=turn.message_index, message_source=source, user_id=turn.user_id, tenant_id=turn.tenant_id,
    )
    if receipt is not None and receipt[0] != turn.assistant_message_id:
        raise RuntimeServiceUnavailableError("Prepared conversation receipt does not match the reserved message")
    if receipt is None:
        memory_scope = {"memory_agent_id": turn.memory_agent_id} if turn.memory_agent_id is not None else {}
        await resume_assistant_projection(
            client.resume, reference, turn.user_id, turn.tenant_id, message_index=turn.message_index,
            message_source=source, assistant_message_id=turn.assistant_message_id, **memory_scope,
        )
    await acknowledge_projection(client, reference, turn.user_id, turn.tenant_id)
    try:
        metrics = await _io("prepared-turn-metrics", finalize_turn_metrics, turn)
    except SQLAlchemyError:
        logger.warning("Deferred statistics projection run_id=%s", reference.run_id)
        return None
    await _io("prepared-turn-finished", store.close_turn, turn)
    return metrics


async def reconcile_turn(turn, client):
    reference = turn.reference
    lookup = AgentRunLookup(**reference.model_dump())
    fenced_missing_run = False
    try:
        state = await client.inspect_run(lookup, turn.user_id, turn.tenant_id)
    except RuntimeUpstreamError as exc:
        if exc.status_code != 404:
            raise
        if datetime.now(timezone.utc) - turn.staged_at < _STAGED_TIMEOUT:
            return
        try:
            state = await client.stop_run(
                AgentStop(**reference.model_dump(), prevent_start=True), turn.user_id, turn.tenant_id,
            )
        except RuntimeUpstreamError as stop_error:
            if stop_error.status_code != 404:
                raise
            await _io("prepared-turn-gone", store.close_turn, turn, failure_status="failed")
            return
        fenced_missing_run = True
    if (state.run_id, state.conversation_id) != (reference.run_id, reference.conversation_id):
        raise RuntimeServiceUnavailableError("AgentOS returned a different conversation run")
    if turn.assistant_message_id is None:
        if state.status == "stopped" and state.latest_event_id is None and (
            fenced_missing_run or (state.cancellation_requested and state.resource_versions is None)
        ):
            await _io("prepared-turn-unstarted", store.close_turn, turn)
            return
        if state.status == "starting" and state.latest_event_id is None:
            # The ledger is created before the output journal. Confirm only after
            # the Runtime acknowledgement or visible output/terminal state.
            return
        try:
            turn = await _io("prepared-turn-recovered", store.confirm_turn, turn)
        except AdmissionScopeError:
            await _io("prepared-turn-outside-scope", store.close_turn, turn, failure_status="failed")
            return
        except (store.PreparedTurnConflict, RuntimeMetadataVersionConflict, WorkbenchConfigVersionConflict, WorkbenchError):
            await _cancel_unbound_turn(client, turn)
            return
        if turn is None:
            return
    if state.status in _ACTIVE:
        return
    try:
        await finish_conversation_projection(turn, client)
    except RuntimeUpstreamError as exc:
        if exc.status_code not in {404, 410}:
            raise
        failure_status = "stopped" if state.status == "stopped" else "failed"
        await _io("prepared-turn-log-expired", store.close_turn, turn, failure_status=failure_status)


def read_owned_turn(reference, user_id, tenant_id):
    try:
        return store.read_prepared_turn(reference, user_id, tenant_id)
    except AdmissionScopeError as exc:
        raise PermissionError() from exc


def reject_unconfirmed_turn(reference, user_id, tenant_id):
    """Ignore an absent turn and never close one confirmed during the lookup."""
    try:
        turn = read_owned_turn(reference, user_id, tenant_id)
    except PermissionError as exc:
        raise _not_owned() from exc
    if turn is not None:
        store.close_turn(turn, only_unconfirmed=True)
