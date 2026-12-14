# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run snapshots contain authorized execution values, never connection secrets."""

import json
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from nexent.core.agents.contracts.config import AgentConfig, ModelConfig
from nexent.monitor.run_capture import capture_run_input, capture_run_result


def manager(sink="local_file"):
    return SimpleNamespace(
        is_enabled=True, _config=SimpleNamespace(export_traces=True, provider=sink)
    )


@pytest.mark.parametrize(("status", "category", "reason", "expected"), [
    ("failed", "INVALID_TOOL_ARGUMENTS", "arguments_invalid_json", True),
    ("failed", "INVALID_TOOL_ARGUMENTS", "private-value", False),
    ("failed", "INVALID_TOOL_ARGUMENTS", "action_malformed", False),
    ("failed", "MODEL_TIMEOUT", "arguments_invalid_json", False),
    ("stopped", "INVALID_TOOL_ARGUMENTS", "arguments_invalid_json", False),
])
def test_capture_root_only_carries_safe_terminal_argument_diagnostics(status, category, reason, expected):
    from nexent.core.agents.contracts.output import RunResult
    from nexent.core.model_service.contracts import ModelError

    span = Mock()
    error = ModelError(
        scope="protocol", category=category, diagnostic_code=reason, request_id="request-1",
        safe_message="private-value", retryable=False,
    )
    result = RunResult(turn_id="turn", status=status, end_reason=category, error=error)
    capture_run_result(manager(), span, outcome=status, result=result)
    attrs = {key: value for call in span.set_attributes.call_args_list for key, value in call.args[0].items()}
    assert attrs.get("nexent.local.nexent.terminal.request_id") == ("request-1" if expected else None)
    assert attrs.get("nexent.local.nexent.terminal.error_category") == (category if expected else None)
    assert attrs.get("nexent.local.nexent.terminal.diagnostic_code") == (reason if expected else None)
    assert "private-value" not in str(attrs)


@pytest.mark.parametrize("request_id", ["x" * 129, "multi\nline"])
def test_root_does_not_publish_a_truncated_or_invalid_request_id(request_id):
    from nexent.core.agents.contracts.output import RunResult
    from nexent.core.model_service.contracts import ModelError

    error = ModelError(scope="protocol", category="INVALID_TOOL_ARGUMENTS", diagnostic_code="arguments_not_object",
                       request_id=request_id, safe_message="unused", retryable=False)
    result = RunResult(turn_id="turn", status="failed", end_reason=error.category, error=error)
    span = Mock()
    capture_run_result(manager(), span, outcome="failed", result=result)
    assert span.set_attributes.call_args.args[0] == {"nexent.business_status": "failed", "nexent.cancelled": False}


@pytest.mark.parametrize(("core", "package"), [("smolagents", "smolagents"), ("jiuwen", "openjiuwen")])
def test_run_core_package_version(monkeypatch, core, package):
    monkeypatch.setattr("nexent.monitor.run_capture.version", lambda name: f"{name}-version")
    span = Mock()
    capture_run_input(manager(), span, query="test", agent_config={"agent_core": core}, model_configs=[])
    values = span.set_attributes.call_args.args[0]
    assert values["nexent.core_type"] == core
    assert values["nexent.core_version"] == f"{package}-version"


@pytest.mark.parametrize(("category", "label"), [
    ("JIUWEN_CONFIGURATION_INVALID", "配置"),
    ("JIUWEN_PREPARATION_FAILED", "资源准备"),
    ("MODEL_TIMEOUT", "超时"),
    ("MODEL_AUTHENTICATION_ERROR", "认证"),
])
def test_failed_run_keeps_controlled_terminal_reason(category, label):
    from nexent.core.agents.contracts.output import RunResult
    from nexent.core.model_service.contracts import ModelError

    error = ModelError(category=category, scope="protocol", safe_message="private-value", request_id="request",
                       retryable=False, parameter_name="private-value", message_source="provider")
    result = RunResult(turn_id="turn", status="failed", end_reason=category, error=error)
    span = Mock()
    capture_run_result(manager(), span, outcome="failed", result=result, lang="zh")
    attrs = span.set_attributes.call_args.args[0]
    assert label in attrs["nexent.agent.failure_reason"]
    assert "private-value" not in str(attrs)


