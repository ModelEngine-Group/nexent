# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Legacy actions use runtime results and preserve invalid-Python feedback."""
from types import SimpleNamespace

import pytest
from test_pr4005_continuation import _agent_with_responses, core_agent_module


class ExecutionError(Exception):
    def __init__(self, message, logger=None):
        super().__init__(message)


@pytest.fixture(autouse=True)
def exception_types(monkeypatch):
    monkeypatch.setattr(core_agent_module, "AgentExecutionError", ExecutionError)
    monkeypatch.setattr(core_agent_module, "AgentGenerationError", ExecutionError)


def test_shell_syntax_gets_python_feedback_before_execution(monkeypatch):
    output = '<code>import sys\nsys.executable -m pip install python-docx</code>'
    summary = "The Python action was invalid and did not execute."
    agent, _, _ = _agent_with_responses([output, summary], strict=False, monkeypatch=monkeypatch)
    agent.clarification_tool_name = "ask_user"
    outputs = list(agent._run_stream("task", max_steps=1))
    agent.python_executor.assert_not_called()
    assert "Invalid Python action" in str(agent.memory.steps[0].error)
    assert "subprocess.run" in str(agent.memory.steps[0].error)
    assert outputs[-1].output == summary


def test_valid_action_still_executes_with_optional_clarification(monkeypatch):
    summary = "Python printed done."
    agent, _, _ = _agent_with_responses(
        ['<code>print("done")</code>', summary], strict=False, monkeypatch=monkeypatch,
    )
    agent.clarification_tool_name = "ask_user"
    outputs = list(agent._run_stream("task", max_steps=1))
    agent.python_executor.assert_called_once_with('print("done")')
    assert outputs[-1].output == summary


def test_mixed_action_waits_for_next_response_without_replaying_execution(monkeypatch):
    agent, _, _ = _agent_with_responses(
        ['<code>print("run once")</code><final_answer>UNCONFIRMED_CANDIDATE</final_answer>',
         '<final_answer>Confirmed ACTUAL_RESULT</final_answer>'],
        strict=False,
        monkeypatch=monkeypatch,
    )
    agent.python_executor.return_value.output = "ACTUAL_RESULT"
    agent.python_executor.return_value.is_final_answer = False
    outputs = list(agent._run_stream("task", max_steps=2))
    agent.python_executor.assert_called_once_with('print("run once")')
    assert agent.model.call_count == 2
    assert outputs[-1].output == "Confirmed ACTUAL_RESULT"
