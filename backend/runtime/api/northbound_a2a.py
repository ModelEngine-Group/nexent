# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Runtime ingress for public A2A REST and JSON-RPC methods."""

import json
from contextlib import aclosing
from typing import Annotated, Any

from contracts.a2a import JSONRPCRequest
from contracts.errors.exceptions import (
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
)
from contracts.northbound_a2a import NorthboundA2APrepare, NorthboundA2ATask
from fastapi import APIRouter, Header, HTTPException, Request
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.a2a_ingress import get_task, send_message, stream_message
from runtime.agentos.a2a_preparation import prepare_northbound_a2a
from runtime.api.northbound_chat import _identity
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse, Response, StreamingResponse

from infrastructure.web.server.agentos_lifecycle import run_until_disconnect
from infrastructure.agent_output.stream import ClosingStreamingResponse

router = APIRouter(prefix="/nb/a2a")
_STREAM_HEADERS = {"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"}
_REST_FAILURE = {
    "statusUpdate": {
        "taskId": "",
        "status": {"state": "TASK_STATE_FAILED", "message": "An internal error occurred while processing the stream."},
    },
}
_RPC_ERRORS = {
    "A2A_ENDPOINT_NOT_FOUND": (-32601, "Endpoint not found"),
    "A2A_TASK_NOT_FOUND": (-32001, "Task not found"),
    "A2A_UNSUPPORTED_OPERATION": (-32004, "Unsupported operation"),
}


def _rpc_result(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _rpc_error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _run_headers(prepared):
    return {"X-AgentOS-Run-ID": prepared.snapshot.run_id} if prepared.snapshot is not None else {}


async def _prepare(actor, endpoint_id, message, token_id, *, streaming=False):
    payload = NorthboundA2APrepare(endpoint_id=endpoint_id, message=message, token_id=token_id, streaming=streaming)
    return await prepare_northbound_a2a(payload, actor)


def _stream_response(request, endpoint_id, prepared, actor, wrap):
    async def frames():
        async with aclosing(stream_message(request, endpoint_id, prepared, actor)) as events:
            async for event in events:
                yield f"data: {json.dumps(wrap(event))}\n\n"

    return ClosingStreamingResponse(
        frames(), media_type="text/event-stream", headers={**_STREAM_HEADERS, **_run_headers(prepared)},
    )


def _stream_failure(error):
    return StreamingResponse(
        iter((f"data: {json.dumps(error)}\n\n",)), media_type="text/event-stream", headers=_STREAM_HEADERS,
    )


@router.post("/{endpoint_id}/message:send")
async def rest_message_send(
    endpoint_id: str, message: dict[str, Any], request: Request,
    a2a_version: Annotated[str | None, Header(alias="A2A-Version")] = None,
):
    actor, _, token_id = _identity(request)
    try:
        prepared = await _prepare(actor, endpoint_id, message, token_id)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        if detail.get("code") in {"A2A_ENDPOINT_NOT_FOUND", "A2A_ENDPOINT_DISABLED"}:
            raise HTTPException(status_code=exc.status_code, detail=detail.get("message")) from exc
        raise HTTPException(status_code=500, detail="Failed to send message") from exc
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, SQLAlchemyError,
            ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        raise HTTPException(status_code=500, detail="Failed to send message") from exc

    result = await run_until_disconnect(request, send_message(request, endpoint_id, prepared, actor))
    if isinstance(result, Response):
        return result
    return JSONResponse(result, headers=_run_headers(prepared))


@router.post("/{endpoint_id}/message:stream")
async def rest_message_stream(
    endpoint_id: str, message: dict[str, Any], request: Request,
    a2a_version: Annotated[str | None, Header(alias="A2A-Version")] = None,
):
    actor, _, token_id = _identity(request)
    try:
        prepared = await _prepare(actor, endpoint_id, message, token_id, streaming=True)
    except (HTTPException, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, SQLAlchemyError,
            ThreadCapacityExceeded, ThreadQueueTimedOut):
        return _stream_failure(_REST_FAILURE)
    return _stream_response(request, endpoint_id, prepared, actor, lambda event: event)


@router.post("/{endpoint_id}/v1")
async def jsonrpc_handler(
    endpoint_id: str, payload: JSONRPCRequest, request: Request,
    a2a_version: Annotated[str | None, Header(alias="A2A-Version")] = None,
    a2a_extensions: Annotated[str | None, Header(alias="A2A-Extensions")] = None,
):
    actor, _, token_id = _identity(request)
    parameters = payload.params or {}
    headers = {}
    try:
        if payload.method == "GetTask":
            task_id = parameters.get("id")
            if not task_id:
                return JSONResponse(_rpc_error(payload.id, -32603, "Internal error"))
            task = NorthboundA2ATask(endpoint_id=endpoint_id, task_id=str(task_id))
            result = await get_task(task, actor)
        elif payload.method in {"SendMessage", "SendStreamingMessage"}:
            streaming = payload.method == "SendStreamingMessage"
            prepared = await _prepare(actor, endpoint_id, parameters, token_id, streaming=streaming)
            if streaming:
                return _stream_response(
                    request, endpoint_id, prepared, actor, lambda event: _rpc_result(payload.id, event),
                )
            result = await run_until_disconnect(request, send_message(request, endpoint_id, prepared, actor))
            if isinstance(result, Response):
                return result
            headers = _run_headers(prepared)
        else:
            return JSONResponse(_rpc_error(payload.id, -32601, f"Method not found: {payload.method}"))
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        if payload.method == "SendStreamingMessage":
            return _stream_failure(_rpc_error(payload.id, -32603, detail.get("message", "Internal error")))
        code, message = _RPC_ERRORS.get(detail.get("code"), (-32603, "Internal error"))
        return JSONResponse(_rpc_error(payload.id, code, message))
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, SQLAlchemyError,
            ThreadCapacityExceeded, ThreadQueueTimedOut):
        error = _rpc_error(payload.id, -32603, "Internal error")
        return _stream_failure(error) if payload.method == "SendStreamingMessage" else JSONResponse(error)
    return JSONResponse(_rpc_result(payload.id, result), headers=headers)