@pytest.mark.parametrize("outcome", ["completed", "stopped", None])
def test_nonfailed_run_does_not_reuse_exception(outcome):
    span = Mock()
    capture_run_result(manager(), span, outcome=outcome, failure=TimeoutError("unused"))
    assert "nexent.agent.failure_reason" not in span.set_attributes.call_args.args[0]


def test_mcp_failure_preserves_cause_without_exposing_server_or_credentials():
    from nexent.consts.mcp_errors import MCPConnectionFailure

    failure = MCPConnectionFailure("https://private-value", "sse")
    failure.__cause__ = ConnectionRefusedError("private-value")
    span = Mock()
    capture_run_result(manager(), span, outcome="failed", failure=ExceptionGroup("group", [failure]), lang="zh")
    attrs = span.set_attributes.call_args.args[0]
    assert "连接被拒绝" in attrs["nexent.agent.failure_reason"]
    assert "private-value" not in str(attrs)


def test_root_input_keeps_query_separate_from_authorized_snapshot():
    span = Mock()
    agent = AgentConfig(
        name="root",
        description="desc",
        tools=[],
        model_name="model",
        max_steps=3,
        prompt_templates={"system": "完整提示词"},
        agent_id=7,
        version_no=0,
    )
    model = ModelConfig(
        cite_name="model",
        model_name="provider-model",
        api_key="credential",
        url="https://provider.invalid?credential=private",
    )
    capture_run_input(
        manager(),
        span,
        query="question",
        agent_config=agent,
        model_configs=[model],
        history=[{"role": "user", "content": "authorized history"}],
        context_items=[],
        attachments=[],
    )
    values = span.set_attributes.call_args.args[0]
    assert values["nexent.local.input.value"] == "question"
    body = json.loads(values["nexent.local.nexent.run.snapshot"])
    assert body["effective_config"]["agent_config"]["max_steps"] == 3
    assert body["effective_config"]["agent_config"]["version_no"] == 0
    assert body["context"]["history"][0]["content"] == "authorized history"
    assert "完整提示词" in values["nexent.local.nexent.run.snapshot"]
    assert "credential" not in values["nexent.local.nexent.run.snapshot"]
    assert "provider.invalid" not in values["nexent.local.nexent.run.snapshot"]
    agent.max_steps = 9
    assert body["effective_config"]["agent_config"]["max_steps"] == 3
    assert len(values["nexent.config_fingerprint"]) == 64


def test_capture_serialization_failure_marks_gap_and_remote_default_is_noop():
    span = Mock()
    capture_run_input(
        manager("otlp"), span, query=object(), agent_config=None, model_configs=[]
    )
    span.set_attributes.assert_not_called()
    capture_run_input(
        manager(), span, query=object(), agent_config=None, model_configs=[]
    )
    assert span.set_attributes.call_args.args[0]["nexent.trajectory.gap"] is True


def test_cancelled_run_has_a_distinct_business_outcome():
    span = Mock()
    capture_run_result(manager(), span, outcome="stopped")
    assert span.set_attributes.call_args.args[0]["nexent.cancelled"] is True
    assert (
        span.set_attributes.call_args.args[0]["nexent.business_status"] == "cancelled"
    )


def test_context_snapshot_keeps_before_after_content_and_estimate_origin():
    from nexent.monitor.run_capture import capture_context_values

    target = Mock()
    capture_context_values(
        manager(),
        target,
        before=[{"text": "original history"}],
        after=[{"role": "user", "content": "summary"}],
        evidence={"raw_token_estimate": 20, "final_token_estimate": 5},
    )
    values = target.set_attributes.call_args.args[0]
    assert "original history" in values["input.value"]
    assert "summary" in values["output.value"]
    assert values["nexent.token_measurement_origin"] == "estimate"


