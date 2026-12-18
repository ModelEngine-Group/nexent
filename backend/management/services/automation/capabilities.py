# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from typing import Any, Dict, List

from agentos.errors import RuntimeUpstreamError
from agentos.ingress.automation import AutomationCapabilityQuery, CapabilityResolution
from contracts.constants import environment
from contracts.errors.exceptions import AutomationCapabilityNotReadyError
from infrastructure.agentos_client import AgentOSClient
from infrastructure.automation_capabilities import check_capability_bindings
from web.client import create_httpx_client


async def resolve_agent_capabilities(
    agent_id: int,
    tenant_id: str,
    user_id: str,
    instruction: str,
    version_no: int = 0,
    *,
    model_id: int | None = None,
) -> CapabilityResolution:
    """Ask Runtime to inspect the same persisted bindings it will use at admission."""
    query = AutomationCapabilityQuery(
        agent_id=agent_id, instruction=instruction, version_no=version_no, model_id=model_id,
    )
    client = AgentOSClient(environment.RUNTIME_SERVICE_URL, create_httpx_client)
    try:
        return await client.resolve_automation_capabilities(query, user_id, tenant_id)
    except RuntimeUpstreamError as exc:
        if exc.status_code != 409:
            raise
        raise AutomationCapabilityNotReadyError("Required automation capabilities are not ready.") from exc


async def validate_bindings_available(
    agent_id: int,
    tenant_id: str,
    user_id: str,
    instruction: str,
    bindings: List[Dict[str, Any]],
    version_no: int = 0,
    *,
    model_id: int | None = None,
) -> Dict[str, Any]:
    resolution = await resolve_agent_capabilities(
        agent_id, tenant_id, user_id, instruction, version_no, model_id=model_id,
    )
    return check_capability_bindings(resolution, bindings)
