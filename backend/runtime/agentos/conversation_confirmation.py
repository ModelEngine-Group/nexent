# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Confirm staged conversation writes at the service that admitted the run."""

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from contracts.agentos import AgentRunReference, AgentStop
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import (
    AppException,
    RuntimeMetadataVersionConflict,
    WorkbenchConfigVersionConflict,
    WorkbenchError,
)
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.agent_admission import AdmissionScopeError
from infrastructure.rdb.conversation_admission_state import (
    PreparedTurn,
    PreparedTurnConflict,
    confirm_admitted_turn,
    reject_unconfirmed_turn,
)
from nexent.core.concurrency import run_blocking
from runtime.agentos.conversation_preparation import first_turn_error_code
from runtime.agentos.resume import stop_run


async def _discard_unbound_run(reference, actor, *, error_code=None):
    try:
        await stop_run(AgentStop(**reference.model_dump(), prevent_start=True), actor)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
    await run_blocking(
        "agentos-reject-unbound-turn", reject_unconfirmed_turn, reference, actor.user_id, actor.tenant_id,
        lane="control-io", owner="runtime", **({"error_code": error_code} if error_code else {}),
    )


async def confirm_conversation(reference: AgentRunReference, actor: ServicePrincipal) -> PreparedTurn:
    try:
        return await _confirm(reference, actor)
    except AdmissionScopeError as exc:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"}) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_ADMISSION_UNAVAILABLE"}) from exc


async def _confirm(reference, actor):
    try:
        confirmed = await run_blocking(
            "agentos-confirm-prepared-turn", confirm_admitted_turn, reference, actor.user_id, actor.tenant_id,
            lane="control-io", owner="runtime",
        )
    except (PreparedTurnConflict, RuntimeMetadataVersionConflict, WorkbenchConfigVersionConflict, WorkbenchError) as exc:
        await _discard_unbound_run(reference, actor, error_code=first_turn_error_code(exc))
        if isinstance(exc, RuntimeMetadataVersionConflict):
            raise AppException(ErrorCode.CHAT_METADATA_VERSION_CONFLICT,
                               details={"current_version": exc.current_version}) from exc
        if isinstance(exc, WorkbenchConfigVersionConflict):
            raise HTTPException(status_code=409, detail={
                "code": "WORKBENCH_CONFIG_VERSION_CONFLICT", "current_version": exc.current_version,
            }) from exc
        if isinstance(exc, WorkbenchError):
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from exc
        raise HTTPException(
            status_code=409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"}, headers={"X-Stream-Status": "conflict"},
        ) from exc
    if confirmed is None:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"})
    return confirmed
