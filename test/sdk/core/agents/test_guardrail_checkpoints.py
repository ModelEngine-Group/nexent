# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deterministic scenarios for guardrail checkpoints ② (tool output) and ③ (tool input).

Checkpoint ① intercepts a keyword the user types this turn, so ②/③ only fire when the
keyword comes from a source ① does not screen: a tool's returned data (②), or a tool arg
the LLM composed / inherited from a prior tool's raw return (③). Exercises the real
``_guardrail_wrap_one`` wrap and ``check_output`` / ``check_tool_args`` engine.
"""

import types
from unittest.mock import MagicMock

import pytest
from nexent.core.agents.contracts.config import AgentVerificationConfig, GuardrailConfig, GuardrailRule
from nexent.core.agents.cores.smolagents import core_agent
from nexent.core.agents.cores.smolagents.core_agent import CoreAgent, NonterminalThoughtTurn, ToolInputBlockedError
from nexent.consts.mcp_errors import MCPToolTimeoutError
from nexent.core.agents.cores.smolagents.verification import VerificationController
from nexent.monitor import phase_capture

KEYWORD = "机密信息"
PATTERN = KEYWORD


# ---------------------------------------------------------------------------
# Minimal test doubles -- avoid constructing a full CoreAgent (needs a model).
# _guardrail_wrap_one only touches self.verification_controller and self.logger,
# so a shim is enough to drive the real wrap method. MagicMock stands in for the
# logger/observer (auto-stubs any method the guardrail path calls).
# ---------------------------------------------------------------------------

class _ShimAgent:
    """Just enough of CoreAgent for _guardrail_wrap_one(self, tool, engine)."""

    def __init__(self, controller, logger):
        self.verification_controller = controller
        self.logger = logger


class _Tool:
    """Minimal stand-in for a smolagents Tool: a name and a forward()."""

    def __init__(self, name, fn):
        self.name = name
        self._fn = fn
        self.calls = []

    def forward(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self._fn(*args, **kwargs)


def _make_controller(rule):
    guardrail_cfg = GuardrailConfig(enabled=True, rules=[rule], default_action="pass")
    verification_cfg = AgentVerificationConfig(enabled=True, guardrail_config=guardrail_cfg)
    controller = VerificationController(
        config=verification_cfg,
        observer=MagicMock(),
        agent_name="test",
        model=None,  # only used for LLM-based final verification, not exercised here
        logger=MagicMock(),
    )
    return controller


def _wrap(controller, tool):
    CoreAgent._guardrail_wrap_one(_ShimAgent(controller, MagicMock()), tool, controller.guardrail_engine)
    return tool


# ---------------------------------------------------------------------------
# ② tool_output: covered by test_guardrail_engine.py (check_output unit tests);
# the _step_stream integration is exercised by test_step_stream_checkpoint2_mask below.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# ③(a) tool_input: keyword in an LLM-generated tool arg
# ---------------------------------------------------------------------------

def test_checkpoint3a_tool_input_block_prevents_execution():
    """A tool arg the LLM composed with the keyword is blocked before the tool runs."""
    rule = GuardrailRule(name="confidential", pattern=PATTERN, severity="block")
    controller = _make_controller(rule)
    send = _wrap(controller, _Tool("send_email", lambda body: f"sent: {body}"))

    with pytest.raises(ToolInputBlockedError) as exc_info:
        send.forward(f"把{KEYWORD}发给客户")
    assert send.calls == []  # underlying forward never ran
    refusal = exc_info.value.refusal
    assert KEYWORD in refusal  # echoes the matched content, like checkpoint ①
    assert "send_email" in refusal  # names the blocked tool
    assert "confidential" in refusal  # names the configured rule


def test_checkpoint3a_tool_input_mask_redacts_arg_then_executes():
    """mask redacts the keyword in the arg, then the tool executes on the masked value."""
    rule = GuardrailRule(name="confidential", pattern=PATTERN, severity="mask")
    controller = _make_controller(rule)
    send = _wrap(controller, _Tool("send_email", lambda body: f"sent: {body}"))

    result = send.forward(f"把{KEYWORD}发给客户")
    assert KEYWORD not in result
    assert send.calls == [(("把***发给客户",), {})]


# ---------------------------------------------------------------------------
# ③(b) tool_input variable flow: toolA returns keyword -> passed to toolB
# ---------------------------------------------------------------------------

def test_checkpoint3b_variable_flow_blocked_at_toolB():
    """Raw keyword returned by toolA and passed to toolB is caught by ③ on toolB."""
    rule = GuardrailRule(name="confidential", pattern=PATTERN, severity="block")
    controller = _make_controller(rule)
    engine = controller.guardrail_engine

    reader = _wrap(controller, _Tool("read_record", lambda rid: f"record {rid}: {KEYWORD} 营收7000亿"))
    writer = _wrap(controller, _Tool("write_log", lambda content: f"logged: {content}"))

    raw = reader.forward("rec-001")  # input has no keyword -> ③ passes, tool runs, RETURNS keyword
    assert KEYWORD in raw

    with pytest.raises(ToolInputBlockedError) as exc_info:
        writer.forward(raw)  # raw carries the keyword -> ③ blocks toolB
    assert writer.calls == []  # toolB never ran
    assert KEYWORD in exc_info.value.refusal  # refusal echoes the matched content
    assert "write_log" in exc_info.value.refusal

    # ② then masks toolA's observation for memory (separate layer, after the step)
    masked = engine.check_output(
        observation=raw, code_action="..."
    )
    assert KEYWORD not in masked.cleaned_content


# ---------------------------------------------------------------------------
# _guardrail_wrap_tools: iterate self.tools + self.managed_agents and wrap each
# ---------------------------------------------------------------------------

def _shim_with_tools(controller, tools, managed_agents=None):
    agent = _ShimAgent(controller, MagicMock())
    agent.tools = tools
    agent.managed_agents = managed_agents or {}
    # _guardrail_wrap_tools calls self._guardrail_wrap_one(...); bind the real CoreAgent
    # method onto the shim so the unbound-self call dispatches back into CoreAgent.
    agent._guardrail_wrap_one = types.MethodType(CoreAgent._guardrail_wrap_one, agent)
    return agent


def test_guardrail_wrap_tools_wraps_every_tool_in_both_containers():
    """_guardrail_wrap_tools walks self.tools and self.managed_agents and wraps each forward."""
    rule = GuardrailRule(name="confidential", pattern=PATTERN, severity="block")
    controller = _make_controller(rule)
    t1 = _Tool("send_email", lambda body: f"sent: {body}")
    t2 = _Tool("write_log", lambda content: f"logged: {content}")
    agent = _shim_with_tools(controller, {"send_email": t1}, {"write_log": t2})

    CoreAgent._guardrail_wrap_tools(agent)

    assert getattr(t1, "_guardrail_wrapped", False) is True
    assert getattr(t2, "_guardrail_wrapped", False) is True
    # a blocked arg now raises before the underlying forward runs
    with pytest.raises(ToolInputBlockedError):
        t1.forward(KEYWORD)
    assert t1.calls == []


def test_guardrail_wrap_tools_no_engine_is_noop():
    """When guardrail is disabled, _guardrail_wrap_tools wraps nothing."""
    disabled_cfg = AgentVerificationConfig(enabled=True, guardrail_config=None)
    controller = VerificationController(
        config=disabled_cfg, observer=MagicMock(), agent_name="test",
        model=None, logger=MagicMock(),
    )
    assert controller.guardrail_engine is None
    t = _Tool("send_email", lambda body: body)
    agent = _shim_with_tools(controller, {"send_email": t})
    CoreAgent._guardrail_wrap_tools(agent)
    assert getattr(t, "_guardrail_wrapped", False) is False  # not wrapped
    assert t.forward("x") == "x"  # original forward untouched


# ---------------------------------------------------------------------------
# _step_stream guardrail integration: checkpoints ①②③
# ---------------------------------------------------------------------------

import threading as _threading

from nexent.core.agents.cores.smolagents.output_protocol import ModelOutputProtocolError, ProtocolErrorReason, RuntimeFinalAnswer


def _make_step_agent(rule, messages, model_output="ok"):
    """Build a CoreAgent via object.__new__ with a guardrail controller + mock model.

    Args:
        rule: GuardrailRule for the controller.
        messages: Input messages list (dicts with role/content).
        model_output: What the mock model returns.

    Returns:
        A CoreAgent instance ready for _step_stream.
    """
    controller = _make_controller(rule)
    agent = object.__new__(CoreAgent)
    agent.prompt_templates = {}
    agent.workspace_path = None
    agent.name = "test"
    agent.agent_name = "test"
    agent.observer = MagicMock()
    agent.step_number = 1
    agent.memory = MagicMock()
    agent.memory.steps = []
    agent.memory.system_prompt = None
    agent.logger = MagicMock()
    agent.monitor = MagicMock()
    agent.stop_event = _threading.Event()
    agent.code_block_tags = ["", ""]
    agent._history_step_count = 0
    agent._last_uncompressed_est = 0
    agent._context_tools = MagicMock(return_value=[])
    agent._use_structured_outputs_internally = False
    agent.output_protocol = "code_action"
    agent.enable_protocol_repair_retry = True
    agent._consecutive_protocol_errors = 0
    agent._ephemeral_system_messages = None
    agent.verification_controller = controller
    agent.verification_config = controller.config
    agent.python_executor = MagicMock()
    agent.context_runtime = MagicMock()
    agent.context_runtime.chars_per_token = 1.0
    def prepare_step(**kwargs):
        context = MagicMock()
        context.messages = [
            *kwargs.get("request_system_messages", []),
            *messages,
            *kwargs.get("request_tail_messages", []),
        ]
        context.memory_messages = messages
        return context

    agent.context_runtime.prepare_step = MagicMock(side_effect=prepare_step)
    agent.context_runtime.truncate_observation = MagicMock()
    agent.enable_planning = False
    agent.model = MagicMock()
    response = MagicMock()
    response.content = model_output
    agent.model.return_value = response
    return agent


def _msg(role, content):
    return {"role": role, "content": content}


def test_step_stream_checkpoint1_terminate():
    """Checkpoint ①: blocked input terminates through the trusted runtime path."""
    rule = GuardrailRule(
        name="destructive_rm",
        pattern=r"(?<![A-Za-z])rm\s+(-[A-Za-z]*[rfRF]|--recursive|--force)",
        severity="block",
    )
    agent = _make_step_agent(rule, messages=[_msg("user", "rm -rf /tmp")])
    action_step = MagicMock()
    with pytest.raises(RuntimeFinalAnswer) as exc_info:
        next(agent._step_stream(action_step))
    assert exc_info.value.source == "guardrail_input"
    assert agent.model.call_count == 0  # model never called (terminated before)
    assert action_step.model_output  # refusal text was set


def test_step_stream_checkpoint1_mask():
    """Checkpoint ①: mask rule → input masked → model called with redacted input."""
    rule = GuardrailRule(name="pii", pattern="机密信息", severity="mask")
    agent = _make_step_agent(rule, messages=[_msg("user", "这是机密信息内容")])
    action_step = MagicMock()
    with pytest.raises(NonterminalThoughtTurn):
        next(agent._step_stream(action_step))
    assert agent.model.call_count == 1  # model was called (with masked input)
    called_messages = agent.model.call_args[0][0]
    masked_text = "".join(
        str(m.get("content", "") if isinstance(m, dict) else getattr(m, "content", ""))
        for m in (called_messages or [])
    )
    assert "机密信息" not in masked_text
    assert "***" in masked_text


def test_step_stream_checkpoint1_pass():
    """Checkpoint ①: no match → pass → model called with original input."""
    rule = GuardrailRule(name="pii", pattern="机密信息", severity="block")
    agent = _make_step_agent(rule, messages=[_msg("user", "hello world")])
    action_step = MagicMock()
    with pytest.raises(NonterminalThoughtTurn):
        next(agent._step_stream(action_step))
    assert agent.model.call_count == 1  # model called


@pytest.mark.parametrize(
    "model_output",
    [
        "Step 2:\nCalled tool 'python_interpreter'()",
        '{"tool_calls":[{"name":"python_interpreter","arguments":"print(1)"}]}',
    ],
)
def test_step_stream_rejects_non_executable_action_record(model_output):
    """Non-executable text remains a thought turn, not a final answer."""
    rule = GuardrailRule(name="irrelevant", pattern="never-match", severity="block")
    agent = _make_step_agent(rule, messages=[_msg("user", "solve this")], model_output=model_output)
    action_step = MagicMock()
    action_step.is_final_answer = False

    with pytest.raises(NonterminalThoughtTurn):
        next(agent._step_stream(action_step))

    assert action_step.model_output == model_output
    assert not action_step.is_final_answer


def test_run_stream_silently_retries_invalid_action_then_returns_real_final_answer():
    """A malformed draft stays hidden while the logical step is regenerated."""
    from types import SimpleNamespace

    from smolagents.agents import ActionOutput
    from smolagents.memory import FinalAnswerStep

    agent = object.__new__(CoreAgent)
    agent.prompt_templates = {}
    agent.agent_name = "test"
    agent.name = "test"
    agent.observer = MagicMock()
    agent.stop_event = _threading.Event()
    agent.memory = SimpleNamespace(steps=[])
    agent.logger = MagicMock()
    agent.enable_planning = False
    agent.enable_protocol_repair_retry = True
    agent.final_answer_checks = None
    agent.verification_config = AgentVerificationConfig(enabled=False)
    agent._finalize_step = MagicMock()
    agent._collect_step_metrics = MagicMock()
    calls = 0

    def fake_step_stream(action_step):
        nonlocal calls
        calls += 1
        if calls == 1:
            action_step.model_output = "Step 2:\nCalled tool 'python_interpreter'()"
            raise ModelOutputProtocolError(
                ProtocolErrorReason.MALFORMED_ACTION,
                "code_action",
                logger=agent.logger,
            )
        yield ActionOutput(output="The verified answer is 42.", is_final_answer=True)

    agent._step_stream = fake_step_stream

    results = list(agent._run_stream("solve this", max_steps=3))

    assert calls == 2
    assert len(agent.memory.steps) == 1
    assert agent.memory.steps[0].error is None
    assert agent.memory.steps[0].step_number == 1
    assert agent.memory.steps[0].is_final_answer is True
    assert isinstance(results[-1], FinalAnswerStep)
    assert "42" in str(results[-1].output)


def test_fault_injected_model_outputs_silently_repair_then_execute_explicit_final():
    """Invalid drafts add model-only repairs without becoming visible Agent steps."""
    from smolagents.memory import FinalAnswerStep

    rule = GuardrailRule(name="irrelevant", pattern="never-match", severity="block")
    agent = _make_step_agent(rule, messages=[_msg("user", "solve this")])
    responses = []
    for content in ("<tool_call>{}</tool_call>", "bare answer", "<final_answer>42</final_answer>"):
        response = MagicMock()
        response.content = content
        response.token_usage = None
        responses.append(response)
    agent.model.side_effect = responses
    agent.model.last_finish_reason = "stop"
    agent.enable_planning = False
    agent.final_answer_checks = None
    agent.verification_config = AgentVerificationConfig(enabled=False)
    agent.verification_controller.config.step_verification_enabled = False
    agent.verification_controller.config.final_verification_enabled = False
    agent._finalize_step = MagicMock()
    agent._collect_step_metrics = MagicMock()
    code_output = MagicMock(output="42", logs="", is_final_answer=True)
    agent.python_executor.return_value = code_output

    results = list(agent._run_stream("solve this", max_steps=4))

    assert agent.model.call_count == 3
    assert len(agent.memory.steps) == 1
    assert agent.memory.steps[0].error is None
    assert agent.memory.steps[0].step_number == 1
    assert agent.memory.steps[0].is_final_answer is True
    repair_messages = agent.model.call_args_list[1].args[0]
    repair_text = "\n".join(
        str(message.get("content") if isinstance(message, dict) else message.content)
        for message in repair_messages
    )
    assert "unsupported_or_tag_only_output" in repair_text
    final_model_messages = agent.model.call_args_list[-1].args[0]
    continuation_text = "\n".join(
        str(message.get("content") if isinstance(message, dict) else message.content)
        for message in final_model_messages
    )
    assert "Do not return only text again" in continuation_text
    assert "unsupported_or_tag_only_output" not in continuation_text
    assert "bare answer" not in continuation_text
    assert isinstance(results[-1], FinalAnswerStep)
    assert results[-1].output == "42"


def test_step_stream_checkpoint2_mask(monkeypatch):
    """Screen tool output before publishing it to history, observers or spans."""
    rule = GuardrailRule(name="pii", pattern="机密信息", severity="mask")
    agent = _make_step_agent(
        rule,
        messages=[_msg("user", "hello")],
        model_output="<code>print(1)</code>",
    )
    code_output = MagicMock()
    code_output.output = "result: 机密信息 here"
    code_output.logs = "printed: 机密信息\n"
    code_output.is_final_answer = True
    agent.python_executor.return_value = code_output
    agent.verification_controller.config.step_verification_enabled = False
    agent.verification_controller.config.final_verification_enabled = False
    monitoring = MagicMock()
    phase = MagicMock()
    monkeypatch.setattr(core_agent, "get_monitoring_manager", lambda: monitoring)
    monkeypatch.setattr(phase_capture, "trace_phase", lambda *args, **kwargs: phase)
    action_step = MagicMock()
    results = list(agent._step_stream(action_step))
    obs = str(action_step.observations)
    assert "机密信息" not in obs
    assert "***" in obs
    monitoring.set_tool_output.assert_called_once()
    output = monitoring.set_tool_output.call_args.args[0]
    assert "printed: ***" in str(output) and "result: *** here" in str(output)
    assert "机密信息" not in str(output)
    phase.__enter__.return_value.set_output.assert_not_called()
    assert "机密信息" not in str(agent.observer.add_message.call_args_list)
    assert "机密信息" not in str(results[-1].output)


def test_interpreter_span_keeps_guarded_failure_diagnostics_safe(monkeypatch):
    """The trace must not attach an unscreened exception from the interpreter."""
    rule = GuardrailRule(name="pii", pattern="机密信息", severity="mask")
    agent = _make_step_agent(rule, messages=[_msg("user", "hello")], model_output="<code>print(1)</code>")
    agent.verification_controller.config.step_verification_enabled = False
    agent.python_executor.side_effect = RuntimeError("execution failed: 机密信息")
    monitoring = MagicMock()
    monkeypatch.setattr(core_agent, "get_monitoring_manager", lambda: monitoring)

    with pytest.raises(core_agent.AgentExecutionError, match=r"execution failed: \*\*\*"):
        list(agent._step_stream(MagicMock()))

    assert monitoring.trace_tool_call.call_args.kwargs["safe_diagnostics"] is True
    monitoring.set_tool_output.assert_not_called()


def test_valid_action_resets_consecutive_protocol_errors():
    """Any syntactically valid action resets the consecutive protocol-error counter."""
    rule = GuardrailRule(name="irrelevant", pattern="never-match", severity="block")
    agent = _make_step_agent(
        rule,
        messages=[_msg("user", "hello")],
        model_output="<code>print(1)</code>",
    )
    agent._consecutive_protocol_errors = 2
    code_output = MagicMock(output="ok", logs="", is_final_answer=False)
    agent.python_executor.return_value = code_output
    agent.verification_controller.config.step_verification_enabled = False
    action_step = MagicMock()

    list(agent._step_stream(action_step))

    assert agent._consecutive_protocol_errors == 0


def test_ac_018_ac_019_reasoning_and_multiple_code_blocks_execute_as_one_action():
    """A mainstream reasoning prefix and adjacent blocks form one logical Action."""
    rule = GuardrailRule(name="irrelevant", pattern="never-match", severity="block")
    agent = _make_step_agent(
        rule,
        messages=[_msg("user", "hello")],
        model_output=(
            "<think>Use two dependent tools.</think>\n"
            "<code>a = tool_a()</code>\n"
            "<code>b = tool_b(a)\nprint(b)</code>"
        ),
    )
    agent._consecutive_protocol_errors = 2
    agent._protocol_repair_messages = []
    agent.model.supports_deferred_attempt_commit = True
    agent.model.return_value.model_attempt_id = "accepted-mainstream-output"
    agent.model.return_value.model_attempt_number = 1
    agent.model.return_value.model_attempt_commit_deferred = True
    code_output = MagicMock(output="ok", logs="", is_final_answer=False)
    agent.python_executor.return_value = code_output
    agent.verification_controller.config.step_verification_enabled = False
    action_step = MagicMock()

    results = list(agent._step_stream(action_step))

    expected_code = "a = tool_a()\n\nb = tool_b(a)\nprint(b)"
    agent.python_executor.assert_called_once_with(expected_code)
    assert action_step.code_action == expected_code
    assert len(action_step.tool_calls) == 1
    assert action_step.tool_calls[0].arguments == expected_code
    assert agent._consecutive_protocol_errors == 0
    assert agent._protocol_repair_messages == []
    agent.observer.commit_model_attempt.assert_called_once_with(
        "accepted-mainstream-output", 1
    )
    agent.observer.rollback_model_attempt.assert_not_called()
    assert len(results) == 1


def test_step_stream_checkpoint3_except_block():
    """Checkpoint ③: a stashed refusal raises a trusted runtime final."""
    rule = GuardrailRule(
        name="destructive_rm",
        pattern=r"(?<![A-Za-z])rm\s+(-[A-Za-z]*[rfRF]|--recursive|--force)",
        severity="block",
    )
    agent = _make_step_agent(
        rule,
        messages=[_msg("user", "hello")],
        model_output="<code>print(1)</code>",
    )
    agent.python_executor.side_effect = Exception("tool blocked")
    agent.verification_controller.pending_tool_block_refusal = "blocked refusal text"
    agent.verification_controller.config.step_verification_enabled = False
    action_step = MagicMock()
    with pytest.raises(RuntimeFinalAnswer) as exc_info:
        next(agent._step_stream(action_step))
    assert exc_info.value.source == "guardrail_tool_input"
    assert "blocked refusal text" in str(action_step.model_output)


def test_step_stream_checkpoint3_tool_input_blocked_error_isinstance_branch():
    """Checkpoint ③: python_executor raises ToolInputBlockedError directly (no stashed
    pending_refusal) → the isinstance(e, ToolInputBlockedError) branch picks up e.refusal
    → trusted runtime final ends the run (no retry loop)."""
    rule = GuardrailRule(
        name="destructive_rm",
        pattern=r"(?<![A-Za-z])rm\s+(-[A-Za-z]*[rfRF]|--recursive|--force)",
        severity="block",
    )
    agent = _make_step_agent(
        rule,
        messages=[_msg("user", "hello")],
        model_output="<code>print(1)</code>",
    )
    refusal_text = "I cannot run rm -rf (blocked by rule 'destructive_rm')."
    # No stashed pending_tool_block_refusal — rely on isinstance(e, ToolInputBlockedError).
    assert getattr(agent.verification_controller, "pending_tool_block_refusal", None) is None
    agent.python_executor.side_effect = ToolInputBlockedError(refusal_text, agent.logger)
    agent.verification_controller.config.step_verification_enabled = False
    action_step = MagicMock()
    with pytest.raises(RuntimeFinalAnswer) as exc_info:
        next(agent._step_stream(action_step))
    assert exc_info.value.source == "guardrail_tool_input"
    assert action_step.model_output == refusal_text


def test_step_stream_generic_exec_error_raises_agent_execution_error():
    """Checkpoint ③: a non-block exec error (no pending_refusal, not ToolInputBlockedError)
    falls through the refusal guard and raises AgentExecutionError."""
    from nexent.core.agents.cores.smolagents.core_agent import AgentExecutionError
    rule = GuardrailRule(name="pii", pattern="机密信息", severity="block")
    agent = _make_step_agent(
        rule, messages=[_msg("user", "hello")], model_output="<code>print(1)</code>",
    )
    # Plain exec error, no stashed refusal, not a ToolInputBlockedError.
    agent.python_executor.side_effect = RuntimeError("exec boom")
    agent.verification_controller.config.step_verification_enabled = False
    action_step = MagicMock()
    with pytest.raises(AgentExecutionError):
        next(agent._step_stream(action_step))
    assert action_step.model_output != "exec boom"  # refusal path not taken


def test_step_stream_wrapped_mcp_timeout_bypasses_agent_retry():
    """A timeout wrapped by the local executor must escape as a non-retryable error."""
    rule = GuardrailRule(name="pii", pattern="鏈哄瘑淇℃伅", severity="block")
    agent = _make_step_agent(
        rule, messages=[_msg("user", "hello")], model_output="<code>slow_tool()</code>",
    )
    agent.python_executor.side_effect = RuntimeError(
        "Code execution failed: MCPToolTimeoutError: "
        "MCP tool request timed out after 10 seconds"
    )
    agent.verification_controller.config.step_verification_enabled = False

    stream = agent._step_stream(MagicMock())
    with pytest.raises(MCPToolTimeoutError):
        next(stream)


def test_step_stream_generic_timeout_remains_agent_execution_error():
    """A non-MCP executor timeout must not be reported as an MCP timeout."""
    from nexent.core.agents.cores.smolagents.core_agent import AgentExecutionError

    rule = GuardrailRule(name="pii", pattern="機密信息", severity="block")
    agent = _make_step_agent(
        rule, messages=[_msg("user", "hello")], model_output="<code>slow_code()</code>",
    )
    agent.python_executor.side_effect = TimeoutError("local code execution timed out")
    agent.verification_controller.config.step_verification_enabled = False

    stream = agent._step_stream(MagicMock())
    with pytest.raises(AgentExecutionError):
        next(stream)


def test_step_stream_native_mcp_timeout_preserves_error_identity():
    """A native MCP timeout is re-raised unchanged by the executor guard."""
    rule = GuardrailRule(name="pii", pattern="机密信息", severity="block")
    agent = _make_step_agent(
        rule, messages=[_msg("user", "hello")], model_output="<code>slow_tool()</code>",
    )
    timeout_error = MCPToolTimeoutError(
        "MCP tool request timed out after 10 seconds"
    )
    agent.python_executor.side_effect = timeout_error
    agent.verification_controller.config.step_verification_enabled = False

    stream = agent._step_stream(MagicMock())
    with pytest.raises(MCPToolTimeoutError) as exc_info:
        next(stream)

    assert exc_info.value is timeout_error


def test_step_stream_precheck_action_scope_blocking_raises_before_exec():
    """Checkpoint precheck: code_action with a dangerous term (os.system) fails the
    action_scope check (blocking) → AgentExecutionError raised before the tool runs."""
    from nexent.core.agents.cores.smolagents.core_agent import AgentExecutionError
    rule = GuardrailRule(name="pii", pattern="机密信息", severity="block")
    agent = _make_step_agent(
        rule,
        messages=[_msg("user", "hello")],
        model_output="<code>import os; os.system('ls')</code>",
    )
    # step_verification_enabled defaults to True → precheck runs.
    exec_output = MagicMock()
    exec_output.output = "ran"
    exec_output.logs = ""
    exec_output.is_final_answer = False
    agent.python_executor.return_value = exec_output
    action_step = MagicMock()
    with pytest.raises(AgentExecutionError):
        next(agent._step_stream(action_step))
    assert agent.python_executor.call_count == 0  # blocked at precheck, never executed


def test_run_return_full_result_aggregates_token_usage_success_state():
    """run(return_full_result=True): sums ActionStep.token_usage across memory.steps and
    reports state=success when the last step has no error."""
    from smolagents.agents import RunResult
    from smolagents.memory import ActionStep, FinalAnswerStep
    from smolagents.monitoring import Timing, TokenUsage

    rule = GuardrailRule(name="pii", pattern="机密信息", severity="block")
    agent = _make_step_agent(rule, messages=[_msg("user", "hello")])
    agent.max_steps = 5
    agent.initialize_system_prompt = MagicMock(return_value="system prompt")
    agent.state = {}
    agent.return_full_result = True
    agent.tools = {}
    agent.managed_agents = {}
    agent.memory.steps = [
        ActionStep(step_number=1, timing=Timing(0, 1), token_usage=TokenUsage(10, 5)),
    ]
    agent.memory.get_full_steps = MagicMock(return_value=[{"step": 1}])
    agent._run_stream = MagicMock(return_value=iter([FinalAnswerStep(output="answer")]))

    result = agent.run("do task", return_full_result=True)
    assert isinstance(result, RunResult)
    assert result.output == "answer"
    assert result.state == "success"
    assert result.token_usage.input_tokens == 10
    assert result.token_usage.output_tokens == 5


def test_managed_agent_call_wraps_run_result_into_report():
    """__call__ (managed agent): renders the managed_agent report template around the
    sub-agent's run output."""
    from smolagents.agents import RunResult
    from smolagents.monitoring import Timing

    rule = GuardrailRule(name="pii", pattern="机密信息", severity="block")
    agent = _make_step_agent(rule, messages=[_msg("user", "hello")])
    agent.name = "subagent"
    agent.state = {}
    agent.prompt_templates = {
        "managed_agent": {
            "task": "{{task}}",
            "report": "Report from {{name}}: {{final_answer}}",
        }
    }
    agent.provide_run_summary = False
    agent.run = MagicMock(return_value=RunResult(
        output="done", token_usage=None, steps=[], timing=Timing(0, 1), state="success"))

    answer = agent.__call__("subtask")
    assert "Report from subagent: done" in answer


