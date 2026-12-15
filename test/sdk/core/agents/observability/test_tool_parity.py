# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify matching tool observations on both execution paths."""

from types import SimpleNamespace

import pytest
from opentelemetry import trace

from nexent.core.agents.resources.monitoring import _wrap_tool_with_monitoring
from nexent.core.utils.observer import MessageObserver
from nexent.monitor import AgentRunMetadata, agent_monitoring_context


@pytest.mark.parametrize("failed", [False, True])
def test_smolagents_tool_scopes_identity_and_controlled_results(spans, monkeypatch, failed):
    monkeypatch.setattr(spans.manager._config, "capture_local_traces", True)
    observer = MessageObserver(lang="zh")
    seen = []
    error = FileNotFoundError("/private/credential")

    def forward(directory_path):
        seen.append(trace.get_current_span())
        if failed:
            raise error
        return '{"status":"success"}'

    tool = SimpleNamespace(name="list_directory", forward=forward)
    _wrap_tool_with_monitoring(tool, "root", observer=observer)
    with agent_monitoring_context(AgentRunMetadata(extra_metadata={"agentos_run_id": "a" * 32})), observer.tool_call_context("call-1"):
        if failed:
            with pytest.raises(FileNotFoundError) as received:
                tool.forward("folder")
            assert received.value is error
        else:
            assert tool.forward("folder") == '{"status":"success"}'
    span, = spans.exporter.get_finished_spans()
    assert span.attributes["nexent.agentos.run_id"] == "a" * 32
    assert span.attributes["nexent.tool.local_call_id"] == "call-1"
    assert span.attributes["nexent.tool.input.sha256"]
    assert span.attributes["agent.tool.success"] is not failed
    if failed:
        assert "目录不存在" in span.attributes["error.message"] and "private" not in span.to_json()
        assert "folder" in span.attributes["input.value"] and "output.value" not in span.attributes
        assert "nexent.local.output.value" not in seen[0].attributes
    else:
        assert span.attributes["nexent.tool.result.is_error"] is False
        assert span.attributes["nexent.tool.output.sha256"]
        assert seen[0].attributes["nexent.local.output.value"] == '{"status":"success"}'


def test_binding_failure_never_invokes_the_tool_or_creates_an_execution(spans, monkeypatch):
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    from nexent.core.agents.resources.tool_tracing import tool_execution_trace

    monkeypatch.setattr(spans.manager._config, "capture_local_traces", True)
    raw = InMemorySpanExporter()
    spans.tracer.span_processor.add_span_processor(SimpleSpanProcessor(raw))

    def lookup(query):
        pytest.fail("Binding must fail before invocation")

    lookup = _wrap_tool_with_monitoring(lookup, "root")
    with (
        tool_execution_trace(lambda: spans.manager, "python_interpreter", "root", {"nexent.model.request_id": "req"}),
        pytest.raises(TypeError, match="query"),
    ):
        lookup()
    rejection, executor = raw.get_finished_spans()
    assert rejection.name == "agent.tool_arguments.rejected"
    assert rejection.attributes["nexent.logical_request_id"] == "req"
    assert rejection.attributes["nexent.missing_fields"] == ("query",)
    assert rejection.parent.span_id == executor.context.span_id
    assert rejection.status.status_code == trace.StatusCode.ERROR


def test_defaults_exclude_non_public_parameters_and_respect_explicit_values():
    from nexent.core.agents.resources.monitoring import _build_tool_input

    def forward(value=1, show=False, observer="internal"):
        pass

    assert _build_tool_input(forward, (0,), {}, {"value": {}, "show": {}}) == {"value": 0, "show": False}


def test_exporter_failure_does_not_replace_a_tool_result_or_leak_context(mocker):
    from nexent.core.agents.resources.tool_tracing import (
        active_tool_attributes,
        record_returned_tool,
        tool_execution_trace,
    )

    manager = mocker.MagicMock()
    span = manager.trace_tool_call.return_value.__enter__.return_value
    span.is_recording.side_effect = RuntimeError("exporter")
    with tool_execution_trace(lambda: manager, "lookup", "root", {}):
        assert record_returned_tool("result")
    assert active_tool_attributes() == {}
    manager.trace_tool_call.return_value.__exit__.assert_called_once_with(None, None, None)


