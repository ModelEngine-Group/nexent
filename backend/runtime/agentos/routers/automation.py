# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Inspect persisted automation bindings for signed Management requests."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from agentos.ingress.automation import AutomationCapabilityQuery, CapabilityResolution
from agentos.protocol import BODY_KEY, PRINCIPAL_KEY, AgentOperation
from contracts.errors.exceptions import AutomationCapabilityNotReadyError
from runtime.agentos.automation.capabilities import resolve_agent_capabilities


def create_automation_router() -> APIRouter:
    router = APIRouter()

    @router.post(AgentOperation.AUTOMATION_CAPABILITIES.value, include_in_schema=False)
    async def capabilities(request: Request) -> CapabilityResolution:
        actor = request.scope.get(PRINCIPAL_KEY)
        if actor is None:
            raise HTTPException(status_code=401, detail={"code": "AGENTOS_UNAUTHORIZED"})
        try:
            query = AutomationCapabilityQuery.model_validate_json(request.scope[BODY_KEY])
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"}) from exc

        try:
            return await resolve_agent_capabilities(
                query.agent_id, actor.tenant_id, actor.user_id, query.instruction,
                version_no=query.version_no, model_id=query.model_id,
            )
        except AutomationCapabilityNotReadyError as exc:
            raise HTTPException(status_code=409, detail={"code": "AUTOMATION_CAPABILITY_NOT_READY"}) from exc

    return router
