# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Owner-only read-only archiving of hosted Agent conversations."""

from fastapi import APIRouter, HTTPException, Response
from gateway.identity.context import trusted_identity
from nexent.core.concurrency import run_blocking

from infrastructure.rdb.agent_execution import ActiveExecutionError
from infrastructure.rdb.hosted_session_archive import hosted_session_status

router = APIRouter(prefix="/agent")


async def _session_status(agent_id, conversation_id, response, *, archive):
    identity = trusted_identity()
    if identity is None or identity["kind"] != "session":
        raise HTTPException(401, detail="Unauthorized")
    response.headers["Cache-Control"] = "no-store"
    try:
        return await run_blocking(
            "hosted-session-archive" if archive else "hosted-session-status", hosted_session_status,
            identity["tenant_id"], identity["user_id"], agent_id, conversation_id,
            archive=archive, lane="control-io", owner="runtime",
        )
    except KeyError as exc:
        raise HTTPException(404, detail={"code": "hosted_session_unavailable"}) from exc
    except ActiveExecutionError as exc:
        raise HTTPException(409, detail={"code": "hosted_session_busy"}) from exc


@router.get("/{agent_id}/hosted_sessions/{conversation_id}")
async def status(agent_id: int, conversation_id: int, response: Response):
    return await _session_status(agent_id, conversation_id, response, archive=False)


@router.post("/{agent_id}/hosted_sessions/{conversation_id}/archive")
async def archive(agent_id: int, conversation_id: int, response: Response):
    return await _session_status(agent_id, conversation_id, response, archive=True)
