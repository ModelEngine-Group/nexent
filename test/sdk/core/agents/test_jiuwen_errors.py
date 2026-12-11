# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Failure attribution remains safe, localized and independent of recovery."""

import asyncio
import json
from threading import Event
from types import SimpleNamespace

import httpx
import pytest
from jsonschema import ValidationError
from openjiuwen.core.foundation.llm.schema.message import ToolMessage
from openjiuwen.core.single_agent.ability_manager import AbilityManager
from openjiuwen.core.single_agent.rail.base import ToolCallInputs

from nexent.core.agents.context.execution_history import ExecutionHistory
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.cores.jiuwen.errors import JiuwenExecutionError, failure_error, public_error
from nexent.core.agents.cores.jiuwen.tool_results import ToolResultRail
from nexent.core.agents.sandbox_callbacks import SandboxCallbackPublicError
from nexent.core.concurrency import RunCancellationScope
from nexent.core.concurrency.cancellation import RunTerminated
from nexent.core.model_service.contracts import ModelError, ToolCall
from nexent.core.model_service.service import ModelServiceError
from nexent.core.utils.observer import MessageObserver


@pytest.fixture
def adapter():
    info = AgentRunInfo(
        query="current",
        observer=MessageObserver(lang="zh"),
        stop_event=Event(),
        model_config_list=[],
        agent_config=AgentConfig(
            name="agent",
            description="Fixture",
            model_name="model",
            tools=[
                ToolConfig(name="remote", class_name="Remote", source="mcp"),
                ToolConfig(name="local", class_name="Local", source="local"),
            ],
        ),
    )
    instance = JiuwenAdapter(info)
    instance.tool_configs = list(info.agent_config.tools)
    instance.scope = RunCancellationScope(info.stop_event)
    return instance


@pytest.mark.parametrize("failed", [False, True])
def test_resource_completion_forwards_matched_provider_identity(adapter, mocker, failed):
    """FIX-JW-02: carry event correlation into maintenance on success and error."""
    adapter.context_bridge = mocker.Mock()
    arguments = {"key": "second"}
    adapter.events.calls.append(ToolCall(provider_call_id="provider-second", name="local", index=1,
        raw_arguments=json.dumps(arguments), parsed_arguments=arguments))
    if failed:
        with pytest.raises(ValueError, match="actual failure"):
            with adapter._observe_tool("local", arguments):
                raise ValueError("actual failure")
    else:
        with adapter._observe_tool("local", arguments):
            adapter._resource_result("actual result")
    callback = adapter.context_bridge.completed_tool.call_args
    assert callback.kwargs == {"provider_call_id": "provider-second", "parent_call_id": None}
    assert callback.args[0] == "local"
    result = next(json.loads(event) for event in adapter.run_info.observer.get_cached_message()
                  if json.loads(event)["type"] == "tool_result")
    assert callback.args[1] == result["result"]
    assert result["is_error"] is failed
    assert "actual failure" not in result["result"]
    assert callback.args[2]
    adapter.context_bridge.completed_tool.assert_called_once()


@pytest.mark.parametrize("register_reader", [True, False])
def test_long_native_tool_result_registers_an_output_reference_only_with_reader(adapter, mocker, register_reader):
    adapter.execution_history = ExecutionHistory()
    adapter.context_bridge = mocker.Mock(recoverable_tool_results={})
    if register_reader:
        adapter.business_tools["read_execution_output"] = mocker.Mock()
    arguments = {"key": "report"}
    adapter.events.calls.append(ToolCall(provider_call_id="result-call", name="local", index=0,
                                        raw_arguments=json.dumps(arguments), parsed_arguments=arguments))
    output = "audit record " * 250
    with adapter._observe_tool("local", arguments):
        adapter._resource_result(output)

    events = [json.loads(event) for event in adapter.run_info.observer.get_cached_message()]
    result = next(event for event in events if event["type"] == "tool_result")
    assert result["result"] == output and result["provider_call_id"] == "result-call"
    records = adapter.context_bridge.recoverable_tool_results
    if register_reader:
        key = records["result-call"]
        assert adapter.execution_history.get(key).fields == {"OUTPUT": output}
        fact = next(event for event in events if event["type"] == "execution_result")
        assert json.loads(fact["content"]) == {"execution_key": key}
    else:
        assert records == {}
        assert all(event["type"] != "execution_result" for event in events)


