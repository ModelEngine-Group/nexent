# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Cancel a scoped Management-owned creator stream."""

from fastapi import APIRouter, HTTPException, Request

from agentos.protocol import CreatorRunStop, CreatorRunStopResult, ManagementOperation
from management.api.system.agentos_request import read_agentos_callback
from management.services.conversation.creator.runtime import stop_owned_creator

router = APIRouter()


@router.post(ManagementOperation.CREATOR_RUN_STOP.value, response_model=CreatorRunStopResult, include_in_schema=False)
async def stop_creator_run(request: Request):
    payload, actor = await read_agentos_callback(request, ManagementOperation.CREATOR_RUN_STOP, CreatorRunStop)
    try:
        stopped = await stop_owned_creator(payload, actor)
    except PermissionError as exc:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"}) from exc
    return CreatorRunStopResult(cancellation_requested=stopped)
