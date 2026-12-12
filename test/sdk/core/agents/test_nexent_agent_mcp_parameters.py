# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the NexentAgent MCP dispatch path with configured arguments."""

from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock

from nexent.core.agents.contracts.config import ToolConfig
from nexent.core.agents.cores.smolagents.agent import NexentAgent
from nexent.core.utils.observer import MessageObserver


def test_mcp_dispatch_applies_parameters_without_mutating_template():
    agent = NexentAgent(observer=MagicMock(spec=MessageObserver), model_config_list=[], stop_event=Event())
    template = SimpleNamespace(
        name="add", inputs={"left": {}, "right": {}},
        forward=lambda left, right: left + right,
    )

    def create_lazy_tool(tool_config):
        # Lazy MCP collections build a fresh tool from the cached schema on
        # every create_tool call; runs never share tool instances.
        return SimpleNamespace(
            name=template.name, inputs=dict(template.inputs), forward=template.forward,
        )

    agent.mcp_tool_collection = SimpleNamespace(create_tool=create_lazy_tool)
    config = ToolConfig(
        class_name="add", name="add", description="Addition", inputs='{}',
        output_type="integer", params={"left": 40, "right": 2}, source="mcp", metadata={},
    )
    first = agent.create_tool(config)
    assert first.forward(left=1, right=2) == 42
    config.params = {"left": 10}
    second = agent.create_tool(config)
    assert second.forward(left=1, right=2) == 12
    assert first.forward(left=1, right=2) == 42
    assert template.forward(left=1, right=2) == 3
