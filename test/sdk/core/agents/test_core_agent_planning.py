# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""CoreAgent plan identity, pointer and explicit-only completion regressions."""
from types import SimpleNamespace
from unittest.mock import MagicMock

from core_planning_support import (
    CoreAgent, MessageObserver, _AgentPlan, _PlanRepo, _PlanStep, _make_core_agent,
)

class TestEnablePlanningInit:
    """CoreAgent branches on enable_planning: PlanRepo instantiated only when True."""

    def test_init_preserves_run_identity_and_pops_sdk_kwargs(self):
        observer = MessageObserver()
        agent = CoreAgent(
            observer=observer,
            enable_planning=False,
            conversation_id=273,
            user_id="user-1",
            context_runtime=SimpleNamespace(),
        )

        assert agent.conversation_id == 273
        assert agent.user_id == "user-1"
        assert agent.enable_planning is False
        assert agent.local_tool_context is None

    def test_initial_host_state_is_empty(self):
        agent = CoreAgent(observer=MessageObserver(), enable_planning=False,
                          context_runtime=SimpleNamespace())
        assert agent.current_plan is None and agent.current_step_index == 0


class TestGetConversationAndUserId:
    """Helpers prefer run identity and retain context-manager compatibility."""

    def test_no_run_identity_returns_sentinels(self):
        agent = _make_core_agent(enable_planning=True)
        assert agent._get_conversation_id() == 0
        assert agent._get_user_id() == "anonymous"

    def test_reads_run_identity(self):
        agent = _make_core_agent(
            enable_planning=True, conversation_id=273, user_id="user-1"
        )
        assert agent._get_conversation_id() == 273
        assert agent._get_user_id() == "user-1"

    def test_reads_from_context_manager(self):
        ctx = MagicMock()
        ctx.conversation_id = 42
        ctx.user_id = "alice"
        agent = _make_core_agent(enable_planning=True, context_manager=ctx)
        assert agent._get_conversation_id() == 42
        assert agent._get_user_id() == "alice"

    def test_user_id_is_stringified(self):
        ctx = MagicMock()
        ctx.conversation_id = 1
        ctx.user_id = 7  # int should be stringified
        agent = _make_core_agent(enable_planning=True, context_manager=ctx)
        assert agent._get_user_id() == "7"
