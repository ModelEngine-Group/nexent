# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management AgentOS calls for Agent execution."""

import asyncio
import logging
from functools import partial

from anyio import CancelScope
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from backend.http.client import create_httpx_client
from contracts.agent import AgentRequest
from contracts.agentos import (
    AgentLegacyResume,
    AgentResume,
    AgentRunLookup,
    AgentRunReference,
    AgentStop,
    BackgroundRun,
    CompatibilityConversationRun,
    CreatorTrajectoryScope,
    EvaluationAgentResult,
    EvaluationAgentRun,
    PreparedAgentCreatorRun,
    PreparedCreatorRun,
    PreparedSkillCreatorRun,
    TrackedBackgroundResult,
    WorkbenchDebugSkillLookup,
    WorkbenchSkillMounts,
)
from contracts.constants.environment import (
    ENABLE_AGENT_WORKBENCH,
    NEXENT_AGENT_CORE,
    RUNTIME_SERVICE_URL,
)
from contracts.conversation import MessageSource
from contracts.errors.exceptions import (
    NorthboundStopInProgressError,
    RunModelControlsError,
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
    ValidationError,
    WorkbenchError,
)
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.agent_admission import AdmissionScopeError
from infrastructure.redis.workbench_debug_grant import (
    WorkbenchDebugGrantUnavailable,
    close_workbench_debug_grant,
    open_workbench_debug_grant,
)
from management.clients.agentos import AgentOSClient
from management.services.agent.agentos_events import (
    active_run_error_response,
    debug_preparation_events,
    present_ephemeral_stream,
    present_public_resume,
)
from nexent.core.concurrency import run_blocking
from nexent.monitor import get_agent_monitoring_context

logger = logging.getLogger(__name__)

_NORTHBOUND_STOP_WAIT_SECONDS = 5.0
_NORTHBOUND_STOP_POLL_SECONDS = 0.25


def _agentos_client() -> AgentOSClient:
    return AgentOSClient(RUNTIME_SERVICE_URL, create_httpx_client)


async def apply_creator_prompt_in_runtime(scope, action, data, *, resume_confirmation=False):
    """Use old in-process confirmation only for a Runtime without the new operation."""
    import json

    from contracts.creator_ingress import CreatorPromptAction
    from contracts.errors.exceptions import (
        AgentDraftEditError, RuntimeCoordinationUnavailableError,
        RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError,
    )
    from infrastructure.redis.nl2agent_state import ResourceStateError

    payload = CreatorPromptAction(
        run_id=scope.run_id, agent_id=scope.agent_id, conversation_id=int(scope.conversation_id),
        action=action, data=data, resume_confirmation=resume_confirmation,
    )
    try:
        result = await _agentos_client().apply_creator_prompt(payload, scope.user_id, scope.tenant_id)
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError) as exc:
        raise RuntimeCoordinationUnavailableError("Creator prompt confirmation is unavailable") from exc
    except RuntimeUpstreamError as exc:
        try:
            body = json.loads(exc.content)
        except ValueError as decode_error:
            raise RuntimeCoordinationUnavailableError("Creator prompt confirmation is unavailable") from decode_error
        if exc.status_code == 404 and body == {"code": "AGENTOS_OPERATION_NOT_FOUND"}:
            from services.nl2agent_prompt_service import apply_action

            return await apply_action(scope, action, data, resume_confirmation=resume_confirmation)
        detail = body.get("detail") if isinstance(body, dict) else None
        code = detail.get("code") if isinstance(detail, dict) else None
        if exc.status_code == 409 and isinstance(code, str):
            raise ResourceStateError(code, retryable=detail.get("retryable") is True) from exc
        if isinstance(code, str) and code in {"agent_not_found", "agent_read_only", "agent_deleted", "agent_not_draft"}:
            raise AgentDraftEditError(code) from exc
        raise RuntimeCoordinationUnavailableError("Creator prompt confirmation is unavailable") from exc
    return result.model_dump(mode="json")