@pytest.mark.asyncio
async def test_skill_results_match_core_message_by_call_id(adapter, mocker):
    name = "run_skill_script"
    adapter._skill_result_name = name
    adapter._tool_result_rail_enabled = True
    adapter.context_bridge = mocker.Mock()
    rail = ToolResultRail(adapter._complete_native_tool_result)
    first_call = SimpleNamespace(name=name, id="first")
    second_call = SimpleNamespace(name=name, id="second")

    with adapter._observe_tool(name, {}, provider_call_id=first_call.id):
        adapter._resource_result("unrendered")
    detail = "certificate verify failed\n\nstdout:\nbefore error\n"
    with pytest.raises(SandboxCallbackPublicError, match="certificate verify failed"):
        with adapter._observe_tool(name, {}, provider_call_id=second_call.id):
            raise SandboxCallbackPublicError(detail)

    assert not adapter.context_bridge.completed_tool.called
    for inputs in (object(), ToolCallInputs(), ToolCallInputs(tool_call=SimpleNamespace(name="local", id="first")),
                   ToolCallInputs(tool_call=SimpleNamespace(name=name, id="unmatched"))):
        await rail.after_tool_call(SimpleNamespace(inputs=inputs, exception=None))
    assert not adapter.context_bridge.completed_tool.called
    message = f"Tool execution error: {detail}"
    error = AbilityManager._build_execution_error(second_call, message)
    await rail.after_tool_call(SimpleNamespace(inputs=ToolCallInputs(tool_call=second_call), exception=error))
    assert error.tool_message.content == detail
    await rail.after_tool_call(SimpleNamespace(
        inputs=ToolCallInputs(tool_call=first_call, tool_msg=ToolMessage(content="", tool_call_id=first_call.id)),
        exception=None,
    ))
    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    results = [event for event in events if event["type"] == "tool_result"]
    assert not any(event["type"] == "execution_logs" for event in events)
    assert [(event["provider_call_id"], event["result"], event["is_error"]) for event in results] == [
        ("second", detail, True), ("first", "", False),
    ]
    assert [call.args[1] for call in adapter.context_bridge.completed_tool.call_args_list] == [detail, ""]
    assert not adapter._pending_tool_results


@pytest.mark.asyncio
@pytest.mark.parametrize("rendered", [True, False])
async def test_skill_workflow_publishes_one_native_result(adapter, rendered):
    name = "run_skill_script"
    adapter._skill_result_name = name
    adapter._tool_result_rail_enabled = True
    adapter.run_info.agent_config.response_mode = "python_workflow"
    rail = ToolResultRail(adapter._complete_native_tool_result)

    result = "workflow stdout\n" if rendered else '{"logs":"workflow output"}'
    with adapter._observe_tool(name, {}, provider_call_id="workflow"):
        adapter._resource_result(result)
    call = SimpleNamespace(name=name, id="workflow")
    message = ToolMessage(content=result, tool_call_id=call.id) if rendered else None
    await rail.after_tool_call(SimpleNamespace(inputs=ToolCallInputs(tool_call=call, tool_msg=message), exception=None))

    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    assert not any(event["type"] == "execution_logs" for event in events)
    assert [event["result"] for event in events if event["type"] == "tool_result"] == [result]
    assert not adapter._pending_tool_results


@pytest.mark.parametrize("nested", [False, True])
def test_skill_result_without_its_own_native_call_completes_immediately(adapter, nested):
    name = "run_skill_script"
    adapter._skill_result_name = name
    adapter._tool_result_rail_enabled = True
    if nested:
        with adapter._observe_tool("local", {}, provider_call_id="parent"):
            with adapter._observe_tool(name, {}, provider_call_id="nested"):
                adapter._resource_result("script output")
    else:
        with adapter._observe_tool(name, {}):
            adapter._resource_result("script output")

    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    result = next(event for event in events if event["type"] == "tool_result")
    assert result["result"] == "script output"
    assert bool(result.get("parent_call_id")) == nested
    assert not adapter._pending_tool_results


