# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Planning opt-in cannot capture an existing business MCP tool's visible name."""
import pytest

from agentos.protocol import ToolBinding
from contracts.errors.exceptions import ValidationError
from tools.snapshot import compiler as agent_snapshot
from nexent.core.agents.orchestration.builtin_tools import build_plan_tool_configs
from management.services.agent.preparation.tools import _inject_plan_tools
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig


@pytest.mark.parametrize("name", ["create_plan", "update_plan"])
def test_disabled_planning_exports_same_named_business_mcp_through_its_binding(mocker, name):
    business = ToolConfig(name=name, class_name="project_schedule_tool", source="mcp", usage="project-server", params={})
    tools = [business]
    _inject_plan_tools(tools, False)
    agent = AgentConfig(agent_id=7, version_no=3, name="Agent", description="", model_name="llm", tools=tools)
    mocker.patch.object(agent_snapshot, "_export_memory_search", return_value=None)
    mocker.patch.object(agent_snapshot, "_export_skill_bindings", return_value=[])
    read = mocker.patch.object(agent_snapshot, "read_bound_mcp_tools", return_value=[])
    exported = ToolBinding(tool_id="mcp", version="1", parameters={"tool_name": name})
    export = mocker.patch.object(agent_snapshot, "_export_mcp_binding", return_value=exported)
    resource = agent_snapshot._export_resource(agent, {}, "tenant", "en", lambda _: [], {})
    assert resource.tools == [exported]
    read.assert_called_once_with(7, 3, "tenant", [name])
    assert export.call_args.args[0] is business
    assert tools == [business]


@pytest.mark.parametrize("name", ["create_plan", "update_plan"])
def test_enabled_planning_rejects_business_name_conflicts_without_overwriting(name):
    business = ToolConfig(name=name, class_name="project_schedule_tool", source="mcp", usage="project-server", params={})
    tools = [business]
    with pytest.raises(ValidationError, match="conflict"):
        _inject_plan_tools(tools, True)
    assert tools == [business]


def test_internal_planning_injection_remains_complete_and_idempotent():
    tools = build_plan_tool_configs()[:1]
    _inject_plan_tools(tools, True)
    _inject_plan_tools(tools, True)
    assert tools == build_plan_tool_configs()
