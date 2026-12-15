# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Acceptance tests for request-only format reminders and bare-text continuation."""

import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, call

import pytest
from test_core_agent import TestRunStreamRealExecution as _CoreAgentFixtures
from test_core_agent import core_agent_module


def _text(message):
    return "".join(part.get("text", "") for part in message.content)


def _agent_with_responses(contents, *, strict, monkeypatch):
    class FakeActionOutput:
        def __init__(self, output, is_final_answer):
            self.output = output
            self.is_final_answer = is_final_answer

    monkeypatch.setattr(core_agent_module, "ActionOutput", FakeActionOutput)
    monkeypatch.setattr(core_agent_module, "AgentError", Exception)
    monkeypatch.setattr(
        core_agent_module,
        "ChatMessage",
        lambda role, content, token_usage=None: SimpleNamespace(
            role=role, content=content, token_usage=token_usage,
        ),
    )
    monkeypatch.setattr(
        core_agent_module, "ActionStep", lambda **kwargs: SimpleNamespace(**kwargs)
    )
    monkeypatch.setattr(
        core_agent_module,
        "FinalAnswerStep",
        lambda output: SimpleNamespace(output=output),
    )
    monkeypatch.setattr(
        core_agent_module, "handle_agent_output_types", lambda output: output
    )
    agent, _, _ = _CoreAgentFixtures()._create_cmsr_007_step_agent(contents[0])
    responses = [
        SimpleNamespace(
            content=content,
            token_usage=None,
            model_attempt_id=f"attempt-{index}",
            model_attempt_number=1,
            model_attempt_commit_deferred=True,
        )
        for index, content in enumerate(contents)
    ]
    agent.model.side_effect = responses
    agent.enable_protocol_repair_retry = strict
    agent.enable_planning = False
    agent.verification_config = SimpleNamespace(
        enabled=False, final_verification_enabled=False
    )
    agent.final_answer_checks = []
    agent._finalize_step = MagicMock()
    agent._collect_step_metrics = MagicMock()
    agent._record_output_protocol = MagicMock()
    agent.python_executor = MagicMock(
        return_value=SimpleNamespace(
            output="done",
            is_final_answer=True,
            logs="",
        )
    )
    sandbox_module = ModuleType("nexent.core.agents.sandbox.execution")
    sandbox_module._execute_with_tool_context = lambda executor, code, *, trace_execution=False: executor(code)
    monkeypatch.setitem(sys.modules, sandbox_module.__name__, sandbox_module)

    base = [
        SimpleNamespace(
            role="system", content=[{"type": "text", "text": "base system"}]
        ),
        SimpleNamespace(role="user", content=[{"type": "text", "text": "task"}]),
    ]

    def assemble(**kwargs):
        system = list(kwargs.get("request_system_messages", ()))
        tail = list(kwargs.get("request_tail_messages", ()))
        return SimpleNamespace(
            messages=[base[0], *system, base[1], *tail],
            memory_messages=base,
            evidence=MagicMock(),
        )

    agent.context_runtime.prepare_step.side_effect = assemble
    return agent, responses, base


@pytest.mark.parametrize("strict", [False, True])
def test_oc_027_bare_generation_routes_by_switch(strict, monkeypatch):
    agent, responses, base = _agent_with_responses(
        ["The answer is ready.", '<final_answer>done</final_answer>'],
        strict=strict,
        monkeypatch=monkeypatch,
    )

    outputs = list(agent._run_stream("task", max_steps=2))

    assert outputs[-1].output == ("done" if strict else "The answer is ready.")
    assert agent.model.call_count == (2 if strict else 1)
    first = agent.model.call_args_list[0].args[0]
    if strict:
        second = agent.model.call_args_list[1].args[0]
        assert [_text(message) for message in first].count(
            core_agent_module._ACTION_FORMAT_REMINDER
        ) == 2
        assert _text(first[-1]) == core_agent_module._ACTION_FORMAT_REMINDER
        assert _text(second[-2]) == core_agent_module._ACTION_FORMAT_REMINDER
        assert "no action ran" in _text(second[-1])
        assert all("The answer is ready" not in _text(message) for message in second)
        assert agent.observer.rollback_model_attempt.call_args_list == [
            call("attempt-0", 1),
        ]
        agent.observer.commit_model_attempt.assert_called_once_with("attempt-1", 1)
    else:
        assert all(
            core_agent_module._ACTION_FORMAT_REMINDER != _text(message)
            for message in first
        )
        agent.observer.rollback_model_attempt.assert_not_called()
        agent.observer.commit_model_attempt.assert_called_once_with("attempt-0", 1)
    assert all("no action ran" not in _text(message) for message in base)
    assert len(agent.memory.steps) == 1
    assert responses[0].model_attempt_commit_deferred is False