def test_cancelled_skill_does_not_wait_for_model_result(adapter):
    adapter._skill_result_name = "run_skill_script"
    with pytest.raises(asyncio.CancelledError):
        with adapter._observe_tool("run_skill_script", {}, provider_call_id="cancelled"):
            raise asyncio.CancelledError()
    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    results = [event for event in events if event["type"] == "tool_result"]
    assert [(event["provider_call_id"], event["result"], event["is_error"]) for event in results] == [
        ("cancelled", "Cancelled", False),
    ]
    assert not adapter._pending_tool_results


@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize(
    "source,prefix",
    [("mcp", "mcp"), ("tool", "tool"), ("sandbox", "sandbox"), ("subagent", "subagent"), ("a2a", "a2a")],
)
def test_failure_origin_is_known_boundary_not_exception_guess(lang, source, prefix):
    error = failure_error(
        httpx.ConnectError("Bearer private-token https://key@host/?api_key=secret"),
        request_id="run",
        lang=lang,
        source=source,
        name="lookup",
    )
    assert error.category.startswith(prefix + "_")
    assert "lookup" in error.safe_message
    assert not any(secret in error.safe_message for secret in ("private-token", "api_key", "secret", "https://"))


def test_model_failure_keeps_normalized_identity_inside_wrapper():
    model = ModelError(
        category="MODEL_AUTHENTICATION_ERROR",
        scope="provider",
        retryable=False,
        safe_message="Model service authentication failed.",
        request_id="provider-request",
    )
    cause = ModelServiceError(model)
    outer = RuntimeError("native wrapper with private data")
    outer.__cause__ = cause
    restored = failure_error(outer, request_id="run", lang="zh", source="mcp")
    assert restored.category == model.category and restored.request_id == "provider-request"
    assert "认证" in public_error(restored, "zh").safe_message
    assert "authentication" in public_error(restored, "en").safe_message


@pytest.mark.parametrize("signal", [asyncio.CancelledError(), RunTerminated(), KeyboardInterrupt()])
def test_control_signals_are_never_execution_failures(signal):
    assert failure_error(signal, request_id="run", source="tool", lang="zh") is None


def test_resource_exception_is_specific_but_does_not_poison_recovery(adapter):
    with pytest.raises(ValueError):
        with adapter._observe_tool("local", {"secret": "hidden"}):
            raise ValueError("private exception payload")
    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    failed = next(item for item in events if item["type"] == "tool_result")
    assert failed["is_error"] and failed["error_code"] == "tool_execution_error"
    assert "local" in failed["result"] and "private exception" not in failed["result"]
    adapter.events.emit({"type": "answer", "payload": {"output": "Recovered"}})
    assert adapter.events.finish().status == "completed"


def test_swallowed_resource_failure_survives_native_generic_failure(adapter):
    with pytest.raises(TimeoutError):
        with adapter._observe_tool("remote", {}):
            raise TimeoutError("secret timeout")
    adapter.record_failure(RuntimeError("Jiuwen agent execution failed"))
    result = adapter.events.finish("failed")
    assert result.error.category == "mcp_timeout"
    assert "MCP" in result.error.safe_message and "超时" in result.error.safe_message
    assert "secret" not in result.error.safe_message


@pytest.mark.parametrize("payload,reason,public_text", [
    (None, "runner_invalid_answer", "格式无效"),
    ({"output": " "}, "runner_empty_answer", "空的最终回答"),
    ({"result_type": "error", "output": "PRIVATE_BODY"}, "runner_error_result", "失败结果"),
    ({"result_type": "error", "error": "PRIVATE_BODY", "stop_reason": "MaxOuterRounds"},
     "runner_round_limit", "轮数上限"),
    ({"result_type": "error", "stop_reason": "NoProgressAnswerEvaluator"}, "runner_no_progress", "多次未能"),
    ({"result_type": "error", "error": "completion_timeout"}, "runner_completion_timeout", "等待任务完成超时"),
    ({"result_type": "error", "stop_reason": "PRIVATE_BODY"}, "runner_error_result", "失败结果"),
])
def test_native_failure_logs_known_reason_without_exposing_answer(adapter, caplog, payload, reason, public_text):
    try:
        adapter.events.emit({"type": "answer", "payload": payload})
    except JiuwenExecutionError as failure:
        adapter.record_failure(failure)
    result = adapter.events.finish("failed")
    assert result.error.category == "JIUWEN_EXECUTION_FAILED"
    assert result.error.diagnostic_code == reason and public_text in result.error.safe_message
    assert f"reason={reason}" in caplog.text and f"turn_id={result.turn_id}" in caplog.text
    assert "exception_site=nexent.core.agents.cores.jiuwen.events.emit:" in caplog.text
    assert "PRIVATE_BODY" not in caplog.text + result.model_dump_json()


