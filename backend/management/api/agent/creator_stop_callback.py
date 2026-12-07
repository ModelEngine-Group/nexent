# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Cancel a scoped Management-owned creator stream."""

from fastapi import APIRouter, HTTPException, Request

from contracts.agentos import CreatorRunStop, CreatorRunStopResult, ManagementOperation
from infrastructure.rdb.conversation_state import conversation_belongs_to
from management.api.agentos_request import read_agentos_callback
from management.services.conversation.creator_runtime import stop_creator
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
    stopped = await stop_creator(payload.conversation_id, actor.user_id, payload.generation)
    return CreatorRunStopResult(cancellation_requested=stopped)
