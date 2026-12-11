# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed AgentOS deployment and diagnostics endpoint."""

from contracts.agentos import BODY_KEY, PRINCIPAL_KEY, AgentOperation
from contracts.constants import environment
from contracts.hosted_agent import HostedDeploymentCommand, HostedHealthQuery
from fastapi import APIRouter, Request
from pydantic import ValidationError
from runtime.hosted.service import io
from starlette.responses import JSONResponse

from infrastructure.rdb import hosted_runtime as store
from infrastructure.rdb.hosted_health import deployment_health


def create_hosted_router():
    router = APIRouter()

    @router.post(AgentOperation.HOSTED_HEALTH.value, include_in_schema=False)
    async def health(request: Request):
        actor = request.scope.get(PRINCIPAL_KEY)
        if actor is None:
            return JSONResponse({"code": "AGENTOS_UNAUTHORIZED"}, status_code=401)
        try:
            query = HostedHealthQuery.model_validate_json(request.scope[BODY_KEY])
        except ValidationError:
            return JSONResponse({"code": "AGENTOS_INVALID_REQUEST"}, status_code=422)
        result = await io("list-health", deployment_health, actor.tenant_id, query.agent_id, query.deployment_ids)
        return {"items": result}

    @router.post(AgentOperation.HOSTED_OPERATION.value, include_in_schema=False)
    async def perform(request: Request):
        actor = request.scope.get(PRINCIPAL_KEY)
        if actor is None:
            return JSONResponse({"code": "AGENTOS_UNAUTHORIZED"}, status_code=401)
        if not environment.HOSTED_AGENTS_ENABLED:
            return JSONResponse({"code": "HOSTED_DISABLED"}, status_code=503)
        try:
            command = HostedDeploymentCommand.model_validate_json(request.scope[BODY_KEY])
            command.deployment.verify_artifact_owner(actor.tenant_id)
            if command.action not in {"status", "test_stop", "test_events"}:
                await io("accept", store.accept_operation, command, actor)
            return await io("read-operation", store.read_operation, command, actor)
        except ValidationError:
            return JSONResponse({"code": "AGENTOS_INVALID_REQUEST"}, status_code=422)
        except (PermissionError, KeyError):
            return JSONResponse({"code": "HOSTED_OPERATION_NOT_FOUND"}, status_code=404)
        except ValueError:
            return JSONResponse({"code": "HOSTED_OPERATION_CONFLICT"}, status_code=409)

    return router