async def grant_prepared_debug(prepared, user_id, tenant_id):
    payload = prepared.payload
    if prepared.workbench is None or not payload.resource.workbench_skill_refs:
        return None

    scope = WorkbenchDebugSkillLookup(
        run_id=payload.run_id, agent_id=payload.resource.agent_id, agent_version=payload.resource.version_no,
    )
    mounts = WorkbenchSkillMounts(mounts=[mount.model_dump(mode="json") for mount in prepared.workbench.skill_mounts])
    try:
        await run_blocking(
            "open-workbench-debug-grant", open_workbench_debug_grant,
            scope, ServicePrincipal(user_id, tenant_id), mounts, lane="control-io", owner="management",
        )
    except (RedisError, WorkbenchDebugGrantUnavailable) as exc:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_WORKBENCH_SCOPE_UNAVAILABLE"}) from exc
    return scope


async def _run_prepared_debug(client, prepared, user_id, tenant_id):
    payload = prepared.payload
    if prepared.workbench is None or not payload.resource.workbench_skill_refs:
        return await client.run_ephemeral(payload, user_id, tenant_id)

    granted = False
    keep_image_grant = False
    try:
        with CancelScope(shield=True):
            granted = await grant_prepared_debug(prepared, user_id, tenant_id) is not None
        response = await client.run_ephemeral(payload, user_id, tenant_id)
        # The browser may read signed images after Runtime has closed the stream.
        keep_image_grant = response.status_code == 200 and any(
            binding.tool_id == "ind_aidp_search" and binding.version == "4" for binding in payload.resource.tools
        )
        return response
    finally:
        if granted and not keep_image_grant:
            with CancelScope(shield=True):
                try:
                    await run_blocking(
                        "close-workbench-debug-grant", close_workbench_debug_grant,
                        payload.run_id, lane="control-io", owner="management",
                    )
                except (RedisError, WorkbenchDebugGrantUnavailable):
                    logger.warning("Workbench debug grant will expire run_id=%s", payload.run_id)


def bind_creator_trajectory(
    payload: PreparedSkillCreatorRun | PreparedAgentCreatorRun, user_id: str, tenant_id: str,
) -> PreparedSkillCreatorRun | PreparedAgentCreatorRun:
    """Bind the history receipt that owns this generation's observations."""
    if isinstance(payload, PreparedCreatorRun):
        scope = None
        metadata = get_agent_monitoring_context()
        if (
            metadata is not None
            and payload.system_agent is not None
            and metadata.conversation_id is not None
            and metadata.is_debug is False
            and metadata.user_id == user_id
            and metadata.tenant_id == tenant_id
            and metadata.agent_id == payload.system_agent.agent_id
            and metadata.extra_metadata.get("creator_mode") == payload.mode
        ):
            source_id = metadata.extra_metadata.get("trajectory_source_message_id")
            scope = CreatorTrajectoryScope(
                conversation_id=metadata.conversation_id,
                source_message_id=int(source_id) if source_id is not None else None,
            )
        payload = payload.model_copy(update={"trajectory": scope})
    return payload


async def forward_creator_run(
    payload: PreparedSkillCreatorRun | PreparedAgentCreatorRun, user_id: str, tenant_id: str,
) -> StreamingResponse:
    prepared = bind_creator_trajectory(payload, user_id, tenant_id)
    return await _agentos_client().run_ephemeral(prepared, user_id, tenant_id)


async def forward_a2a_run(agent_request: AgentRequest, user_id: str, tenant_id: str) -> StreamingResponse:
    from management.services.agent.preparation.evaluation_snapshot import (
        prepare_a2a_snapshot,
    )

    snapshot = await prepare_a2a_snapshot(agent_request, user_id, tenant_id)
    if snapshot is None:
        raise ValidationError("Agent resources could not be prepared for AgentOS")
    response = await _agentos_client().run_ephemeral(snapshot, user_id, tenant_id)
    return present_ephemeral_stream(response, user_id, snapshot.run_id)


async def forward_northbound_run(
    agent_request: AgentRequest, user_id: str, tenant_id: str, *, final_answer_mode: str = "complete",
):
    payload = CompatibilityConversationRun(request=agent_request.model_dump(mode="json"))
    try:
        response = await forward_conversation_run(
            payload, user_id, tenant_id, northbound=True, complete_answer=final_answer_mode == "complete",
        )
    except HTTPException as exc:
        if exc.status_code != 409 or exc.detail != {"code": "AGENTOS_RUN_ALREADY_ACTIVE"}:
            raise
    except RuntimeUpstreamError as exc:
        if exc.status_code != 409 or exc.headers.get("X-Stream-Status") != "conflict":
            raise
    else:
        if response.status_code != 409 or response.headers.get("X-Stream-Status") != "conflict":
            return response
        if response.background is not None:
            await response.background()
    return active_run_error_response(payload.language)


