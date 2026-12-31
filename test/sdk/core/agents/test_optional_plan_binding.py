# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Optional host binding compatibility and mandatory cleanup evidence."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.cores.smolagents.adapter import SmolagentsAdapter
from nexent.core.agents.cores.smolagents.core_agent import CoreAgent


def test_unbound_legacy_plan_view_defaults_to_none():
    agent = object.__new__(CoreAgent)
    assert agent.current_plan is None
    assert agent.current_step_index == 0


def test_legacy_config_without_optional_planning_flag_stays_disabled():
    SmolagentsAdapter(SimpleNamespace(agent_config=SimpleNamespace())).validate()


def test_context_evidence_finalizes_even_when_host_close_fails():
    close = Mock(side_effect=ValueError("host close failed"))
    finalize = Mock()
    agent = SimpleNamespace(_run_stream=lambda **kwargs: iter(()),
                            stop_event=SimpleNamespace(is_set=lambda: False),
                            local_tool_context=SimpleNamespace(begin=Mock(), close=close), _execution_owner="owner",
                            context_runtime=SimpleNamespace(finish_run=None, finalize_evidence=finalize))
    with pytest.raises(ValueError, match="host close failed"):
        list(CoreAgent._run_stream_with_context_evidence(agent, task="test", max_steps=1))
    finalize.assert_called_once_with(status="error")


def test_jiuwen_failed_binding_preserves_the_existing_owner():
    adapter = object.__new__(JiuwenAdapter)
    close = Mock()
    adapter.local_tool_context = SimpleNamespace(begin=Mock(side_effect=RuntimeError("binding failed")), close=close)
    adapter.owner_id = "owner"
    adapter.events = SimpleNamespace(output=Mock())
    with pytest.raises(RuntimeError, match="binding failed"):
        adapter.run()
    close.assert_not_called()


def test_smolagents_failed_binding_preserves_the_existing_owner():
    agent = object.__new__(CoreAgent)
    close, finalize = Mock(), Mock()
    agent.local_tool_context = SimpleNamespace(begin=Mock(side_effect=RuntimeError("binding failed")), close=close)
    agent._execution_owner = "owner"
    agent.agent_name = "test"
    agent.observer = Mock()
    agent.context_runtime = SimpleNamespace(finalize_evidence=finalize)
    agent.stop_event = SimpleNamespace(is_set=lambda: False)
    with pytest.raises(RuntimeError, match="binding failed"):
        list(agent._run_stream_with_context_evidence(task="test", max_steps=1))
    close.assert_not_called()
    finalize.assert_called_once_with(status="error")
