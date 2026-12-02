# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public automation execution controls owned by Runtime."""

import asyncio
import logging

from anyio import CancelScope
from fastapi import APIRouter, HTTPException
from starlette.responses import Response

from contracts.automation import AutomationResponse
from contracts.automation_ingress import AutomationRunCancellation
from contracts.errors.exceptions import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from gateway.identity.context import trusted_identity
from infrastructure.agentos_identity import ServicePrincipal
from runtime.agentos.conversation_ingress import _management_client
from runtime.agentos.resume import stop_run

router = APIRouter(prefix="/agent/automations")
logger = logging.getLogger(__name__)


@router.post("/runs/{run_id}/cancel", response_model=AutomationResponse)
async def cancel_automation_run(run_id: int, response: Response):
    identity = trusted_identity()
    if identity is None or identity["kind"] != "session":
        raise HTTPException(status_code=401, detail="Unauthorized")
    actor = ServicePrincipal(identity["user_id"], identity["tenant_id"])
    manager = _management_client()
    try:
        with CancelScope(shield=True):
            result = await manager.cancel_automation_run(
                AutomationRunCancellation(run_id=run_id), actor.user_id, actor.tenant_id,
            )
            if result.stop is not None:
                try:
                    await asyncio.wait_for(stop_run(result.stop, actor), timeout=3)
                except (HTTPException, TimeoutError):
                    logger.warning("Unable to stop automation run_id=%s", result.stop.run_id)
        if isinstance(execution_id := result.run.get("runtime_run_id"), str):
            response.headers["X-AgentOS-Run-ID"] = execution_id
        return AutomationResponse(data=result.run)
    except RuntimeUpstreamError as exc:
        if exc.status_code == 401:
            raise HTTPException(status_code=503, detail="Automation service is unavailable") from exc
        return Response(content=exc.content, status_code=exc.status_code, headers=exc.headers)
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError) as exc:
        raise HTTPException(status_code=503, detail="Automation service is unavailable") from exc
