# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public conversation run and replay endpoints owned by Runtime."""

import re
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from nexent.core.models.capacity_resolver import ProviderCapabilityUnknown
from starlette.responses import Response

from contracts.agent import AgentRequest
from contracts.agentos import (
    EVENT_ID_PATTERN,
    IDEMPOTENCY_KEY_PATTERN,
    RUN_ID_PATTERN,
    AgentLegacyResume,
    AgentResume,
    CompatibilityConversationRun,
)
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.errors.domain import domain_error_body
from contracts.errors.exceptions import (
    AgentNotFoundError,
    ForbiddenError,
    RunModelControlsError,
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
    ValidationError,
)
from backend.http.server.request_context import ConversationRunRoute, get_request_id
from gateway.identity.context import trusted_identity
from infrastructure.agentos_identity import ServicePrincipal
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.capacity import runtime_capacity_response
from runtime.agentos.conversation_ingress import (
    open_conversation,
    open_debug_conversation,
    resume_conversation,
    resume_cursorless_conversation,
)

from runtime.agentos.first_conversation import first_submission_status, is_first_key, open_first_conversation

router = APIRouter(prefix="/agent", route_class=ConversationRunRoute)


@router.get("/run/submission")
async def read_first_submission(
    idempotency_key: Annotated[str, Header(pattern=IDEMPOTENCY_KEY_PATTERN)],
):
    identity = trusted_identity()
    if identity is None or identity["kind"] != "session":
        raise HTTPException(status_code=401, detail="Unauthorized")
    if not is_first_key(idempotency_key) and not re.fullmatch(r"turn-[0-9a-f]{32}", idempotency_key):
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_SUBMISSION_NOT_FOUND"})
    receipt = await first_submission_status(
        ServicePrincipal(identity["user_id"], identity["tenant_id"]), idempotency_key,
    )
    public = {key: receipt[key] for key in ("conversation_id", "run_id", "status", "title") if key in receipt}
    if receipt["status"] in ("stopped", "failed") and receipt.get("configuration_saved") is True:
        public["configuration_saved"] = True
    if receipt["status"] == "failed" and receipt.get("error_code"):
        public["error_code"] = receipt["error_code"]
    return JSONResponse(public, headers={"Cache-Control": "no-store"})


@router.post("/run")
async def run_conversation(
    agent_request: AgentRequest,
    request: Request,
    resume: bool = False,
    run_id: Annotated[str | None, Query(pattern=RUN_ID_PATTERN)] = None,
    after_event_id: Annotated[str | None, Query(pattern=EVENT_ID_PATTERN)] = None,
    idempotency_key: Annotated[str | None, Header(pattern=IDEMPOTENCY_KEY_PATTERN)] = None,
):
    identity = trusted_identity()
    if identity is None or identity["kind"] != "session":
        raise HTTPException(status_code=401, detail="Unauthorized")
    actor = ServicePrincipal(identity["user_id"], identity["tenant_id"])
    if idempotency_key is not None and (resume or agent_request.is_debug):
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_IDEMPOTENCY_REQUEST"})

    conversation_id = agent_request.conversation_id
    workbench = agent_request.entrypoint == "workbench"
    try:
        if run_id is not None or after_event_id is not None:
            if not resume or run_id is None or not conversation_id or conversation_id <= 0 or agent_request.is_debug:
                raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_RESUME_REQUEST"})
            return await resume_conversation(
                AgentResume(conversation_id=conversation_id, run_id=run_id, after_event_id=after_event_id), actor,
            )
        if resume and (agent_request.is_debug or not conversation_id or conversation_id <= 0):
            raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_RESUME_REQUEST"})
        if workbench and not ENABLE_AGENT_WORKBENCH:
            raise HTTPException(status_code=404, detail={"code": "WORKBENCH_DISABLED"})
        if resume:
            return await resume_cursorless_conversation(
                AgentLegacyResume(conversation_id=conversation_id, workbench=workbench), actor,
            )

        timezone = request.headers.get("x-user-timezone")
        payload = CompatibilityConversationRun(
            request=agent_request.model_dump(mode="json", exclude_unset=True),
            language="en" if request.cookies.get("NEXT_LOCALE") == "en" else "zh",
            timezone=timezone if timezone and len(timezone) <= 128 else None,
            idempotency_key=idempotency_key,
            metrics_started_ns=getattr(request.state, "metrics_started_ns", None) if not agent_request.is_debug else None,
        )
        if agent_request.is_debug:
            return await open_debug_conversation(payload, actor, request, conversation_id)
        if is_first_key(idempotency_key):
            return await open_first_conversation(payload, agent_request, actor)
        return await open_conversation(payload, actor)
    except (ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        return runtime_capacity_response(exc)
    except AgentNotFoundError as exc:
        return JSONResponse(status_code=404, content=domain_error_body(exc, get_request_id(request)))
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ProviderCapabilityUnknown as exc:
        error = RunModelControlsError("model_capacity_not_configured")
        raise HTTPException(status_code=error.status_code, detail=error.to_detail()) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeServiceTimeoutError as exc:
        raise HTTPException(status_code=504, detail="Management service timed out") from exc
    except RuntimeServiceUnavailableError as exc:
        raise HTTPException(status_code=503, detail="Conversation service is unavailable") from exc
    except RuntimeUpstreamError as exc:
        if exc.status_code == 401:
            raise HTTPException(status_code=503, detail="Conversation service is unavailable") from exc
        return Response(content=exc.content, status_code=exc.status_code, headers=exc.headers)
