# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Keep native model tool messages and conversation results in sync."""

from openjiuwen.core.single_agent.ability_manager import resolve_tool_message
from openjiuwen.core.single_agent.rail.base import AgentRail, ToolCallInputs


class ToolResultRail(AgentRail):
    priority = 5

    def __init__(self, complete):
        self._complete = complete

    async def after_tool_call(self, ctx):
        inputs = ctx.inputs
        if isinstance(inputs, ToolCallInputs) and inputs.tool_call:
            call = inputs.tool_call
            self._complete(call.id, call.name, resolve_tool_message(inputs, ctx.exception))
