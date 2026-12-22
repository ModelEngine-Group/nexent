# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compile a analysis-tool trial in Management and execute it through AgentOS."""

from uuid import uuid4

from agentos.protocol import AgentToolInvocation, EvaluationAnalysisTool
from contracts.constants import environment
from contracts.errors.exceptions import ToolExecutionException
from nexent.core.agents.contracts.config import ToolConfig
from nexent.core.concurrency import run_blocking

from tools.snapshot.analysis import prepare_analysis_tool
from tools.snapshot.compiler import export_analysis_binding
from web.agentos_client import AgentOSClient
from web.client import create_httpx_client


def _binding(name, params, tenant_id):
    kind = EvaluationAnalysisTool(name)
    config = ToolConfig(
        name=kind.value,
        class_name=kind.class_name,
        source="local",
        params=params or {},
    )
    if not prepare_analysis_tool(config, tenant_id):
        raise ToolExecutionException("Unsupported analysis configuration")
    return export_analysis_binding(config)


async def validate_analysis_tool(request, tenant_id, user_id):
    if not tenant_id or not user_id:
        raise ToolExecutionException(
            "Tenant ID and User ID are required for analysis validation"
        )
    binding = await run_blocking(
        "compile-analysis-tool-trial",
        _binding,
        request.name,
        request.params,
        tenant_id,
        lane="control-io",
        owner="management.services.tool",
    )
    result = await AgentOSClient(
        environment.RUNTIME_SERVICE_URL, create_httpx_client
    ).invoke_tool(
        AgentToolInvocation(
            run_id=uuid4().hex,
            tool=binding,
            inputs=request.inputs or {},
            language=request.language or "en",
        ),
        user_id,
        tenant_id,
    )
    return result.result
