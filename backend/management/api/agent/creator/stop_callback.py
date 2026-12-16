# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Cancel a scoped Management-owned creator stream."""

from fastapi import APIRouter, HTTPException, Request

from contracts.agentos import CreatorRunStop, CreatorRunStopResult, ManagementOperation
from contracts.constants import environment
from infrastructure.rdb.agent_execution import active_creator_owner
from infrastructure.rdb.conversation_state import conversation_belongs_to
from management.api.system.agentos_request import read_agentos_callback
from management.services.conversation.creator.runtime import stop_creator
from nexent.core.concurrency import run_blocking

router = APIRouter()


@router.post(ManagementOperation.CREATOR_RUN_STOP.value, response_model=CreatorRunStopResult, include_in_schema=False)
async def stop_creator_run(request: Request):
    payload, actor = await read_agentos_callback(request, ManagementOperation.CREATOR_RUN_STOP, CreatorRunStop)
    owned = await run_blocking(
        "creator-stop-owner", conversation_belongs_to, payload.conversation_id, user_id=actor.user_id,
        tenant_id=actor.tenant_id, lane="control-io", owner="management",
    )
    if not owned:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"})
    generation = payload.generation
    if environment.NEXENT_RECOVERY_MODE == "fixed_replicas":
        try:
            target = await run_blocking(
                "verify-creator-generation", active_creator_owner, payload.conversation_id, actor.user_id, actor.tenant_id,
                lane="control-io", owner="management",
            )
        except PermissionError as exc:
            raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"}) from exc
        if target is None or target[0] != "management" or (generation and target[1] != generation):
            return CreatorRunStopResult(cancellation_requested=False)
        generation = target[1]
    stopped = await stop_creator(payload.conversation_id, actor.user_id, generation)
    return CreatorRunStopResult(cancellation_requested=stopped)
