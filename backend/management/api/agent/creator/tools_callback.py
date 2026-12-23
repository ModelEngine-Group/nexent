# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Private AgentOS endpoint for NL2Agent resource and draft tools."""

from fastapi import APIRouter, HTTPException, Request
from redis.exceptions import RedisError

from agentos.protocol import MAX_REQUEST_BYTES, ManagementOperation, NL2AgentToolCall
from management.api.system.agentos_request import read_agentos_callback
from management.services.agent.creator.draft_commands import apply_owned_prompt, execute_draft_command
from agentos.ingress.creator import CreatorDraftCommand, CreatorDraftResult, CreatorPromptAction, CreatorPromptActionResult
from contracts.errors.exceptions import AgentDraftEditError
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError
from permission.authorization.nl2agent_tool_scope import NL2AgentToolScopeUnavailable
from management.services.agent.nl2agent.callback import execute_nl2agent_tool

router = APIRouter()
_OPERATION = ManagementOperation.NL2AGENT_TOOL


@router.post(_OPERATION.value, include_in_schema=False)
async def nl2agent_tool(request: Request):
    call, actor = await read_agentos_callback(request, _OPERATION, NL2AgentToolCall, max_bytes=MAX_REQUEST_BYTES)
    try:
        result = await execute_nl2agent_tool(call, actor)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_TOOL_ARGUMENTS"}) from exc
    except (NL2AgentToolScopeUnavailable, RedisError) as exc:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_RUN_SCOPE_UNAVAILABLE"}) from exc
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"})
    return result


@router.post(ManagementOperation.CREATOR_DRAFT_COMMAND.value, include_in_schema=False)
async def draft_command(request: Request) -> CreatorDraftResult:
    call, actor = await read_agentos_callback(
        request, ManagementOperation.CREATOR_DRAFT_COMMAND, CreatorDraftCommand, max_bytes=MAX_REQUEST_BYTES,
    )
    try:
        output = await execute_draft_command(call, actor)
    except (NL2AgentToolScopeUnavailable, RedisError) as exc:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_RUN_SCOPE_UNAVAILABLE"}) from exc
    if output is None:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"})
    return CreatorDraftResult(output=output)


@router.post(ManagementOperation.CONFIRM_CREATOR_PROMPT.value, include_in_schema=False)
async def confirm_prompt(request: Request) -> CreatorPromptActionResult:
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.CONFIRM_CREATOR_PROMPT, CreatorPromptAction, max_bytes=MAX_REQUEST_BYTES,
    )
    scope = ResourceScope(actor.tenant_id, actor.user_id, payload.agent_id, str(payload.conversation_id), payload.run_id)
    if not isinstance(payload.action, str):
        raise HTTPException(status_code=409, detail={"code": "invalid_prompt_action", "retryable": False})
    try:
        return await apply_owned_prompt(
            scope, payload.action, payload.data, resume_confirmation=payload.resume_confirmation,
        )
    except ResourceStateError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "retryable": exc.retryable}) from exc
    except AgentDraftEditError as exc:
        status = {"agent_not_found": 404, "agent_read_only": 403, "agent_deleted": 403}.get(exc.code, 400)
        raise HTTPException(status_code=status, detail={"code": exc.code}) from exc
