# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public conversation streaming facade backed by signed AgentOS calls."""

import re
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.responses import Response
from nexent.core.models.capacity_resolver import ProviderCapabilityUnknown
from web.server.request_context import ConversationRunRoute

from contracts.agent.requests import AgentRequest
from agentos.protocol import (
    EVENT_ID_PATTERN, IDEMPOTENCY_KEY_PATTERN, RUN_ID_PATTERN, AgentResume, AgentStop, CompatibilityConversationRun,
)
from contracts.errors.codes import ErrorCode
from contracts.errors.domain import domain_error_body
from contracts.errors.exceptions import (
    AgentNotFoundError,
    AppException,
    ForbiddenError,
    RunModelControlsError,
    SnapshotCompilationError,
    UnauthorizedError,
    UnknownMCPArgumentOverrideError,
    ValidationError,
)
from management.api.system.agentos_request import conversation_http_error
from agentos.errors import ConversationRunError, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from management.services.agent.runtime.client import (
    forward_active_run, forward_conversation_resume, forward_conversation_run, forward_debug_stop, forward_scoped_stop,
)
from permission.authentication.session import get_current_user_id
from web.server.request_context import get_request_id
from web.server.language import get_user_language

router = APIRouter(prefix="/agent", route_class=ConversationRunRoute)


@router.post("/run")
async def run_conversation(
    agent_request: AgentRequest,
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    resume: bool = False,
    run_id: Annotated[str | None, Query(pattern=RUN_ID_PATTERN)] = None,
    after_event_id: Annotated[str | None, Query(pattern=EVENT_ID_PATTERN)] = None,
    idempotency_key: Annotated[str | None, Header(pattern=IDEMPOTENCY_KEY_PATTERN)] = None,
):
    metrics_started_ns = getattr(request.state, "metrics_started_ns", None)
    try:
        user_id, tenant_id = get_current_user_id(authorization)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail="Unauthorized") from exc

    if idempotency_key is not None and (resume or agent_request.is_debug):
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_IDEMPOTENCY_REQUEST"})

    try:
        if run_id is not None or after_event_id is not None:
            conversation_id = agent_request.conversation_id
            if not resume or run_id is None or not conversation_id or conversation_id <= 0 or agent_request.is_debug:
                raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_RESUME_REQUEST"})
            cursor = AgentResume(conversation_id=conversation_id, run_id=run_id, after_event_id=after_event_id)
            return await forward_conversation_resume(cursor, user_id, tenant_id)

        timezone = request.headers.get("x-user-timezone")
        payload = CompatibilityConversationRun(
            request=agent_request.model_dump(mode="json", exclude_unset=True),
            resume=resume,
            language=get_user_language(request),
            timezone=timezone if timezone and len(timezone) <= 128 else None,
            idempotency_key=idempotency_key,
        )
        result = await forward_conversation_run(payload, user_id, tenant_id, metrics_started_ns=metrics_started_ns)
        return JSONResponse(result) if isinstance(result, dict) else result
    except AgentNotFoundError as exc:
        body = domain_error_body(exc, get_request_id(request))
        return JSONResponse(status_code=404, content=body)
    except SnapshotCompilationError as exc:
        # An override outside the bound MCP tool declaration is a client input
        # mistake (400). Configuration-class compilation failures
        # (contract/unresolved) mean the pinned agent snapshot no longer
        # matches the live tenant resource registrations (e.g. duplicate MCP
        # servers); surface them as an actionable 409. Infrastructure-class
        # failures (dependency_io/compiler) keep the 500 path.
        if isinstance(exc.__cause__, UnknownMCPArgumentOverrideError):
            raise HTTPException(status_code=400, detail=str(exc.__cause__)) from exc
        if exc.category in ("contract", "unresolved"):
            raise AppException(
                ErrorCode.AGENTSPACE_AGENT_SNAPSHOT_CONFLICT,
                details={
                    "stage": exc.stage,
                    "category": exc.category,
                    "cause": exc.error_type,
                },
            ) from exc
        raise
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail="Unauthorized") from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RunModelControlsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_detail()) from exc
    except ProviderCapabilityUnknown as exc:
        error = RunModelControlsError("model_capacity_not_configured")
        raise HTTPException(status_code=error.status_code, detail=error.to_detail()) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationRunError as exc:
        raise conversation_http_error(exc) from exc
    except RuntimeServiceTimeoutError as exc:
        raise HTTPException(status_code=504, detail="Runtime service timed out") from exc
    except RuntimeServiceUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Runtime service is unavailable") from exc
    except RuntimeUpstreamError as exc:
        return Response(content=exc.content, status_code=exc.status_code, headers=exc.headers)


@router.get("/stop/{run_id}")
async def stop_conversation(
    run_id: str, response: Response, authorization: Annotated[str | None, Header()] = None,
    generation: Annotated[str | None, Query(pattern=RUN_ID_PATTERN)] = None,
):
    response.headers["Cache-Control"] = "no-store"
    try:
        user_id, tenant_id = get_current_user_id(authorization)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail="Unauthorized") from exc

    try:
        if re.fullmatch(r"debug-[0-9a-f]{32}", run_id):
            return await forward_debug_stop(run_id, user_id, tenant_id)

        conversation_id = None
        if not re.fullmatch(RUN_ID_PATTERN, run_id):
            if not re.fullmatch(r"[0-9]{1,10}", run_id) or not 0 < int(run_id) <= 2147483647:
                raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"})
            conversation_id = int(run_id)
            from management.services.conversation.creator.runtime import stop_creator

            creator_stopped = await stop_creator(conversation_id, user_id, generation)
            if creator_stopped is not None or generation is not None:
                return {
                    "status": "success",
                    "message": "Run cancellation requested" if creator_stopped else "No active run found",
                    "cancellation_requested": bool(creator_stopped),
                    "already_stopped": not creator_stopped,
                }
            run_id = await forward_active_run(conversation_id, user_id, tenant_id)
            if run_id is None:
                return {"status": "success", "message": "No active run found", "already_stopped": True}

        state = await forward_scoped_stop(AgentStop(run_id=run_id, conversation_id=conversation_id), user_id, tenant_id)
        result = {
            "status": "success",
            "message": "Run cancellation requested" if state.cancellation_requested else "Run has already ended",
            "run_id": state.run_id,
            "run_status": state.status,
            "cancellation_requested": state.cancellation_requested,
        }
        if not state.cancellation_requested:
            result["already_stopped"] = True
        return result
    except ConversationRunError as exc:
        raise conversation_http_error(exc) from exc
    except RuntimeServiceTimeoutError as exc:
        raise HTTPException(status_code=504, detail="Runtime service timed out") from exc
    except RuntimeServiceUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Runtime service is unavailable") from exc
    except RuntimeUpstreamError as exc:
        return Response(content=exc.content, status_code=exc.status_code, headers=exc.headers)
