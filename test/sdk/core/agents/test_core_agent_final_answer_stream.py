# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Terminal answer regressions through the CoreAgent loop."""

import pytest

from test_pr4005_continuation import _agent_with_responses, _text, core_agent_module


@pytest.mark.parametrize("prefix", ["", "Reasoning. "])
def test_legacy_final_envelope_takes_precedence_over_answer_code_fences(monkeypatch, prefix):
    answer = "Example:\n```python\nprint('example')\n```"
    agent, _, _ = _agent_with_responses(
        [prefix + "<final_answer>" + answer + "</final_answer>"],
        strict=False, monkeypatch=monkeypatch,
    )
    output = list(agent._run_stream("task", max_steps=1))[-1]
    assert output.output == answer
    agent.python_executor.assert_not_called()
    agent.observer.mark_direct_final_answer.assert_not_called()


@pytest.mark.parametrize("has_hook", [True, False])
def test_exhausted_protocol_error_accepts_raw_answer_without_executing_code(monkeypatch, has_hook):
    agent, _, _ = _agent_with_responses(
        ["<code></code>", "<code>broken(</code>", "Code: Completed result."],
        strict=True, monkeypatch=monkeypatch,
    )
    if not has_hook:
        agent.observer.mark_direct_final_answer = None
    assert list(agent._run_stream("task", max_steps=1))[-1].output == "Code: Completed result."
    agent.python_executor.assert_not_called()


def test_legacy_answer_preserves_content_without_optional_reclassification_hook(monkeypatch):
    agent, _, _ = _agent_with_responses(["Plain answer"], strict=False, monkeypatch=monkeypatch)
    agent.observer.mark_direct_final_answer = None
    assert list(agent._run_stream("task", max_steps=1))[-1].output == "Plain answer"
    agent.python_executor.assert_not_called()


@pytest.fixture
def creator_agent(monkeypatch):
    for name in ("AgentExecutionError", "AgentGenerationError"):
        monkeypatch.setattr(core_agent_module, name, type(name, (Exception,), {}))
    return lambda responses, strict=True: _agent_with_responses(responses, strict=strict, monkeypatch=monkeypatch)[0]


@pytest.mark.parametrize("strict", [True, False])
def test_creator_redirects_premature_final_using_verified_progress(creator_agent, strict):
    agent = creator_agent(
        ["<final_answer>Name saved.</final_answer>", "<final_answer>Draft verified.</final_answer>"],
        strict=strict,
    )
    agent.observer.pending_full_generation_action.side_effect = ["save_description", None]

    assert list(agent._run_stream("task", max_steps=1))[-1].output == "Draft verified."
    messages = agent.model.call_args_list[1].args[0]
    assert any("with only the description next" in _text(message) for message in messages)
    agent.observer.rollback_model_attempt.assert_called_once_with("attempt-0", 1)
    agent.observer.commit_model_attempt.assert_called_once_with("attempt-1", 1)


def test_creator_cannot_report_completion_after_repeating_a_premature_final(creator_agent):
    agent = creator_agent(["<final_answer>Name saved.</final_answer>"] * 2)
    agent.observer.pending_full_generation_action.return_value = "save_description"

    with pytest.raises(core_agent_module.ModelOutputProtocolExhaustedError):
        list(agent._run_stream("task", max_steps=1))

    assert agent.model.call_count == 2
    assert agent.observer.rollback_model_attempt.call_count == 2
    agent.observer.commit_model_attempt.assert_not_called()


def test_creator_cannot_report_completion_after_using_its_last_tool_step(creator_agent):
    agent = creator_agent(["<code>print('saved')</code>"])
    agent.observer.pending_full_generation_action.return_value = "save_description"

    with pytest.raises(core_agent_module.ModelOutputProtocolExhaustedError):
        list(agent._run_stream("task", max_steps=1))

    agent.python_executor.assert_called_once()