def test_runtime_collaborators_and_profile_provenance_do_not_replace_safe_fields():
    span = Mock()
    capture_run_input(
        manager(),
        span,
        query="question",
        agent_config={
            "tools": [{"name": "lookup", "metadata": {"client": object()}}],
        },
        model_configs=[
            {
                "model_name": "model",
                "resolved_profile": {
                    "parameter_values": {"temperature": 0.2},
                    "provenance": {
                        "overrides": [{"original_value": "private-endpoint?key=secret"}]
                    },
                },
            }
        ],
    )
    body = json.loads(span.set_attributes.call_args.args[0]["nexent.local.nexent.run.snapshot"])
    assert body["effective_config"]["model_configs"][0]["resolved_profile"][
        "parameter_values"
    ] == {"temperature": 0.2}
    assert body["effective_config"]["agent_config"]["tools"][0]["name"] == "lookup"
    assert (
        body["availability"]["effective_config.agent_config.tools.0.metadata.client"][
            "status"
        ]
        == "unsupported"
    )
    assert "private-endpoint" not in json.dumps(body)


def test_broken_capture_exporter_does_not_retry_or_fail_context_assembly(monkeypatch):
    from nexent.monitor.run_capture import capture_context_assembly

    configured = manager()
    configured.tracer = Mock()
    configured.tracer.start_span.side_effect = RuntimeError(
        "controlled exporter failure"
    )
    monkeypatch.setattr("nexent.monitor.get_monitoring_manager", lambda: configured)
    method = Mock(return_value="actual result")
    assert capture_context_assembly(method)("request") == "actual result"
    method.assert_called_once_with("request")


@pytest.mark.parametrize("elapsed", [0, 0.25, -1, float("nan"), float("inf")])
@pytest.mark.parametrize("failed", [False, True])
def test_context_duration_keeps_business_result_and_unknown_clock(
    monkeypatch, elapsed, failed
):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    from nexent.monitor.run_capture import capture_context_assembly

    @dataclass
    class Evidence:
        compression_attempted: bool = False

    clock = SimpleNamespace(value=100.0)
    monkeypatch.setattr(
        "nexent.monitor.run_capture.time.perf_counter", lambda: clock.value
    )
    provider = TracerProvider(shutdown_on_exit=False)
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    configured = manager()
    configured.tracer = provider.get_tracer("duration-test")
    monkeypatch.setattr("nexent.monitor.get_monitoring_manager", lambda: configured)
    result = SimpleNamespace(messages=[], evidence=Evidence())

    def assemble():
        clock.value += elapsed
        if failed:
            raise RuntimeError("controlled assembly error")
        return result

    try:
        if failed:
            with pytest.raises(RuntimeError, match="controlled assembly error"):
                capture_context_assembly(assemble)()
        else:
            assert capture_context_assembly(assemble)() is result
        span = exporter.get_finished_spans()[0]
        if elapsed in (0, 0.25):
            assert span.attributes["nexent.duration_ms"] == elapsed * 1000
        else:
            assert "nexent.duration_ms" not in span.attributes
            assert span.attributes["nexent.availability.duration_ms"] == "not_captured"
        if failed:
            assert span.attributes["nexent.business_status"] == "failed"
    finally:
        provider.shutdown()


@pytest.mark.parametrize("query", ["", "中文问题\n第二行", '{"query": "用户提供的JSON", "messages": []}', "中文🙂" * 20000],
                         ids=["empty", "unicode", "user-json", "long-unicode"])
def test_agent_input_preserves_query_without_unwrapping_user_json(query):
    span = Mock()
    capture_run_input(manager(), span, query=query, agent_config={}, model_configs=[],
                      history=[{"role": "user", "content": "old question"}])
    values = span.set_attributes.call_args.args[0]
    assert values["nexent.local.input.value"] == query
    snapshot = json.loads(values["nexent.local.nexent.run.snapshot"])
    assert "query" not in snapshot
    assert snapshot["context"]["history"][0]["content"] == "old question"


