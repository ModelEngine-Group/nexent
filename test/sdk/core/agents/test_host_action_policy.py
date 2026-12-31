# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""SDK delegates optional host policy without knowing product tool names."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from test_clarification_runtime import RecordTool, build_agent

from nexent.core.agents.cores.jiuwen.clarification import InvalidClarification, JiuwenClarification
from nexent.core.agents.cores.jiuwen.protocol import EXECUTION_TOOL, NATIVE_EXECUTION_TOOL


@pytest.mark.parametrize("text_protocol", [False, True])
def test_jiuwen_delegates_arbitrary_host_tool_batches(text_protocol):
    validate = Mock(return_value=True)
    control = JiuwenClarification(set(), host_actions=SimpleNamespace(validate_host_calls=validate))
    assert control.form_for([SimpleNamespace(name="arbitrary_host_tool", arguments='{"value": 3}')],
                            text_protocol=text_protocol) is None
    validate.assert_called_once_with([("arbitrary_host_tool", {"value": 3})],
        text_protocol=text_protocol, execution_tool=EXECUTION_TOOL, native_execution_tool=NATIVE_EXECUTION_TOOL)


def test_jiuwen_preserves_controlled_host_error_reason():
    from nexent.core.agents.contracts.host_actions import HostActionError

    validate = Mock(side_effect=HostActionError("controlled_host_reason"))
    control = JiuwenClarification(set(), host_actions=SimpleNamespace(validate_host_calls=validate))
    with pytest.raises(InvalidClarification) as found:
        control.form_for([SimpleNamespace(name="arbitrary_host_tool", arguments="{}")], text_protocol=False)
    assert found.value.reason == "controlled_host_reason"


def test_jiuwen_without_host_policy_keeps_ordinary_tool_behavior():
    control = JiuwenClarification(set())
    assert control.form_for([SimpleNamespace(name="business", arguments="{}")], text_protocol=False) is None


def test_smolagents_dispatches_an_arbitrary_classified_host_action_without_sandbox(build_agent):
    from nexent.core.agents.contracts.host_actions import HostToolAction

    context = SimpleNamespace(
        begin=Mock(), close=Mock(), terminal_answer=None,
        classify_code_action=Mock(return_value=HostToolAction("record", {})),
    )
    tool = RecordTool()
    agent, model, _ = build_agent([
        "<code>host_marker()</code>", "<final_answer>Done</final_answer>"
    ], [tool], local_tool_context=context)
    executor = Mock(wraps=agent.python_executor)
    agent.python_executor = executor
    assert str(agent.run("Execute the host action")) == "Done"
    assert tool.calls == 1 and len(model.calls) == 2
    executor.assert_not_called()
    context.classify_code_action.assert_called_once_with("host_marker()")
    context.begin.assert_called_once()
    context.close.assert_called_once_with()


def test_jiuwen_enforces_exclusivity_even_for_an_arbitrary_host_policy():
    control = JiuwenClarification(set(), host_actions=SimpleNamespace(validate_host_calls=Mock(return_value=True)))
    with pytest.raises(InvalidClarification) as found:
        control.form_for([
            SimpleNamespace(name="arbitrary_host_tool", arguments="{}"),
            SimpleNamespace(name="business", arguments="{}"),
        ], text_protocol=False)
    assert found.value.reason == "host_action_mixed_calls"


@pytest.mark.parametrize("code", ["host_marker(); business()", "host_marker(value=business())", "alias = host_marker"])
def test_generic_code_constraint_rejects_mixed_and_dynamic_calls(code):
    from nexent.core.agents.contracts.host_actions import HostActionError, validate_host_action_code

    with pytest.raises(HostActionError):
        validate_host_action_code(code)


def test_generic_code_constraint_accepts_arbitrary_literal_host_tool_names():
    from nexent.core.agents.contracts.host_actions import validate_host_action_code

    assert validate_host_action_code("arbitrary_host_tool(value={'a': [1, True, None]})") is None