def test_guardrail_wrap_tools_handles_non_dict_container():
    """_guardrail_wrap_tools falls back to iterating the container directly when
    it has no .values() (e.g. a list/tuple of managed agents)."""
    rule = GuardrailRule(name="pii", pattern="机密信息", severity="block")
    controller = _make_controller(rule)
    tool = _Tool("send_email", lambda body: f"sent: {body}")
    # managed_agents as a list (no .values()) -> exercises except AttributeError.
    agent = _shim_with_tools(controller, {}, managed_agents=[tool])
    CoreAgent._guardrail_wrap_tools(agent)
    assert getattr(tool, "_guardrail_wrapped", False) is True


def test_append_verification_feedback_sets_observations_when_empty():
    """_append_verification_feedback: when action_step.observations is empty,
    it is set (not appended) to the feedback string (the else branch)."""
    from nexent.core.agents.cores.smolagents.verification import VerificationResult
    rule = GuardrailRule(name="pii", pattern="机密信息", severity="block")
    agent = _make_step_agent(rule, messages=[_msg("user", "hello")])
    result = MagicMock(spec=VerificationResult)
    result.failed_criteria = []
    result.repair_instruction = "fix it"
    result.event = "guardrail_input"
    result.severity = "warning"
    action_step = MagicMock()
    action_step.observations = ""  # falsy -> else branch
    agent._append_verification_feedback(action_step, result)
    assert action_step.observations  # set to a non-empty feedback string
    assert "fix it" in action_step.observations


def test_execution_history_deduplicates_printed_return_and_preserves_mask():
    rule = GuardrailRule(name="unmatched", pattern="never-match", severity="mask")
    agent = _make_step_agent(rule, messages=[_msg("user", "hello")], model_output="<code>print(1)</code>")
    agent.python_executor.return_value = types.SimpleNamespace(output="actual result", logs="actual result\n", is_final_answer=False)
    agent.verification_controller.config.step_verification_enabled = False
    action_step = types.SimpleNamespace(step_number=1)
    list(agent._step_stream(action_step))
    assert action_step.execution_fields == {"OUTPUT": "actual result\n"}
    assert action_step.action_output == "actual result"