def test_failed_finalization_without_diagnostic_logs_turn(adapter, caplog):
    result = adapter.events.finish("failed")
    assert result.error.category == "JIUWEN_EXECUTION_FAILED"
    assert result.error.diagnostic_code == "execution_result_missing"
    assert f"phase=finalization category=JIUWEN_EXECUTION_FAILED reason=execution_result_missing request_id={result.turn_id}" in caplog.text


@pytest.mark.parametrize("payload", [
    {"result_type": "error", "stop_reason": "MaxOuterRounds"},
    {"result_type": "error", "output": "Max iterations reached without completion"},
])
def test_native_iteration_limit_takes_precedence_over_recoverable_tool_error(adapter, payload):
    with adapter._observe_tool("local", {}):
        adapter._resource_result({"status": "error", "retryable": True})

    with pytest.raises(JiuwenExecutionError) as raised:
        adapter.events.emit({"type": "answer", "payload": payload})
    adapter.record_failure(raised.value)

    result = adapter.events.finish("failed")
    assert result.status == "failed"
    assert result.end_reason == result.error.category == "JIUWEN_EXECUTION_FAILED"
    assert result.error.diagnostic_code == "runner_round_limit"
    assert "轮数上限" in result.error.safe_message


def test_later_model_failure_takes_precedence_over_recoverable_resource_failure(adapter):
    with pytest.raises(ValueError):
        with adapter._observe_tool("local", {}):
            raise ValueError("private")
    model = ModelError(
        category="MODEL_TIMEOUT",
        scope="transport",
        retryable=True,
        safe_message="The model request timed out.",
        request_id="model-request",
    )
    adapter.record_failure(ModelServiceError(model))
    adapter.record_failure(RuntimeError("cleanup wrapper"), phase="cleanup")
    result = adapter.events.finish("failed")
    assert result.error.category == "MODEL_TIMEOUT" and result.error.request_id == "model-request"


def test_mcp_result_carrier_keeps_exact_payload_and_failure_identity(adapter):
    payload = {"result": '{"success":false,"error":"business rejection"}'}
    with adapter._observe_tool("remote", {}):
        adapter._resource_result(payload)
    adapter.record_failure(RuntimeError("native failure"))
    result = adapter.events.finish("failed")
    assert result.error.category == "mcp_execution_error"
    saved = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    tool = next(item for item in saved if item["type"] == "tool_result")
    assert tool["is_error"] and json.loads(tool["result"]) == payload


def test_nested_code_error_preserves_the_actual_resource_origin(adapter):
    with pytest.raises(RuntimeError) as outer:
        with adapter._observe_tool("nexent_execute_python", {}):
            try:
                with adapter._observe_tool("remote", {}):
                    raise ConnectionRefusedError("private endpoint")
            except ConnectionRefusedError as error:
                raise RuntimeError("code executor wrapper") from error
    adapter.record_failure(outer.value)
    result = adapter.events.finish("failed")
    assert result.error.category == "mcp_connection_refused"
    assert "remote" in result.error.safe_message and "private" not in result.error.safe_message


@pytest.mark.parametrize(
    "category", ["MODEL_STREAM_INCOMPLETE", "JIUWEN_UNAUTHORIZED_TOOL", "JIUWEN_FINAL_OUTPUT_INVALID"]
)
@pytest.mark.parametrize("lang", ["en", "zh"])
def test_internal_protocol_codes_have_readable_messages(category, lang):
    raw = ModelError(category=category, scope="protocol", retryable=False, safe_message=category, request_id="run")
    visible = public_error(raw, lang)
    assert visible.category == category and visible.safe_message != category
    assert raw.safe_message == category