async def forward_conversation_run(
    payload: CompatibilityConversationRun, user_id: str, tenant_id: str, *,
    northbound: bool = False, complete_answer: bool = False,
):
    request = AgentRequest.model_validate(payload.request)
    if payload.resume and (request.is_debug or (request.conversation_id or 0) <= 0):
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_RESUME_REQUEST"})
    if request.entrypoint == "workbench" and not ENABLE_AGENT_WORKBENCH:
        raise HTTPException(status_code=404, detail={"code": "WORKBENCH_DISABLED"})

    from management.services.agent import prepared_turn
    from management.services.agent.conversation_submission import submit_conversation

    client = _agentos_client()
    saved_user = None
    if payload.user_message == "saved":
        if request.is_debug or payload.resume or (request.conversation_id or 0) <= 0:
            raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_SAVED_USER_REQUEST"})
        from management.services.agent.context import strip_current_time_prefix

        message_index = 2 * sum(item.role == "user" for item in request.history or [])
        try:
            saved_user = await run_blocking(
                "saved-user-source", prepared_turn.store.read_saved_user_turn,
                request.conversation_id, user_id, tenant_id, message_index,
                strip_current_time_prefix(request.query), request.minio_files, lane="control-io", owner="management",
            )
        except AdmissionScopeError as exc:
            raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"}) from exc
        except prepared_turn.store.PreparedTurnConflict as exc:
            raise prepared_turn.active_turn_conflict() from exc
        if payload.idempotency_key is None:
            payload = payload.model_copy(update={"idempotency_key": f"saved-message-{saved_user.message_id}"})
    if request.is_debug and not payload.resume and not northbound:
        from management.services.agent.preparation.evaluation_snapshot import (
            prepare_debug_snapshot,
        )

        try:
            prepared = await prepare_debug_snapshot(
                request, user_id, tenant_id, language=payload.language, timezone=payload.timezone,
            )
        except RunModelControlsError as exc:
            status = {"model_not_available": 404, "model_unavailable": 409, "model_type_invalid": 400}.get(exc.code, 422)
            raise HTTPException(status_code=status, detail=exc.to_detail()) from exc
        except WorkbenchError as exc:
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from exc
        if prepared is not None:
            response = await _run_prepared_debug(client, prepared, user_id, tenant_id)
            public = present_ephemeral_stream(
                response, user_id, prepared.payload.run_id, opening_events=debug_preparation_events(prepared),
            )
            if public.status_code == 200 and request.conversation_id is not None:
                public.headers["conversation_id"] = str(request.conversation_id)
            return public

    conversation_id = request.conversation_id
    northbound = northbound or saved_user is not None
    temporary_workbench_claim = request.entrypoint == "workbench" and payload.idempotency_key is None
    candidate = prepared_turn.is_prepared_candidate(payload, request)

    async def dispatch(claimed, owner, tenant):
        if candidate:
            presentation_options = {"complete_answer": True} if complete_answer else {}
            if saved_user is not None:
                presentation_options["saved_user"] = saved_user
            response = await prepared_turn.start_turn(
                claimed, request, owner, tenant, client, include_journal_controls=not northbound or request.stream_cursor,
                metadata_from_northbound=northbound and request.metadata is not None,
                **presentation_options,
            )
            if response is not None:
                return response
        if conversation_id and conversation_id > 0 and not request.is_debug:
            if claimed.resume:
                response = await prepared_turn.resume_cursorless(conversation_id, owner, tenant, client)
                if response is not None:
                    return response
                return await client.resume_legacy(
                    AgentLegacyResume(conversation_id=conversation_id, workbench=request.entrypoint == "workbench"),
                    owner, tenant,
                )
            elif await prepared_turn.find_pending_turn(conversation_id, owner, tenant) is not None:
                raise prepared_turn.active_turn_conflict()
        raise ValidationError("Agent resources could not be prepared for AgentOS")

    if candidate or payload.idempotency_key is not None:
        return await submit_conversation(
            prepared_turn.with_submission_key(payload), user_id, tenant_id, dispatch,
            include_claim_headers=not (northbound or temporary_workbench_claim),
        )
    return await dispatch(payload, user_id, tenant_id)


