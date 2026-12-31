# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The model bridge records rejected calls before any action can be dispatched."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from nexent.core.agents.cores.jiuwen.model import JiuwenServiceModel
from nexent.core.concurrency.cancellation import RunCancellationScope
from nexent.core.model_service.contracts import AssistantMessage, ToolCall
from nexent.core.model_service.service import ModelServiceError
from nexent.monitor.span_processor import MonitoringSpanProcessor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from test_jiuwen_model_service import MESSAGES, TOOLS, message
from test_jiuwen_model_service import saved_profile as saved_profile  # noqa: PLC0414 - Shared pytest fixture.


@pytest.fixture
def telemetry(monkeypatch):
    provider = TracerProvider(shutdown_on_exit=False)
    local, remote = InMemorySpanExporter(), InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(local))
    provider.add_span_processor(MonitoringSpanProcessor(SimpleSpanProcessor(remote)))
    manager = SimpleNamespace(
        is_enabled=True, _config=SimpleNamespace(capture_local_traces=True),
        tracer=provider.get_tracer("tool-validation-test"),
    )
    monkeypatch.setattr("nexent.monitor.get_monitoring_manager", lambda: manager)
    try:
        yield manager, local, remote
    finally:
        provider.shutdown()


@pytest.mark.parametrize(("parsed", "parse_error", "reason", "missing"), [
    (None, "arguments_invalid_json", "arguments_invalid_json", ()),
    ({"a": 3}, None, "arguments_required", ("b",)),
    ({"a": "PRIVATE_VALUE", "b": 3}, None, "arguments_wrong_type", ()),
])
async def test_rejected_arguments_keep_the_request_and_only_schema_diagnostics(
    telemetry, saved_profile, parsed, parse_error, reason, missing
):
    manager, local, remote = telemetry
    bad = AssistantMessage(finish_reason="tool_calls", tool_calls=[ToolCall(
        provider_call_id="provider", index=0, name="add", raw_arguments="PRIVATE_RAW", parsed_arguments=parsed,
        argument_error="INVALID_TOOL_ARGUMENTS" if parse_error else None, argument_diagnostic=parse_error,
    )])
    send = AsyncMock(side_effect=[bad, message("corrected")])
    bridge = JiuwenServiceModel(SimpleNamespace(ainvoke=send), saved_profile, RunCancellationScope())
    with manager.tracer.start_as_current_span("agent.run") as root:
        assert (await bridge.invoke(MESSAGES, tools=TOOLS)).content == "corrected"

    assert send.await_count == 2
    rejected, = [span for span in local.get_finished_spans() if span.name == "jiuwen.tool_arguments.rejected"]
    assert rejected.parent.span_id == root.get_span_context().span_id
    assert rejected.status.status_code.name == "ERROR"
    attrs = rejected.attributes
    assert attrs["nexent.business_status"] == "failed" and attrs["nexent.node.kind"] == "phase"
    assert attrs["nexent.logical_request_id"] == send.await_args_list[0].args[0].request_id
    assert attrs["nexent.logical_request_id"] != send.await_args_list[1].args[0].request_id
    assert attrs["tool.name"] == "add" and attrs["nexent.call_index"] == 0
    assert attrs["nexent.diagnostic_code"] == reason
    assert attrs.get("nexent.missing_fields", ()) == missing
    assert "PRIVATE" not in str(dict(attrs)) and not rejected.events
    assert [span.name for span in remote.get_finished_spans()] == ["agent.run"]


async def test_remote_only_capture_does_not_change_argument_failure(telemetry, saved_profile):
    manager, local, _ = telemetry
    manager._config.capture_local_traces = False
    bad = AssistantMessage(finish_reason="tool_calls", tool_calls=[ToolCall(
        provider_call_id="id", index=0, name="add", raw_arguments="{}", parsed_arguments={},
    )])
    send = AsyncMock(return_value=bad)
    bridge = JiuwenServiceModel(SimpleNamespace(ainvoke=send), saved_profile, RunCancellationScope())
    with pytest.raises(ModelServiceError) as failure:
        await bridge.invoke(MESSAGES, tools=TOOLS)
    assert failure.value.error.diagnostic_code == "arguments_required"
    assert not local.get_finished_spans()


async def test_persistent_validation_failure_keeps_bounded_schema_fields_on_each_request(telemetry, saved_profile):
    _, local, _ = telemetry
    fields = ["plain", "x" * 129, "line\nbreak", "four", "five", "six"]
    tools = [{"name": "add", "description": "Add", "parameters": {"type": "object", "required": fields}}]
    bad = AssistantMessage(finish_reason="tool_calls", tool_calls=[ToolCall(
        provider_call_id="id", index=0, name="add", raw_arguments="{}", parsed_arguments={},
    )])
    send = AsyncMock(return_value=bad)
    bridge = JiuwenServiceModel(SimpleNamespace(ainvoke=send), saved_profile, RunCancellationScope())
    with pytest.raises(ModelServiceError) as terminal:
        await bridge.invoke(MESSAGES, tools=tools)

    spans = local.get_finished_spans()
    prepared = [span for span in spans if span.name == "model.request.prepare"]
    rejected = [span.attributes for span in spans if span.name == "jiuwen.tool_arguments.rejected"]
    request_ids = [call.args[0].request_id for call in send.await_args_list]
    assert len(prepared) == len(rejected) == len(request_ids) == 2
    assert all(span.attributes["nexent.node.kind"] == "context" and span.status.is_ok for span in prepared)
    assert all(attrs["nexent.business_status"] == "failed" for attrs in rejected)
    assert [attrs["nexent.logical_request_id"] for attrs in rejected] == request_ids
    assert terminal.value.error.request_id == request_ids[-1]
    assert all(attrs["nexent.missing_fields"] == ("plain", "four", "five") for attrs in rejected)