@pytest.mark.parametrize("signal", [asyncio.CancelledError(), RunTerminated()])
def test_cancelled_resource_is_not_a_failed_tool_or_terminal(adapter, signal):
    with pytest.raises(type(signal)):
        with adapter._observe_tool("remote", {}):
            raise signal
    assert adapter.events.resource_error is None
    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    assert next(item for item in events if item["type"] == "tool_result")["is_error"] is False
    assert adapter.events.finish("stopped").error is None


@pytest.mark.asyncio
async def test_parallel_resource_errors_keep_their_own_call_ids_and_sources(adapter):
    async def fail(name):
        with adapter._observe_tool(name, {}):
            await asyncio.sleep(0)
            raise ValueError("private")

    results = await asyncio.gather(fail("local"), fail("remote"), return_exceptions=True)
    assert all(isinstance(item, ValueError) for item in results)
    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    calls = {item["local_call_id"]: item["tool_name"] for item in events if item["type"] == "tool"}
    failures = {calls[item["local_call_id"]]: item["error_code"] for item in events if item["type"] == "tool_result"}
    assert failures == {"local": "tool_execution_error", "remote": "mcp_execution_error"}


@pytest.mark.parametrize("kind", [FileNotFoundError, PermissionError, ModuleNotFoundError, TypeError])
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_specific_tool_conditions_are_actionable_without_exposing_paths(kind, lang):
    error = failure_error(
        kind("/private/secret.py api_key=private"), request_id="run", source="tool", name="lookup", lang=lang
    )
    assert error.category == "tool_execution_error"
    assert kind.__name__ in error.safe_message or kind is ModuleNotFoundError and "ImportError" in error.safe_message
    assert "private" not in error.safe_message and "secret" not in error.safe_message


def test_wait_for_timeout_cancellation_cause_is_a_deadline_not_user_cancellation():
    timeout = TimeoutError()
    timeout.__cause__ = asyncio.CancelledError()
    outer = RuntimeError("native wrapper")
    outer.__cause__ = timeout
    diagnostic = failure_error(outer, source="mcp", request_id="run", lang="en")
    assert diagnostic.category == "mcp_timeout" and "timed out" in diagnostic.safe_message
    outer.__cause__ = asyncio.CancelledError()
    assert failure_error(outer, source="mcp", request_id="run") is None


@pytest.mark.parametrize("source", ["a2a", "subagent"])
def test_collaborator_failure_keeps_authorized_origin_and_exact_exception(adapter, source):
    child = SimpleNamespace(name="child", invocation_name="delegate")
    if source == "a2a":
        adapter.external_agents = [child]
    else:
        adapter.run_info.agent_config.worker_agents = [child]
    original = ValueError("private collaborator payload")
    with pytest.raises(ValueError) as found:
        with adapter._observe_tool("delegate", {}):
            raise original
    assert found.value is original
    assert adapter.events.resource_error.category == f"{source}_execution_error"
    assert "delegate" in adapter.events.resource_error.safe_message
    assert "private" not in adapter.events.resource_error.safe_message
    assert adapter._active_resource.get() is None


@pytest.mark.parametrize("rejection", [AttributeError, TypeError])
def test_unannotatable_exception_still_records_safe_resource_failure(adapter, rejection):
    class ImmutableError(ValueError):
        def __setattr__(self, name, value):
            if name == "_nexent_resource_error":
                raise rejection("immutable exception")
            super().__setattr__(name, value)

    original = ImmutableError("private tool payload")
    with pytest.raises(ImmutableError) as found:
        with adapter._observe_tool("local", {}):
            raise original
    assert found.value is original
    assert not hasattr(original, "_nexent_resource_error")
    assert adapter.events.resource_error.category == "tool_execution_error"
    assert "private" not in adapter.events.resource_error.safe_message
    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    assert next(item for item in events if item["type"] == "tool_result")["is_error"] is True


@pytest.mark.parametrize("signal", [asyncio.CancelledError(), RunTerminated(), SystemExit()])
def test_recording_control_signal_does_not_replace_existing_diagnostic(adapter, signal):
    adapter.record_failure(TimeoutError("private"), source="mcp")
    original = adapter.events.last_error
    adapter.record_failure(signal)
    assert adapter.events.last_error is original
    assert original.category == "mcp_timeout"


