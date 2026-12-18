# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Admit a signed A2A message and compile its published Agent in Runtime."""

import logging
from uuid import uuid4

from contracts.integration.a2a import A2AExecutionContext
from contracts.agent.requests import AgentRequest
from agentos.protocol import PreparedEphemeralRun
from agentos.northbound.a2a import NorthboundA2APrepare, NorthboundA2APrepared
from agentos.runtime_metadata import strip_reserved_runtime_metadata_fields
from fastapi import HTTPException
from nexent.core.concurrency import run_blocking
from runtime.agentos.prepared.persisted_agent import compile_persisted_snapshot

from nexent.core.agents.prompt.context_inputs import prepend_current_time
from contracts.integration.a2a_messages import a2a_agent_adapter as adapter
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.a2a_execution_records import read_published_a2a_endpoint
from infrastructure.rdb.a2a_task_records import (
    A2ATaskTerminalError,
    A2ATaskUnavailableError,
    record_inbound_message,
)

logger = logging.getLogger(__name__)
_PREPARATION_FAILURE = "Agent resources could not be prepared for AgentOS"


async def prepare_northbound_a2a(payload: NorthboundA2APrepare, actor: ServicePrincipal) -> NorthboundA2APrepared:
    return await run_blocking(
        "northbound-a2a-preparation", _prepare_northbound_a2a, payload, actor,
        lane="control-io", owner="runtime",
    )


def _prepare_northbound_a2a(payload: NorthboundA2APrepare, actor: ServicePrincipal) -> NorthboundA2APrepared:
    endpoint_id = payload.endpoint_id
    endpoint = read_published_a2a_endpoint(endpoint_id, actor.tenant_id)
    if endpoint is None:
        raise HTTPException(404, detail={"code": "A2A_ENDPOINT_NOT_FOUND", "message": f"Endpoint {endpoint_id} not found"})
    if not endpoint["is_enabled"]:
        raise HTTPException(503, detail={
            "code": "A2A_ENDPOINT_DISABLED", "message": f"A2A Server not enabled for endpoint {endpoint_id}",
        })
    version = endpoint["version"]
    if not isinstance(version, str) or not version.isascii() or not version.isdecimal() or int(version) <= 0:
        raise HTTPException(404, detail={
            "code": "A2A_ENDPOINT_NOT_FOUND",
            "message": "A2A endpoint has no valid published version; publish it as A2A first",
        })

    parsed = adapter.parse_a2a_message(payload.message)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("message", {}), dict):
        raise HTTPException(400, detail={"code": "A2A_INVALID_MESSAGE"})
    try:
        metadata = adapter.extract_runtime_metadata(parsed)
    except ValueError as exc:
        raise HTTPException(400, detail={"code": "A2A_INVALID_MESSAGE"}) from exc
    try:
        task_id, context_id, is_complex = record_inbound_message(
            endpoint_id, actor.tenant_id, actor.user_id, parsed, force_task=payload.streaming,
        )
    except A2ATaskUnavailableError as exc:
        raise HTTPException(404, detail={"code": "A2A_TASK_NOT_FOUND"}) from exc
    except A2ATaskTerminalError as exc:
        raise HTTPException(409, detail={"code": "A2A_UNSUPPORTED_OPERATION"}) from exc

    try:
        context = A2AExecutionContext(
            task_id=task_id or "simple", endpoint_id=endpoint_id, token_id=payload.token_id,
            user_id=actor.user_id, tenant_id=actor.tenant_id, correlation_id=payload.message.get("correlationId"),
            metadata=metadata, is_debug=True,
        )
        request = adapter.build_agent_request(parsed, context, endpoint["agent_id"])
        req = AgentRequest(
            agent_id=request["agent_id"], version_no=int(version), query=request["query"],
            history=request["history"], is_debug=True,
            metadata=metadata if "metadata" in parsed.get("message", {}) else None,
        )
        compiled = compile_persisted_snapshot(
            req.agent_id, req.version_no, prepend_current_time(req.query, None, language="zh"), actor,
            history=req.history, metadata=req.metadata,
        )
        snapshot = PreparedEphemeralRun(
            **compiled.model_dump(exclude={"conversation_id"}), run_id=uuid4().hex,
            runtime_metadata=strip_reserved_runtime_metadata_fields(req.metadata),
        )
    except Exception as exc:  # noqa: BLE001 - An admitted task still needs a terminal result.
        logger.warning("Inbound A2A snapshot preparation failed for endpoint %s: %s", endpoint_id, type(exc).__name__)
        return NorthboundA2APrepared(
            error=_PREPARATION_FAILURE, task_id=task_id, context_id=context_id, is_complex=is_complex,
        )
    return NorthboundA2APrepared(snapshot=snapshot, task_id=task_id, context_id=context_id, is_complex=is_complex)
