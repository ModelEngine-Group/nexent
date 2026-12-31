# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify and claim a signed public conversation submission."""

from collections.abc import Awaitable, Callable
from functools import partial

from agentos.errors import ConversationRunError
from agentos.northbound.chat import NorthboundChatRequest
from agentos.protocol import CompatibilityConversationRun
from contracts.agent.requests import AgentRequest
from fastapi import HTTPException
from nexent.core.concurrency import run_blocking
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse, Response

from infrastructure.rdb.agent_admission import (
    AdmissionRequestConflict,
    AdmissionScopeError,
    authorize_conversation_dispatch,
    claim_conversation_run,
    conversation_claim_scope,
    conversation_request_fingerprint,
)
from infrastructure.rdb.conversation_state import conversation_belongs_to
from infrastructure.system_configuration.runtime import get_config_snapshot


async def _require_owner(control_io, conversation_id: int, user_id: str, tenant_id: str) -> None:
    if not await control_io(
        "conversation-claim-owner", conversation_belongs_to, conversation_id, user_id=user_id, tenant_id=tenant_id,
    ):
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"})


async def _dispatch_claimed(payload, user_id, tenant_id, dispatch, *, include_claim_headers):
    headers = ({"X-AgentOS-Run-ID": payload.claimed_run_id, "Cache-Control": "no-store"}
               if include_claim_headers else {})
    try:
        response = await dispatch(payload, user_id, tenant_id)
    except ConversationRunError as exc:
        if include_claim_headers:
            exc.claimed_run_id = payload.claimed_run_id
        raise
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **headers}
        raise
    response.headers.update(headers)
    return response


async def submit_conversation(
    payload: CompatibilityConversationRun,
    user_id: str,
    tenant_id: str,
    dispatch: Callable[[CompatibilityConversationRun, str, str], Awaitable[Response]],
    *,
    owner: str,
    include_claim_headers: bool = True,
    northbound_chat: NorthboundChatRequest | None = None,
) -> Response:
    control_io = partial(run_blocking, lane="control-io", owner=owner)
    request = AgentRequest.model_validate(payload.request)
    conversation_id = request.conversation_id
    if payload.idempotency_key is None or payload.resume or request.is_debug or (
        conversation_id is not None and conversation_id <= 0
    ):
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_IDEMPOTENCY_REQUEST"})
    if conversation_id is not None:
        await _require_owner(control_io, conversation_id, user_id, tenant_id)

    scope = conversation_claim_scope(
        user_id, tenant_id, payload.idempotency_key, northbound=payload.invocation == "northbound",
    )
    # Resolved versions and attachment descriptors may change between identical retries.
    options = {}
    if northbound_chat is not None:
        options["retention_seconds"] = int(get_config_snapshot().get("NORTHBOUND_IDEMPOTENCY_TTL_SECONDS"))
        submitted = northbound_chat.model_dump(mode="json")
    else:
        submitted = payload.model_dump(mode="json", exclude={"idempotency_key", "claimed_run_id", "metrics_started_ns"})
    fingerprint = conversation_request_fingerprint(submitted)
    if payload.claimed_run_id is not None:
        try:
            authorized = await control_io(
                "conversation-handoff-scope", authorize_conversation_dispatch,
                scope, fingerprint, payload.claimed_run_id, user_id, tenant_id, consume=False,
            )
        except (SQLAlchemyError, RuntimeError) as exc:
            raise HTTPException(status_code=503, detail={"code": "AGENTOS_ADMISSION_UNAVAILABLE"}) from exc
        if not authorized:
            raise HTTPException(status_code=409, detail={"code": "AGENTOS_ADMISSION_NOT_PENDING"})
        return await _dispatch_claimed(
            payload, user_id, tenant_id, dispatch, include_claim_headers=include_claim_headers,
        )
    try:
        claim = await control_io(
            "conversation-claim", claim_conversation_run, scope, fingerprint, user_id, tenant_id, **options,
        )
    except AdmissionScopeError as exc:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"}) from exc
    except AdmissionRequestConflict as exc:
        raise HTTPException(status_code=409, detail={"code": "AGENTOS_IDEMPOTENCY_CONFLICT"}) from exc
    except (SQLAlchemyError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_ADMISSION_UNAVAILABLE"}) from exc

    headers = {"X-AgentOS-Run-ID": claim.run_id, "Cache-Control": "no-store"}
    if not claim.acquired:
        if northbound_chat is not None and claim.status == "pending":
            raise HTTPException(429, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"}, headers={"Retry-After": "1"})
        if claim.conversation_id is not None:
            if claim.conversation_id != conversation_id:
                await _require_owner(control_io, claim.conversation_id, user_id, tenant_id)
            headers["conversation_id"] = str(claim.conversation_id)
        if claim.status == "pending":
            headers["Retry-After"] = "1"
        status_code = 409 if claim.status == "rejected" else 202
        if northbound_chat is not None and claim.status == "admitted":
            status_code = 200
        return JSONResponse({
            "run_id": claim.run_id,
            "status": claim.status,
            "conversation_id": claim.conversation_id,
            "journal_available": claim.journal_available,
        }, status_code=status_code, headers=headers)

    # Compatibility Runtime binds the conversation and journal before writing headers.
    # A transport failure leaves the claim intact so retry cannot dispatch again.
    return await _dispatch_claimed(
        payload.model_copy(update={"claimed_run_id": claim.run_id}), user_id, tenant_id, dispatch,
        include_claim_headers=include_claim_headers,
    )