@pytest.mark.parametrize("sink", ["otlp", "local_file"])
@pytest.mark.parametrize("raised", [False, True])
def test_worker_failure_marks_exported_root_and_event_without_private_text(monkeypatch, sink, raised):
    from contextlib import nullcontext

    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )
    from opentelemetry.trace import StatusCode

    from nexent.core.agents.contracts.output import RunResult
    from nexent.core.model_service.contracts import ModelError
    from nexent.monitor import (
        AgentRunMetadata,
        MonitoringConfig,
        get_monitoring_manager,
    )

    provider = TracerProvider(shutdown_on_exit=False)
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    configured = get_monitoring_manager()
    config = MonitoringConfig(
        enable_telemetry=True, provider=sink, local_span_processor=Mock() if sink == "local_file" else None,
    )
    monkeypatch.setattr(configured, "_config", config)
    monkeypatch.setattr(configured, "_tracer", provider.get_tracer("agent-failure"))
    error = ModelError(category="JIUWEN_PREPARATION_FAILED", safe_message="private-value", scope="protocol",
                       retryable=False, request_id="request")
    result = RunResult(turn_id="turn", status="failed", end_reason=error.category, error=error)
    try:
        expected = pytest.raises(ValueError) if raised else nullcontext()
        with expected, configured.start_agent_run(AgentRunMetadata(agent_id=1)) as span:
            if raised:
                failure = ValueError("private-value")
                failure.__cause__ = RuntimeError("private-value")
                capture_run_result(configured, span, outcome="failed", failure=failure, lang="zh")
                raise failure
            capture_run_result(configured, span, outcome="failed", result=result, lang="zh")
        root, = exporter.get_finished_spans()
        assert root.status.status_code == StatusCode.ERROR
        assert [event.name for event in root.events] == ["agent.run.started", "agent.run.error"]
        assert ("RuntimeError" if raised else "资源准备") in root.status.description
        assert root.status.description == root.events[-1].attributes["error.message"]
        assert root.status.description == root.attributes["nexent.agent.failure_reason"]
        assert "private-value" not in root.to_json()
    finally:
        provider.shutdown()


def test_diagnostic_error_does_not_hide_failed_outcome(monkeypatch):
    monkeypatch.setattr("nexent.monitor.run_capture.worker_failure_reason", Mock(side_effect=ValueError("private")))
    span = Mock()
    capture_run_result(manager(), span, outcome="failed", failure=RuntimeError("private"))
    attrs = {key: value for call in span.set_attributes.call_args_list for key, value in call.args[0].items()}
    assert attrs["nexent.business_status"] == "failed"
    assert attrs["nexent.trajectory.gap"] is True
    assert "private" not in str(attrs)


@pytest.mark.parametrize("trusted", [True, False])
def test_action_exhaustion_only_uses_a_known_protocol_failure(trusted):
    from nexent.core.agents.cores.smolagents.output_protocol import (
        ModelOutputProtocolError,
        ModelOutputProtocolExhaustedError,
        ProtocolErrorReason,
    )

    cause = ModelOutputProtocolError(ProtocolErrorReason.MALFORMED_ACTION, "code_action") if trusted else ValueError()
    cause.trajectory_rejection = ("req", "action_malformed")
    failure = ModelOutputProtocolExhaustedError("private")
    failure.__cause__ = cause
    span = Mock()
    capture_run_result(manager(), span, outcome="failed", failure=failure)
    attrs = span.set_attributes.call_args.args[0]
    assert attrs.get("nexent.local.nexent.terminal.request_id") == ("req" if trusted else None)
    assert attrs.get("nexent.local.nexent.terminal.error_category") == ("INVALID_ACTION" if trusted else None)
    assert "private" not in str(attrs)
