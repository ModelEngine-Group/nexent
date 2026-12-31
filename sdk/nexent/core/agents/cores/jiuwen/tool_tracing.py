# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Keep the Jiuwen metadata binding at its adapter boundary."""

from nexent.core.agents.resources.tool_tracing import record_tool_result as record_tool_result
from nexent.core.agents.resources.tool_tracing import tool_execution_trace as _trace
from nexent.monitor import get_agent_monitoring_context


def tool_execution_trace(manager_factory, name, agent_name, attributes, **options):
    return _trace(
        manager_factory, name, agent_name, attributes, metadata_provider=get_agent_monitoring_context, **options,
    )
