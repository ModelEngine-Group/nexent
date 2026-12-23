# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Compatibility adapter for the existing smolagents execution path."""

from nexent.core.agents.contracts.adapter import AgentCoreAdapter, UnsupportedAgentCoreConfig
from nexent.core.agents.contracts.identity import root_clarification_allowed


class SmolagentsAdapter(AgentCoreAdapter):
    core_name = "smolagents"

    def __init__(self, run_info, *, executor=None):
        super().__init__(run_info)
        self.executor = executor

    @classmethod
    def capabilities(cls):
        return frozenset({"tools", "mcp", "skills", "workers", "a2a", "planning", "verification"})

    def validate(self):
        """Children validate through their selected adapter at invocation time."""
        if getattr(self.run_info.agent_config, "enable_planning", False) and (
                not root_clarification_allowed(self.run_info) or self.run_info.agent_config.response_mode != "chat"):
            raise UnsupportedAgentCoreConfig("Planning requires the root interactive chat agent")
        if getattr(self.run_info.agent_config, "enable_planning", False) and getattr(self.run_info, "local_tool_context", None) is None:
            raise UnsupportedAgentCoreConfig("Planning requires host-bound local tools")

    def run(self):
        if self.executor is not None:
            return self.executor(self.run_info)
        from nexent.core.agents.cores.smolagents.runner import _run_smolagents

        return _run_smolagents(self.run_info)