@pytest.mark.parametrize("body", ['{"success":false}', '{"result":"{\\"isError\\":true}"}'])
def test_returned_error_keeps_its_body_and_normal_return_status(spans, monkeypatch, body):
    monkeypatch.setattr(spans.manager._config, "capture_local_traces", True)
    seen = []

    def forward():
        seen.append(trace.get_current_span())
        return body

    tool = SimpleNamespace(name="lookup", forward=forward, _nexent_mcp_server_url="test")
    _wrap_tool_with_monitoring(tool, "root")
    assert tool.forward() is body
    span, = spans.exporter.get_finished_spans()
    assert span.attributes["nexent.tool.result.is_error"] is True
    assert span.attributes["agent.tool.success"] is True
    assert span.attributes["nexent.tool.execution_state"] == "returned"
    assert seen[0].attributes["nexent.local.output.value"] == body


@pytest.mark.parametrize("mode", ["summary", "full", "metrics"])
@pytest.mark.parametrize("dual", [False, True])
def test_smolagents_remote_previews_obey_content_limits_and_keep_local_body(spans, monkeypatch, mode, dual):
    config = spans.manager._config
    monkeypatch.setattr(config, "capture_local_traces", dual)
    monkeypatch.setattr(config, "trace_content_mode", mode)
    monkeypatch.setattr(config, "trace_max_items", 1)
    monkeypatch.setattr(config, "trace_max_chars", 64)
    seen = []
    result = '{"password":"output-secret","entries":"' + "x" * 120 + '"}'

    def forward(directory_path, max_depth, api_key):
        seen.append(trace.get_current_span())
        return result

    tool = _wrap_tool_with_monitoring(SimpleNamespace(name="list_directory", forward=forward), "root")
    assert tool.forward(".", 3, "input-secret") == result
    span, = spans.exporter.get_finished_spans()
    attrs = span.attributes
    assert attrs["nexent.tool.input.sha256"] and attrs["nexent.tool.output.sha256"]
    assert "input-secret" not in span.to_json() and "output-secret" not in span.to_json()
    assert not any(key.startswith("nexent.local.") for key in attrs)
    if mode == "metrics":
        assert not attrs.get("input.value") and not attrs.get("output.value")
        assert not attrs.get("tool.parameters") and not attrs.get("agent.tool.output")
    else:
        expected = '{"directory_path": "."}' if mode == "summary" else '{"directory_path": ".", "max_depth": 3}'
        assert attrs["input.value"] == attrs["agent.tool.input"] == attrs["tool.parameters"] == expected
        expected_output = ('{"entries": "' + "x" * 120)[:64] + "...[truncated]"
        assert attrs["output.value"] == attrs["agent.tool.output"] == expected_output
        assert attrs["agent.tool.output.truncated"] is True
    if dual:
        assert seen[0].attributes["nexent.local.output.value"] == '{"entries": "' + "x" * 120 + '"}'
        assert seen[0].attributes["nexent.local.input.value"] == '{"directory_path": ".", "max_depth": 3}'


@pytest.mark.parametrize("disabled", ["local_only", "no_export", "conversion_failure"])
def test_tool_preview_cannot_leak_raw_values_or_change_results(spans, monkeypatch, disabled):
    if disabled == "local_only":
        monkeypatch.setattr(spans.manager._config, "provider", "local_file")
    elif disabled == "no_export":
        monkeypatch.setattr(spans.manager._config, "export_traces", False)
    else:
        def fail(*args, **kwargs):
            raise ValueError("sensitive diagnostic")

        monkeypatch.setattr(spans.manager, "tool_preview_attributes", fail)
    tool = _wrap_tool_with_monitoring(lambda query: query, "root")
    assert tool("not-for-export") == "not-for-export"
    span, = spans.exporter.get_finished_spans()
    assert span.attributes["agent.tool.success"] is True
    assert not {"input.value", "output.value", "tool.parameters"}.intersection(span.attributes)
    assert "not-for-export" not in span.to_json() and "sensitive diagnostic" not in span.to_json()