async def forward_conversation_resume(payload: AgentResume, user_id: str, tenant_id: str):
    client = _agentos_client()
    response = await client.resume(payload, user_id, tenant_id)
    if payload.after_event_id is not None and NEXENT_AGENT_CORE == "jiuwen":
        start = payload.model_copy(update={"after_event_id": None})
        return present_public_resume(response, payload, user_id, replay_from_start=partial(client.resume, start, user_id, tenant_id))
    return present_public_resume(response, payload, user_id)


async def forward_agent_stop(
    conversation_id: int,
    user_id: str,
    tenant_id: str,
) -> dict:
    """Cancel a Northbound run and confirm its conversation reservations are released."""
    from management.services.agent.prepared_turn import find_pending_turn

    client = _agentos_client()
    pending = await find_pending_turn(conversation_id, user_id, tenant_id)
    if pending is None:
        run_id = await client.find_active_run(conversation_id, user_id, tenant_id)
        if run_id is None:
            return {"status": "success", "already_stopped": True,
                    "message": f"no running agent or preprocess tasks found for user_id {user_id}, run_id {conversation_id}"}
        reference = AgentRunReference(run_id=run_id, conversation_id=conversation_id)
    else:
        reference = pending.reference

    state = await client.stop_run(
        AgentStop(**reference.model_dump(), prevent_start=pending is not None), user_id, tenant_id,
    )
    await _wait_for_northbound_stop(client, reference, user_id, tenant_id)
    if state.cancellation_requested:
        message = f"successfully stopped agent run for user_id {user_id}, run_id {conversation_id}"
        return {"status": "success", "message": message}
    message = f"no running agent or preprocess tasks found for user_id {user_id}, run_id {conversation_id}"
    return {"status": "success", "message": message, "already_stopped": True}


# Bounded retry for the runtime's transient internal-token rejection windows.
# Field evidence (v2.8.4 support incident): the long-lived runtime process can
# enter a ~16-17s window (worst observed ~59s) where every internal JWT verify
# fails while fresh processes stay healthy; retrying inside that budget rides
# the window out. Tokens are re-signed on every attempt (AgentOSClient signs
# per request), so no stale-credential risk is introduced.
_EVALUATION_AUTH_RETRY_DELAYS = (1.0, 2.0, 4.0, 8.0, 16.0, 16.0)
# The 401 body rendered by the TokenExpiredError handler marks internal-token
# rejections; other 401s (e.g. misconfigured secrets) fail fast instead.
_AUTH_WINDOW_MARKER = "TOKEN_EXPIRED"


def _is_runtime_auth_window(exc: Exception) -> bool:
    return (
        isinstance(exc, RuntimeUpstreamError)
        and exc.status_code == 401
        and _AUTH_WINDOW_MARKER in _upstream_body_text(exc)
    )


def _upstream_body_text(exc: RuntimeUpstreamError) -> str:
    content = getattr(exc, "content", b"")
    if isinstance(content, (bytes, bytearray)):
        return content.decode("utf-8", "replace")
    return str(content or "")


async def _run_prepared_evaluation_with_auth_retry(client, prepared, user_id: str, tenant_id) -> EvaluationAgentResult:
    attempts = (0.0,) + _EVALUATION_AUTH_RETRY_DELAYS
    last_exc: Exception | None = None
    for delay in attempts:
        if delay:
            logger.warning(
                "Evaluation runtime call hit auth window; retrying in %.1fs (user=%s tenant=%s)",
                delay, user_id, tenant_id,
            )
            await asyncio.sleep(delay)
        try:
            return await client.run_prepared_evaluation(prepared, user_id, tenant_id)
        except RuntimeUpstreamError as exc:
            if not _is_runtime_auth_window(exc):
                raise
            last_exc = exc
    raise last_exc  # exhausted retries inside the window