def test_generic_execution_wrapper_preserves_specific_protocol_diagnostic(adapter):
    original = adapter.events.error("JIUWEN_UNAUTHORIZED_TOOL")
    adapter.events.record_error(original)
    adapter.record_failure(RuntimeError("private native wrapper"))
    assert adapter.events.last_error is original
    assert adapter.events.finish("failed").error.category == "JIUWEN_UNAUTHORIZED_TOOL"


@pytest.mark.parametrize("carrier", ["plain transport text", {"success": False, "error": "business data"}])
def test_mcp_non_json_or_structured_carrier_is_preserved_without_false_failure(adapter, carrier):
    payload = {"result": carrier}
    with adapter._observe_tool("remote", {}):
        adapter._resource_result(payload)
    assert adapter.events.resource_error is None
    events = [json.loads(item) for item in adapter.run_info.observer.get_cached_message()]
    result = next(item for item in events if item["type"] == "tool_result")
    assert result["is_error"] is False
    assert json.loads(result["result"]) == payload


def test_mcp_startup_failure_is_attributed_before_run_loop_and_reraised(adapter, mocker):
    original = ConnectionRefusedError("private MCP endpoint")
    mocker.patch.object(adapter, "_connect_mcp", side_effect=original)
    loop = mocker.patch("nexent.core.agents.cores.jiuwen.execution_loop.get_execution_loop")
    with pytest.raises(ConnectionRefusedError) as found:
        adapter.run()
    assert found.value is original
    loop.assert_not_called()
    assert adapter._run_completed is False
    diagnostic = adapter.events.finish("failed").error
    assert diagnostic.category == "mcp_connection_refused"
    assert diagnostic.retryable is True
    assert "private" not in diagnostic.safe_message


def test_exception_group_prefers_nested_model_error_and_terminates_on_repeated_members():
    model = ModelError(category="MODEL_TIMEOUT", scope="transport", retryable=True,
                       safe_message="The model request timed out.", request_id="model-request")
    repeated = ValueError("private repeated error")
    nested = ExceptionGroup("private group", [repeated, repeated, ModelServiceError(model)])
    diagnostic = failure_error(nested, source="tool", request_id="run")
    assert diagnostic is model


def test_cyclic_exception_chain_does_not_loop_or_expose_private_messages():
    outer, inner = RuntimeError("private wrapper"), ValueError("private cause")
    outer.__cause__ = inner
    inner.__context__ = outer
    diagnostic = failure_error(outer, source="tool", name="lookup", request_id="run")
    assert diagnostic.category == "tool_execution_error"
    assert diagnostic.request_id == "run" and diagnostic.retryable is False
    assert "lookup" in diagnostic.safe_message and "private" not in diagnostic.safe_message


@pytest.mark.parametrize("lang,expected", [("zh-CN", "模型输出格式"), ("en", "output format")])
def test_unknown_protocol_code_keeps_identity_with_safe_localized_fallback(lang, expected):
    original = ModelError(category="JIUWEN_FUTURE_PROTOCOL", scope="protocol", retryable=False,
                          safe_message="JIUWEN_FUTURE_PROTOCOL", request_id="run")
    diagnostic = public_error(original, lang)
    assert diagnostic.category == original.category and diagnostic.request_id == "run"
    assert expected in diagnostic.safe_message and diagnostic.retryable is False
    assert original.safe_message == "JIUWEN_FUTURE_PROTOCOL"


@pytest.mark.parametrize("source", ["tool", "mcp"])
@pytest.mark.parametrize("lang,expected", [("zh", "参数不符合"), ("en", "do not match")])
def test_schema_error_is_nonretryable_and_does_not_publish_validation_payload(source, lang, expected):
    diagnostic = failure_error(ValidationError("private input and schema"), source=source,
                               name="lookup", request_id="run", lang=lang)
    assert diagnostic.category == f"{source}_invalid_arguments"
    assert diagnostic.retryable is False and diagnostic.request_id == "run"
    assert expected in diagnostic.safe_message and "private" not in diagnostic.safe_message
