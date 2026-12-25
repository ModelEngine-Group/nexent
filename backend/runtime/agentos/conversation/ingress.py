# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Admit and present a conversation opened at Runtime."""

import logging
from contextlib import nullcontext
from functools import partial

from anyio import CancelScope
from fastapi import HTTPException, Request
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse, Response

from agentos.protocol import (
    REPLAY_COUNT_HEADER,
    AgentLegacyResume,
    AgentResume,
    AgentRunReference,
    CompatibilityConversationRun,
)
from contracts.constants.environment import NEXENT_AGENT_CORE
from contracts.errors.exceptions import AgentRunConcurrencyExceededError
from agentos.errors import RuntimeServiceUnavailableError
from web.server.agentos_events import (
    present_ephemeral_stream,
    present_legacy_journal,
    present_public_resume,
)
from contracts.conversation.artifacts import (
    enrich_file_uploads_with_presigned_urls,
)
from agentos.identity import ServicePrincipal
from infrastructure.rdb.agent_admission import AdmissionScopeError
from infrastructure.rdb.conversation_admission_state import PreparedTurn, reject_unconfirmed_turn
from infrastructure.redis.workbench_debug_grant import WorkbenchDebugGrantUnavailable, release_workbench_debug_grant
from nexent.core.concurrency import run_blocking
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.lifecycle.capacity import runtime_capacity_code, runtime_capacity_response
from runtime.agentos.conversation.confirmation import confirm_conversation
from runtime.agentos.conversation.preparation import first_turn_error_code, prepare_conversation
from runtime.agentos.conversation.projection import project_conversation
from runtime.agentos.conversation.resume import resolve_cursorless_plan
from runtime.agentos.debug.preparation import prepare_debug_conversation
from runtime.agentos.lifecycle.ephemeral import open_ephemeral_run
from runtime.agentos.conversation.legacy_replay import resume_legacy_run
from runtime.agentos.prepared.run import start_prepared_run
from runtime.agentos.lifecycle.commands import resume_run

logger = logging.getLogger(__name__)


async def sign_outputs(task, artifacts):
    return await run_blocking(
        task, enrich_file_uploads_with_presigned_urls, artifacts, lane="control-io", owner="runtime",
    )


