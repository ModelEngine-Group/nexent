# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Northbound run, replay and stop endpoints served by Runtime."""

import json
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Request
from starlette.responses import JSONResponse, Response

from contracts.agent.requests import reject_legacy_agent_fields
from contracts.errors.exceptions import NorthboundStopInProgressError
from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from agentos.northbound.chat import NorthboundChatPreparation, NorthboundChatRequest
from permission.identity.context import trusted_identity
from infrastructure.agentos_identity import ServicePrincipal
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.lifecycle.capacity import runtime_capacity_response
from runtime.agentos.northbound.ingress import run_northbound_chat, stop_northbound_chat

router = APIRouter(prefix="/nb/v1/chat")


def _identity(request: Request):
    identity = trusted_identity()
    if identity is None or identity["kind"] != "api_key":
        raise HTTPException(status_code=401, detail="Unauthorized: invalid API key")
    return (
        ServicePrincipal(identity["user_id"], identity["tenant_id"]),
        request.headers.get("X-Request-Id") or str(uuid4()),
        identity.get("token_id"),
    )


def _upstream_error(error: RuntimeUpstreamError) -> Response:
    if error.status_code == 401:
        raise HTTPException(status_code=502, detail="Conversation service is unavailable") from error
    return Response(content=error.content, status_code=error.status_code, headers=error.headers)


@router.post("/run", summary="Start a northbound chat run with optional attachments")
async def run_chat(
    chat: NorthboundChatRequest, request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    actor, request_id, token_id = _identity(request)
    try:
        reject_legacy_agent_fields(await request.json())
        return await run_northbound_chat(
            NorthboundChatPreparation(chat=chat, idempotency_key=idempotency_key), actor, request_id, token_id,
        )
    except (ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        return runtime_capacity_response(exc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeUpstreamError as exc:
        return _upstream_error(exc)
    except RuntimeServiceTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except RuntimeServiceUnavailableError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/stop/{conversation_id}")
async def stop_chat_stream(
    request: Request, conversation_id: int,
    meta_data: Annotated[str | None, Query(description="Optional metadata as JSON string")] = None,
):
    actor, request_id, token_id = _identity(request)
    metadata = None
    if meta_data:
        try:
            metadata = json.loads(meta_data)
        except json.JSONDecodeError:
            pass
    try:
        return await stop_northbound_chat(conversation_id, actor, request_id, token_id, metadata)
    except (ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        return runtime_capacity_response(exc)
    except NorthboundStopInProgressError:
        return JSONResponse(
            status_code=409,
            content={"code": "NORTHBOUND_STOP_IN_PROGRESS", "message": "The conversation is still stopping."},
            headers={"Retry-After": "1"},
        )
    except RuntimeUpstreamError as exc:
        return _upstream_error(exc)
    except RuntimeServiceTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except RuntimeServiceUnavailableError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