async def _wait_for_northbound_stop(client, reference: AgentRunReference, user_id: str, tenant_id: str) -> None:
    from management.services.agent.prepared_turn import find_pending_turn, reconcile_turn

    scope = (reference.conversation_id, user_id, tenant_id)
    deadline = asyncio.timeout(_NORTHBOUND_STOP_WAIT_SECONDS)
    try:
        async with deadline:
            while True:
                if await client.find_active_run(*scope) != reference.run_id:
                    pending = await find_pending_turn(*scope)
                    if pending is None or pending.reference != reference:
                        return
                    await reconcile_turn(pending, client)
                    pending = await find_pending_turn(*scope)
                    if pending is None or pending.reference != reference:
                        return
                await asyncio.sleep(_NORTHBOUND_STOP_POLL_SECONDS)
    except TimeoutError as exc:
        if not deadline.expired():
            raise
        raise NorthboundStopInProgressError() from exc


async def forward_evaluation_case(payload: EvaluationAgentRun, user_id: str, tenant_id: str) -> EvaluationAgentResult:
    from management.services.agent.preparation.evaluation_snapshot import (
        prepare_evaluation_snapshot,
    )

    prepared = await prepare_evaluation_snapshot(payload, user_id, tenant_id)
    if prepared is None:
        raise ValidationError("Evaluation resources could not be prepared for AgentOS")
    client = _agentos_client()
    return await _run_prepared_evaluation_with_auth_retry(client, prepared, user_id, tenant_id)


async def forward_active_run(conversation_id: int, user_id: str, tenant_id: str) -> str | None:
    return await _agentos_client().find_active_run(conversation_id, user_id, tenant_id)


async def forward_scoped_stop(payload: AgentStop, user_id: str, tenant_id: str):
    return await _agentos_client().stop_run(payload, user_id, tenant_id)


async def forward_debug_stop(run_id: str, user_id: str, tenant_id: str):
    return await _agentos_client().stop_debug_run(run_id, user_id, tenant_id)


async def forward_tracked_background(
    agent_request: AgentRequest, run_id: str, user_id: str, tenant_id: str,
) -> TrackedBackgroundResult:
    payload = BackgroundRun(run_id=run_id, request=agent_request.model_dump(mode="json"))
    client = _agentos_client()
    try:
        from management.services.agent.background import dispatch_background
        return await dispatch_background(payload, ServicePrincipal(user_id, tenant_id))
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError) as failure:
        if isinstance(failure, RuntimeUpstreamError) and failure.status_code not in {503, 504}:
            raise
        if agent_request.conversation_id is not None and agent_request.conversation_id > 0:
            from management.db.automation import repository as runs
            from management.db.conversation.repository import (
                get_prepared_projection_receipt,
            )

            try:
                record = await run_blocking(
                    "background-recover-source", runs.get_run_by_runtime_id, run_id, tenant_id, user_id,
                    conversation_id=agent_request.conversation_id, lane="control-io", owner="management",
                )
                if record is not None and record.get("projection_message_index") is not None:
                    receipt = await run_blocking(
                        "background-recover-receipt", get_prepared_projection_receipt,
                        projection_run_id=run_id, conversation_id=agent_request.conversation_id,
                        message_index=record["projection_message_index"], message_source=MessageSource.AUTOMATION,
                        user_id=user_id, tenant_id=tenant_id, lane="control-io", owner="management",
                    )
                    if receipt is not None and receipt[1] == "completed":
                        return TrackedBackgroundResult(
                            run_id=run_id, conversation_id=agent_request.conversation_id,
                            assistant_message_id=receipt[0], chunks=0,
                        )
            except (SQLAlchemyError, RuntimeError):
                logger.warning("Management background receipt recovery deferred run_id=%s", run_id)
            lookup = AgentRunLookup(run_id=run_id, conversation_id=agent_request.conversation_id)
            try:
                state = await client.inspect_run(lookup, user_id, tenant_id)
            except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError):
                state = None
            if (state is not None and state.status == "completed" and state.assistant_message_id is not None
                    and (state.run_id, state.conversation_id) == (lookup.run_id, lookup.conversation_id)):
                return TrackedBackgroundResult(
                    run_id=run_id, conversation_id=lookup.conversation_id,
                    assistant_message_id=state.assistant_message_id, chunks=0,
                )
        raise