async def _reject_turn(reference, actor, *, error_code=None):
    options = {"lane": "control-io"}
    if error_code is not None:
        options = {"lane": "run-finalization", "error_code": error_code}
    try:
        await run_blocking(
            "agentos-reject-prepared-turn", reject_unconfirmed_turn, reference, actor.user_id, actor.tenant_id,
            owner="runtime", **options,
        )
    except (AdmissionScopeError, SQLAlchemyError, ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        logger.warning("Deferred rejected conversation cleanup run_id=%s error=%s",
                       reference.run_id, type(exc).__name__)


async def open_conversation(payload: CompatibilityConversationRun, actor: ServicePrincipal) -> Response:
    staged = await prepare_conversation(payload, actor)
    if isinstance(staged, Response):
        return staged

    return await open_staged_conversation(staged, actor)


async def admit_staged_conversation(staged, actor: ServicePrincipal) -> PreparedTurn | Response:
    """Admit and confirm a saved turn before exposing a live journal."""
    snapshot = staged.snapshot
    reference = AgentRunReference(conversation_id=snapshot.conversation_id, run_id=snapshot.run_id)
    workbench_skills = getattr(staged, "_workbench_skills", ())
    try:
        admitted = await start_prepared_run(snapshot, actor, **({"workbench_skills": workbench_skills} if workbench_skills else {}))
    except (AgentRunConcurrencyExceededError, ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        await _reject_turn(reference, actor, error_code=runtime_capacity_code(exc))
        return runtime_capacity_response(exc, run_id=reference.run_id)
    except HTTPException as exc:
        code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
        if exc.status_code in {400, 401, 403, 404, 409, 413, 422, 429} or (
            exc.status_code == 503 and code in {"AGENTOS_EVENT_STORE_UNAVAILABLE", "AGENTOS_SANDBOX_OWNERSHIP_UNKNOWN"}
        ):
            await _reject_turn(reference, actor, error_code=first_turn_error_code(exc))
        headers = {**(exc.headers or {}), "X-AgentOS-Run-ID": reference.run_id}
        if exc.status_code == 409:
            headers["X-Stream-Status"] = "conflict"
        exc.headers = headers
        raise
    if admitted != reference:
        raise RuntimeServiceUnavailableError("Runtime admitted a different conversation run")

    try:
        confirmed = await confirm_conversation(reference, actor)
    except (ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        return runtime_capacity_response(exc, run_id=reference.run_id)
    if confirmed.reference != reference:
        raise RuntimeServiceUnavailableError("Confirmed a different conversation run")

    return confirmed


async def open_staged_conversation(
    staged, actor, *, include_journal_controls=True, complete_answer=False,
) -> Response:
    confirmed = await admit_staged_conversation(staged, actor)
    if isinstance(confirmed, Response):
        return confirmed
    reference = confirmed.reference
    snapshot = staged.snapshot
    cursor = AgentResume(**reference.model_dump())
    try:
        upstream = await resume_run(cursor, actor)
    except (ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        return runtime_capacity_response(exc, run_id=reference.run_id)

    response = present_public_resume(
        upstream, cursor, actor.user_id, on_terminal=partial(project_conversation, reference, actor), created=staged.created,
        opening_events=staged.opening_events, sign_outputs=sign_outputs, agent_core=NEXENT_AGENT_CORE,
        include_journal_controls=include_journal_controls, complete_answer=complete_answer,
    )
    response.headers["conversation_id"] = str(reference.conversation_id)
    if include_journal_controls:
        response.headers["run_id"] = reference.run_id
    response.headers["Cache-Control"] = "no-store"
    if confirmed.source_user_message_id is not None:
        response.headers["X-User-Message-Id"] = str(confirmed.source_user_message_id)
        response.headers["X-User-Message-Index"] = str(confirmed.message_index - 1)
    if staged.workbench_version is not None:
        response.headers["X-Workbench-Config-Version"] = str(staged.workbench_version)
    if snapshot.runtime_metadata_version is not None:
        response.headers["X-Runtime-Metadata-Version"] = str(snapshot.runtime_metadata_version)
    return response


async def resume_conversation(cursor: AgentResume, actor: ServicePrincipal) -> Response:
    upstream = await resume_run(cursor, actor)
    reference = AgentRunReference(conversation_id=cursor.conversation_id, run_id=cursor.run_id)
    replay = None
    if cursor.after_event_id is not None and NEXENT_AGENT_CORE == "jiuwen":
        replay = partial(resume_run, cursor.model_copy(update={"after_event_id": None}), actor)
    return present_public_resume(
        upstream, cursor, actor.user_id, replay_from_start=replay, sign_outputs=sign_outputs,
        on_terminal=partial(project_conversation, reference, actor), agent_core=NEXENT_AGENT_CORE,
    )


async def resume_cursorless_conversation(payload: AgentLegacyResume, actor: ServicePrincipal) -> Response:
    plan = await resolve_cursorless_plan(payload.conversation_id, actor)
    if plan.kind == "empty":
        return JSONResponse({"status": None, "message": "Stream already None: no_assistant_message"})
    if plan.kind == "settled":
        return JSONResponse({"status": plan.status, "message": f"Stream already {plan.status}: backend_{plan.status}"})
    if plan.kind == "pending":
        return JSONResponse({"status": "streaming", "message": "Waiting for Runtime admission"})
    if plan.kind == "fallback":
        return await resume_legacy_run(payload, actor)

    cursor = plan.cursor
    if cursor is None or cursor.conversation_id != payload.conversation_id:
        raise RuntimeServiceUnavailableError("Resolved a different conversation run")
    if plan.kind == "prepared":
        upstream = await resume_run(cursor, actor)
        reference = AgentRunReference(conversation_id=cursor.conversation_id, run_id=cursor.run_id)
        response = present_public_resume(
            upstream, cursor, actor.user_id, on_terminal=partial(project_conversation, reference, actor),
            sign_outputs=sign_outputs, agent_core=NEXENT_AGENT_CORE,
        )
        response.headers["conversation_id"] = str(cursor.conversation_id)
        response.headers["run_id"] = cursor.run_id
        response.headers["X-Stream-Status"] = "resumed"
        return response

    try:
        upstream = await resume_run(cursor, actor)
    except HTTPException as exc:
        if exc.status_code not in {404, 410, 503}:
            raise
        return await resume_legacy_run(payload, actor)
    try:
        count = int(upstream.headers.get(REPLAY_COUNT_HEADER, "-1"))
    except ValueError:
        count = -1
    if count >= 0 and plan.last_unit is not None and upstream.headers.get("X-AgentOS-Run-ID") == cursor.run_id:
        return present_legacy_journal(upstream, cursor.run_id, plan.last_unit, count)
    if upstream.background is not None:
        await upstream.background()
    return await resume_legacy_run(payload, actor)


async def open_debug_conversation(
    payload: CompatibilityConversationRun, actor: ServicePrincipal, request: Request, conversation_id: int | None,
) -> Response:
    prepared = await prepare_debug_conversation(payload, actor)
    keep_grant = False
    try:
        response = await open_ephemeral_run(request, prepared.snapshot, actor)
        keep_grant = response.status_code == 200 and prepared.preserve_image_grant
        public = present_ephemeral_stream(
            response, actor.user_id, prepared.snapshot.run_id, sign_outputs=sign_outputs,
            opening_events=prepared.opening_events,
            stream_session=getattr(response, "consume", nullcontext),
        )
        if public.status_code == 200 and conversation_id is not None:
            public.headers["conversation_id"] = str(conversation_id)
        return public
    finally:
        if prepared.grant is not None and not keep_grant:
            with CancelScope(shield=True):
                try:
                    await run_blocking(
                        "release-workbench-debug-grant", release_workbench_debug_grant, prepared.grant, actor,
                        lane="control-io", owner="runtime",
                    )
                except (RedisError, ValueError, WorkbenchDebugGrantUnavailable,
                        ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
                    logger.warning("Workbench debug grant will expire run_id=%s error=%s",
                                   prepared.snapshot.run_id, type(exc).__name__)
