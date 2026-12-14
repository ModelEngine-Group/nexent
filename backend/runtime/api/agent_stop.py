# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public Agent cancellation backed by Runtime lifecycle state."""

import re
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response

from redis.exceptions import RedisError, TimeoutError as RedisTimeout
from sqlalchemy.exc import SQLAlchemyError

from contracts.agentos import RUN_ID_PATTERN, AgentStop, CompatibilityStop, CreatorRunStop, DebugRunReference
from contracts.constants import environment
from contracts.errors.exceptions import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from gateway.identity.context import trusted_identity
from infrastructure.agentos_client import management_client
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.agent_execution import RunIdentity, active_creator_owner, request_runtime_creator_stop
from infrastructure.rdb.conversation_state import conversation_belongs_to
from infrastructure.rdb.first_conversation_submission import stop_queued_turn
from infrastructure.redis.run_state import creator_runtime_state_service
from nexent.core.concurrency import run_blocking
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.creator_turn import stop_local_creator
from runtime.agentos.resume import find_active, stop_run

router = APIRouter(prefix="/agent")


@router.get("/stop/{run_id}")
async def stop_conversation(
    run_id: str, response: Response,
    generation: Annotated[str | None, Query(pattern=RUN_ID_PATTERN)] = None,
):
    identity = trusted_identity()
    if identity is None or identity["kind"] != "session":
        raise HTTPException(status_code=401, detail="Unauthorized")
    actor = ServicePrincipal(identity["user_id"], identity["tenant_id"])
    response.headers["Cache-Control"] = "no-store"

    if re.fullmatch(r"debug-[0-9a-f]{32}", run_id):
        return await stop_run(DebugRunReference(run_id=run_id), actor)

    conversation_id = None
    if not re.fullmatch(RUN_ID_PATTERN, run_id):
        if not re.fullmatch(r"[0-9]{1,10}", run_id) or not 0 < int(run_id) <= 2147483647:
            raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"})
        conversation_id = int(run_id)
        stopped = await _stop_legacy_creator(conversation_id, generation, actor)
        if stopped is not None or generation is not None:
            return {
                "status": "success",
                "message": "Run cancellation requested" if stopped else "No active run found",
                "cancellation_requested": bool(stopped),
                "already_stopped": not stopped,
            }
        active = await find_active(CompatibilityStop(conversation_id=conversation_id), actor)
        if active.run_id is None:
            return {"status": "success", "message": "No active run found", "already_stopped": True}
        run_id = active.run_id

    if await run_blocking(
        "first-conversation-stop", stop_queued_turn, actor, run_id, lane="control-io", owner="runtime",
    ):
        return {
            "status": "success", "message": "Run cancellation requested", "run_id": run_id,
            "run_status": "stopped", "cancellation_requested": True,
        }
    state = await stop_run(AgentStop(run_id=run_id, conversation_id=conversation_id), actor)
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


async def _stop_legacy_creator(conversation_id, generation, actor):
    try:
        owned = await run_blocking(
            "creator-stop-owner", conversation_belongs_to, conversation_id, user_id=actor.user_id,
            tenant_id=actor.tenant_id, lane="control-io", owner="runtime",
        )
        if not owned:
            raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"})
        if environment.NEXENT_RECOVERY_MODE == "fixed_replicas":
            target = await run_blocking(
                "creator-stop-generation", active_creator_owner, conversation_id, actor.user_id, actor.tenant_id,
                lane="control-io", owner="runtime",
            )
            if target is None:
                return None
            owner, active_id = target
            if generation is not None and generation != active_id:
                return False
            generation = active_id
            if owner == "management":
                result = await management_client().stop_creator_run(
                    CreatorRunStop(conversation_id=conversation_id, generation=active_id),
                    actor.user_id, actor.tenant_id,
                )
                return result.cancellation_requested
        if not creator_runtime_state_service.enabled:
            stopped = stop_local_creator(conversation_id, actor, generation)
            if stopped is not None:
                return stopped
        stopped = await run_blocking(
            "creator-stop", creator_runtime_state_service.cancel_creator_run,
            actor.user_id, conversation_id, generation, lane="control-io", owner="runtime",
        )
        if stopped and generation is not None and environment.NEXENT_RECOVERY_MODE == "fixed_replicas":
            await run_blocking(
                "creator-record-stop", request_runtime_creator_stop,
                RunIdentity(actor.tenant_id, actor.user_id, conversation_id, generation), lane="control-io", owner="runtime",
            )
        return stopped
    except PermissionError as exc:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"}) from exc
    except RuntimeUpstreamError as exc:
        if exc.status_code in (403, 404):
            raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"}) from exc
        raise HTTPException(status_code=503, detail="Creator state is unavailable") from exc
    except (RedisTimeout, RuntimeServiceTimeoutError) as exc:
        raise HTTPException(status_code=504, detail="Creator state timed out") from exc
    except (SQLAlchemyError, RedisError, RuntimeServiceUnavailableError, ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        raise HTTPException(status_code=503, detail="Creator state is unavailable") from exc