def test_oc_028_three_bare_generations_use_last_answer(monkeypatch):
    agent, _, _ = _agent_with_responses(
        ["thought one", "thought two", "thought three"],
        strict=True,
        monkeypatch=monkeypatch,
    )
    agent._handle_max_steps_reached = MagicMock()

    outputs = list(agent._run_stream("task", max_steps=2))

    assert outputs[-1].output == "thought three"
    assert agent.model.call_count == 3
    assert len(agent.memory.steps) == 1
    assert agent.observer.rollback_model_attempt.call_count == 2
    agent.observer.commit_model_attempt.assert_called_once_with("attempt-2", 1)
    agent._handle_max_steps_reached.assert_not_called()


def test_oc_028_alternating_malformed_and_bare_rejects_marked_final(monkeypatch):
    agent, _, _ = _agent_with_responses(
        ["<code>final_answer(", "just thinking", "<code>final_answer("],
        strict=True,
        monkeypatch=monkeypatch,
    )
    agent._handle_max_steps_reached = MagicMock()

    with pytest.raises(core_agent_module.ModelOutputProtocolExhaustedError):
        list(agent._run_stream("task", max_steps=2))
    assert agent.model.call_count == 3
    assert len(agent.memory.steps) == 0
    assert agent.observer.rollback_model_attempt.call_count == 3
    agent.observer.commit_model_attempt.assert_not_called()
    agent.python_executor.assert_not_called()
    agent._handle_max_steps_reached.assert_not_called()


def test_oc_014_protocol_repair_precedes_single_fixed_reminder(monkeypatch):
    agent, _, _ = _agent_with_responses(
        ["<code>final_answer(", '<final_answer>done</final_answer>'],
        strict=True,
        monkeypatch=monkeypatch,
    )

    outputs = list(agent._run_stream("task", max_steps=2))

    assert outputs[-1].output == "done"
    repaired_input = agent.model.call_args_list[1].args[0]
    texts = [_text(message) for message in repaired_input]
    assert texts[-1] == core_agent_module._ACTION_FORMAT_REMINDER
    assert "malformed_action" in texts[-2]
    assert texts.count(core_agent_module._ACTION_FORMAT_REMINDER) == 2
    assert all(
        "<code>final_answer(" not in text
        or text == core_agent_module._ACTION_FORMAT_REMINDER
        for text in texts
    )


def test_oc_024_stop_after_bare_does_not_dispatch_continuation(monkeypatch):
    agent, responses, _ = _agent_with_responses(
        ["thought"], strict=True, monkeypatch=monkeypatch
    )

    def stop_after_generation(*args, **kwargs):
        agent.stop_event.set()
        return responses[0]

    agent.model.side_effect = stop_after_generation
    with pytest.raises(core_agent_module.RunTerminated):
        list(agent._run_stream("task", max_steps=2))

    assert agent.model.call_count == 1


def test_oc_023_continuation_mentions_only_existing_unfinished_steps(monkeypatch):
    agent, _, _ = _agent_with_responses(
        ["thought"], strict=False, monkeypatch=monkeypatch
    )
    agent.local_tool_context = SimpleNamespace(current_plan=SimpleNamespace(
        steps=[
            SimpleNamespace(title="Done step", status="completed"),
            SimpleNamespace(title="Pending step", status="pending"),
        ]
    ))

    message = agent._thought_continuation_message()

    assert "Pending step (pending)" in _text(message)
    assert "Done step" not in _text(message)


def test_oc_027_disabled_request_preserves_final_envelope_instruction(monkeypatch):
    """OC-027: off-mode requests retain the supported envelope instruction."""
    agent, _, base = _agent_with_responses(
        ["complete answer"], strict=False, monkeypatch=monkeypatch,
    )
    sentence = "When complete, return <final_answer>...</final_answer>."
    base[0].content[0]["text"] = f"Original platform instructions.\n{sentence}\nKeep this sentence."

    outputs = list(agent._run_stream("task", max_steps=2))

    assert outputs[-1].output == "complete answer"
    sent_system = agent.model.call_args.args[0][0]
    assert sentence in _text(sent_system)
    assert "Original platform instructions." in _text(sent_system)
    assert "Keep this sentence." in _text(sent_system)
    assert sentence in _text(base[0])


def test_chinese_request_only_reminders_and_continuation(monkeypatch):
    agent, _, base = _agent_with_responses(
        ["先想一下", "<final_answer>done</final_answer>"],
        strict=True,
        monkeypatch=monkeypatch,
    )
    agent.lang = "zh-CN"

    outputs = list(agent._run_stream("task", max_steps=2))

    assert outputs[-1].output == "done"
    first = agent.model.call_args_list[0].args[0]
    second = agent.model.call_args_list[1].args[0]
    assert [_text(message) for message in first].count(
        core_agent_module._ACTION_FORMAT_REMINDER_ZH
    ) == 2
    assert _text(second[-2]) == core_agent_module._ACTION_FORMAT_REMINDER_ZH
    assert "没有执行动作" in _text(second[-1])
    assert all("没有执行动作" not in _text(message) for message in base)
