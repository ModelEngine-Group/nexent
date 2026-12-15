# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Preparation phases preserve real timing and parentage without repeating work."""

import asyncio
import importlib
import json
from concurrent.futures import CancelledError
from threading import Event
from types import SimpleNamespace

import pytest
from nexent.monitor.phase_capture import (
    capture_preparation,
    emit_preparation,
    trace_phase,
)
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from .test_sandbox_warmup import factory as _sandbox_factory


@pytest.fixture
def sandbox_factory(mocker):
    return _sandbox_factory.__wrapped__(mocker)


@pytest.fixture
def local_spans(spans, monkeypatch):
    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(spans.manager, "_tracer", provider.get_tracer("phases"))
    monkeypatch.setattr(spans.manager._config, "provider", "local_file")
    yield spans.manager, exporter
    provider.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("traced", [False, True])
async def test_preparation_keeps_strict_wire_models_serializable(local_spans, monkeypatch, traced):
    from pydantic import BaseModel, ConfigDict

    manager, exporter = local_spans
    monkeypatch.setattr(manager._config, "enable_telemetry", traced)

    class PreparedWireRun(BaseModel):
        model_config = ConfigDict(extra="forbid")
        query: str

    @capture_preparation
    async def prepare():
        with trace_phase("prepare.wire"):
            return PreparedWireRun(query="task")

    result = await prepare()
    assert result.model_dump() == {"query": "task"}
    assert result.model_dump_json() == '{"query":"task"}'
    assert not hasattr(result, "run_timing") and not hasattr(result, "preparation_trace")
    assert not exporter.get_finished_spans()


@pytest.mark.asyncio
async def test_preparation_is_emitted_once_under_worker_with_original_timing(
    local_spans, monkeypatch
):
    manager, exporter = local_spans
    calls = []

    @capture_preparation
    async def prepare():
        with trace_phase(
            "memory.presearch", input_value={"query": "问题", "api_key": "private"}
        ) as phase:
            calls.append("search")
            phase.set_output({"matches": ["结果"]})
        return SimpleNamespace()

    info = await prepare()
    assert calls == ["search"] and not exporter.get_finished_spans()
    record = next(r for r in info.preparation_trace if r["name"] == "memory.presearch")
    module = importlib.import_module("nexent.core.agents.orchestration.entry")
    info.agent_config = None
    info.query = "q"
    info.model_config_list = []
    info.history = []
    info.attempt_outcome = "completed"
    monkeypatch.setattr(module, "_agent_run_thread", lambda _, **kwargs: calls.append("run"))
    module.agent_run_thread(info)
    nodes = {s.name: s for s in exporter.get_finished_spans()}
    root, preparation, search = (
        nodes["agent.run"],
        nodes["agent.prepare"],
        nodes["memory.presearch"],
    )
    assert search.parent.span_id == preparation.context.span_id
    assert preparation.parent.span_id == root.context.span_id
    # Shared UTC boundaries retain microseconds; phase records retain nanoseconds.
    assert root.start_time // 1000 <= search.start_time // 1000 <= search.end_time // 1000 <= root.end_time // 1000
    assert (
        search.start_time == record["started_at_ns"]
        and search.end_time == record["finished_at_ns"]
    )
    assert search.attributes["nexent.node.kind"] == "phase"
    assert "private" not in search.attributes["input.value"]
    assert "结果" in search.attributes["output.value"]
    assert (
        root.attributes["nexent.duration_ms"] >= int(search.attributes["nexent.duration_ms"])
    )
    assert info.preparation_trace == [] and calls == ["search", "run"]


@pytest.mark.asyncio
async def test_concurrent_preparations_and_failed_scope_do_not_leak(local_spans):
    @capture_preparation
    async def prepare(value):
        with trace_phase("memory.presearch", input_value=value):
            await asyncio.sleep(0)
        if value == "failed":
            raise RuntimeError("private")
        return SimpleNamespace()

    first, second = await asyncio.gather(prepare("first"), prepare("second"))
    assert (
        next(r for r in first.preparation_trace if r["name"] == "memory.presearch")[
            "attributes"
        ]["input.value"]
        == "first"
    )
    assert (
        next(r for r in second.preparation_trace if r["name"] == "memory.presearch")[
            "attributes"
        ]["input.value"]
        == "second"
    )
    with pytest.raises(RuntimeError):
        await prepare("failed")
    third = await prepare("third")
    assert len(third.preparation_trace) == 2


@pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError])
def test_live_failure_preserves_exception_without_sensitive_message(local_spans, error):
    manager, exporter = local_spans
    with manager.start_agent_run():
        with pytest.raises(error):
            with trace_phase("agent.sandbox.initialize"):
                raise error("credential-sensitive")
    node = next(
        s for s in exporter.get_finished_spans() if s.name == "agent.sandbox.initialize"
    )
    assert node.status.status_code == StatusCode.ERROR
    assert node.attributes["error.type"] == error.__name__
    assert "credential-sensitive" not in str(node.attributes) + str(node.events)
    assert trace.get_current_span().is_recording() is False


@pytest.mark.asyncio
async def test_remote_mode_does_not_attach_or_emit_phase_facts(spans):
    @capture_preparation
    async def prepare():
        with trace_phase("memory.presearch"):
            return SimpleNamespace()

    result = await prepare()
    assert not hasattr(result, "preparation_trace")
    with spans.manager.start_agent_run():
        with trace_phase("agent.sandbox.initialize"):
            pass
        emit_preparation(result)
    assert [s.name for s in spans.exporter.get_finished_spans()] == ["agent.run"]


def test_preparation_budget_and_export_failure_do_not_change_work(
    local_spans, monkeypatch
):
    from nexent.monitor import phase_capture

    records = []
    token = phase_capture._preparation.set(records)
    try:
        for _ in range(4100):
            with trace_phase("memory.initialize"):
                pass
    finally:
        phase_capture._preparation.reset(token)
    assert len(records) == 4096
    assert records[0]["attributes"]["nexent.trajectory.gap"] is True
    manager, exporter = local_spans
    with manager.start_agent_run() as root:
        monkeypatch.setattr(
            manager.tracer,
            "start_span",
            lambda *a, **kw: (_ for _ in ()).throw(RuntimeError()),
        )
        with trace_phase("agent.sandbox.initialize"):
            value = 42
        emit_preparation(SimpleNamespace(preparation_trace=records[:1]))
        assert root.attributes["nexent.trajectory.gap"] is True
    assert value == 42


@pytest.mark.parametrize(
    "backend,fail", [("docker", False), ("local", False), ("docker", True)]
)
def test_actual_executor_creation_records_backend_and_failure(
    local_spans, mocker, sandbox_factory, backend, fail
):
    from nexent.core.agents.sandbox.execution import SandboxPoolManager

    from .test_sandbox_warmup import config

    manager, exporter = local_spans
    allocation_spans = []

    def allocate(*args, **kwargs):
        allocation_spans.append(trace.get_current_span().get_span_context().span_id)
        if fail:
            raise RuntimeError("private")
        return mocker.Mock(_nexent_backend=backend)

    acquire = mocker.Mock(side_effect=allocate)
    mocker.patch.object(SandboxPoolManager, "get_instance", return_value=SimpleNamespace(acquire=acquire))
    with manager.start_agent_run() as root:
        if fail:
            with pytest.raises(ValueError):
                sandbox_factory.create_single_agent(config())
        else:
            sandbox_factory.create_single_agent(config())
    acquire.assert_called_once()
    spans = exporter.get_finished_spans()
    node, = [span for span in spans if span.name == "agent.sandbox.initialize"]
    assert allocation_spans == [node.context.span_id]
    assert node.parent.span_id == root.get_span_context().span_id
    assert node.attributes["nexent.node.kind"] == "phase"
    assert node.attributes["nexent.duration_ms"] >= 0
    if fail:
        assert node.status.status_code == StatusCode.ERROR
        assert "private" not in str(node.attributes)
    else:
        warmup, = [span for span in spans if span.name == "agent.sandbox.warmup"]
        assert warmup.parent.span_id == node.parent.span_id
        assert node.end_time <= warmup.start_time
        assert json.loads(node.attributes["output.value"]) == {
            "backend": backend,
            "fallback": backend == "local",
        }


@pytest.mark.parametrize(
    ("backend", "error", "enabled"),
    [
        ("docker", None, True),
        ("local", None, True),
        ("docker", RuntimeError, True),
        ("docker", CancelledError, True),
        ("docker", None, False),
    ],
    ids=["docker", "fallback", "failed", "cancelled", "disabled"],
)
def test_jiuwen_executor_allocation_records_phase(local_spans, mocker, backend, error, enabled):
    from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
    from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel
    from nexent.core.agents.sandbox.execution import SandboxPoolManager

    manager, exporter = local_spans
    mocker.patch.object(manager._config, "enable_telemetry", enabled)
    adapter = JiuwenAdapter(SimpleNamespace(agent_config=SimpleNamespace(name="controlled")))
    adapter.scope = object()
    adapter.resources = SimpleNamespace(agent=SimpleNamespace(), _sandbox_executors=[])
    executor = SimpleNamespace(_nexent_backend=backend)
    allocation_spans = []

    def allocate(*args, **kwargs):
        allocation_spans.append(trace.get_current_span().get_span_context().span_id)
        if error:
            raise error("private sandbox failure")
        return executor

    acquire = mocker.Mock(side_effect=allocate)
    mocker.patch.object(SandboxPoolManager, "get_instance", return_value=SimpleNamespace(acquire=acquire))
    config = SandboxConfig(level=SandboxLevel.DOCKER)
    with manager.start_agent_run() as root:
        if error:
            with pytest.raises(error, match="private sandbox failure"):
                adapter._allocate_python_executor(config)
            assert not adapter.resources._sandbox_executors
        else:
            assert adapter._allocate_python_executor(config) is executor
            assert adapter.resources.agent.python_executor is executor
            assert adapter.resources._sandbox_executors == [executor]
    acquire.assert_called_once()
    assert acquire.call_args.kwargs["cancellation_scope"] is adapter.scope
    phases = [span for span in exporter.get_finished_spans() if span.name == "agent.sandbox.initialize"]
    if not enabled:
        assert not phases
        return
    node, = phases
    assert allocation_spans == [node.context.span_id]
    assert node.parent.span_id == root.get_span_context().span_id
    assert node.attributes["nexent.node.kind"] == "phase"
    assert node.attributes["nexent.duration_ms"] >= 0
    assert json.loads(node.attributes["input.value"]) == {"level": "docker", "scope": "session"}
    if error:
        assert node.status.status_code == StatusCode.ERROR
        assert node.attributes["nexent.business_status"] == ("cancelled" if error is CancelledError else "failed")
        assert node.attributes["error.type"] == error.__name__
        assert "private" not in str(node.attributes)
    else:
        assert node.status.status_code == StatusCode.OK
        assert json.loads(node.attributes["output.value"]) == {"backend": backend, "fallback": backend == "local"}


def test_workspace_initialization_only_records_actual_remote_work(
    local_spans, mocker, sandbox_factory, tmp_path
):
    manager, exporter = local_spans
    sandbox_factory.workspace_path = str(tmp_path)
    local = mocker.Mock(_nexent_backend="local")
    remote = mocker.Mock(
        _nexent_backend="docker", _nexent_kernel_recovery_supported=False
    )
    with manager.start_agent_run():
        sandbox_factory._initialize_sandbox_workspaces([local])
        sandbox_factory._initialize_sandbox_workspaces([remote])
    nodes = [
        s for s in exporter.get_finished_spans() if s.name == "agent.sandbox.workspace"
    ]
    assert len(nodes) == 1 and nodes[0].status.status_code == StatusCode.OK
    local.assert_not_called()
    remote.assert_called_once()


@pytest.mark.parametrize("outcome", ["success", "failed", "cancelled", "disabled"])
def test_jiuwen_runtime_preparation_stops_before_sandbox(local_spans, mocker, outcome):
    from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
    from nexent.core.agents.contracts.run import AgentRunInfo
    from nexent.core.agents.cores.jiuwen import adapter as module
    from nexent.core.concurrency.cancellation import RunTerminated
    from nexent.core.utils.observer import MessageObserver

    manager, exporter = local_spans
    if outcome == "disabled":
        mocker.patch.object(manager._config, "enable_telemetry", False)
    stop = Event()
    if outcome == "cancelled":
        stop.set()
    tool = ToolConfig(name="lookup", class_name="Lookup", source="local", params={})
    config = AgentConfig(name="fixture", description="Fixture", model_name="model", tools=[tool])
    info = AgentRunInfo(query="task", agent_config=config, model_config_list=[], observer=MessageObserver(),
                        stop_event=stop, thread_manager=object())
    adapter = module.JiuwenAdapter(info)
    adapter.tool_configs = [tool]
    resources = mocker.patch.object(module, "AgentResources").return_value
    active = {}

    def create_tool(_config):
        active["tool"] = trace.get_current_span().get_span_context().span_id
        if outcome == "failed":
            raise ValueError("private tool setup failure")
        return mocker.Mock(name="lookup")

    def enter_sandbox():
        active["sandbox"] = trace.get_current_span().get_span_context().span_id
        raise RuntimeError("sandbox boundary reached")

    resources.create_tool.side_effect = create_tool
    bind = mocker.patch.object(adapter, "_bind_skill_sandbox", side_effect=enter_sandbox)
    error = {"failed": ValueError, "cancelled": RunTerminated}.get(outcome, RuntimeError)
    with manager.start_agent_run() as root:
        with pytest.raises(error):
            adapter.prepare()
    assert bind.call_count == int(outcome in {"success", "disabled"})
    phases = [span for span in exporter.get_finished_spans() if span.name == "agent.runtime.prepare"]
    if outcome == "disabled":
        assert not phases
        return
    node, = phases
    assert node.parent.span_id == root.get_span_context().span_id
    assert node.attributes["nexent.node.kind"] == "phase"
    assert node.attributes["nexent.duration_ms"] >= 0
    if outcome == "success":
        assert active == {"tool": node.context.span_id, "sandbox": root.get_span_context().span_id}
        assert node.status.status_code == StatusCode.OK
    else:
        assert node.attributes["nexent.business_status"] == outcome
        assert node.attributes["error.type"] == error.__name__
        assert "private" not in str(node.attributes)


@pytest.mark.asyncio
async def test_optional_telemetry_dependency_absent_keeps_business_behavior(
    monkeypatch,
):
    import builtins
    import importlib.util
    from pathlib import Path

    from nexent.monitor import phase_capture

    original = builtins.__import__

    def without_otel(name, *args, **kwargs):
        if name == "opentelemetry" or name.startswith("opentelemetry."):
            raise ImportError("optional telemetry unavailable")
        return original(name, *args, **kwargs)

    spec = importlib.util.spec_from_file_location(
        "nexent.monitor.phase_without_otel", Path(phase_capture.__file__)
    )
    module = importlib.util.module_from_spec(spec)
    with monkeypatch.context() as patch:
        patch.setattr(builtins, "__import__", without_otel)
        spec.loader.exec_module(module)
    assert module.trace is None

    @module.capture_preparation
    async def prepare():
        with module.trace_phase("memory.presearch") as phase:
            phase.set_output("result")
            return SimpleNamespace(value=42)

    result = await prepare()
    assert result.value == 42 and not hasattr(result, "preparation_trace")
    assert module.preparation_start(result) is None
    module.emit_preparation(result)


def test_deferred_executor_has_no_initialization_phase_until_acquired(
    local_spans, mocker, sandbox_factory, tmp_path
):
    from nexent.core.agents.sandbox.execution import SandboxPoolManager

    from .test_sandbox_warmup import config

    manager, exporter = local_spans
    sandbox_factory.tool_fastpath_enabled = True
    sandbox_factory.workspace_path = str(tmp_path)
    executor = mocker.Mock(_nexent_backend="docker", container=None, _nexent_kernel_recovery_supported=False)
    acquire = mocker.Mock(return_value=executor)
    mocker.patch.object(SandboxPoolManager, "get_instance", return_value=SimpleNamespace(acquire=acquire))
    with manager.start_agent_run():
        agent = sandbox_factory.create_single_agent(config())
        acquire.assert_not_called()
        assert not any(
            s.name == "agent.sandbox.initialize" for s in exporter.get_finished_spans()
        )
        agent.executor("import math; result = math.sqrt(4)")
    acquire.assert_called_once()
    spans = exporter.get_finished_spans()
    initialize, = [span for span in spans if span.name == "agent.sandbox.initialize"]
    workspace, = [span for span in spans if span.name == "agent.sandbox.workspace"]
    assert initialize.parent.span_id == workspace.parent.span_id
    assert initialize.end_time <= workspace.start_time


@pytest.mark.parametrize("fail", [False, True])
def test_memory_retrieval_records_error_before_tool_degrades(local_spans, fail):
    from unittest.mock import AsyncMock

    from nexent.core.tools.search_memory_tool import SearchMemoryTool

    manager, exporter = local_spans
    service = SimpleNamespace(build_context=AsyncMock(
        side_effect=RuntimeError("private") if fail else None,
        return_value=SimpleNamespace(tenant_long_term=[], user_long_term=[], agent_short_term=[], external=[]),
    ))
    tool = SearchMemoryTool(
        memory_service=None, memory_context_service=service, tenant_id="tenant", user_id="owner",
        agent_id="7", conversation_id="123", embedding_configured=True, external_results=[],
    )
    with manager.start_agent_run():
        result = tool.forward("controlled", 5)
    service.build_context.assert_awaited_once()
    node = next(s for s in exporter.get_finished_spans() if s.name == "memory.retrieve")
    assert node.attributes["nexent.node.kind"] == "phase"
    assert node.status.status_code == (StatusCode.ERROR if fail else StatusCode.OK)
    assert "private" not in str(node.attributes)
    assert result == ("Memory search failed. Continuing without memory results." if fail else "No relevant memories found.")


def test_runtime_detail_records_timing_without_reparenting_agent_events(local_spans):
    from nexent.monitor.phase_capture import runtime_detail

    manager, exporter = local_spans
    with manager.start_agent_run() as root, runtime_detail("model.request.prepare"):
        assert trace.get_current_span() is root
        root.add_event("agent.final_context")
    detail, = [s for s in exporter.get_finished_spans() if s.name == "model.request.prepare"]
    assert detail.parent.span_id == root.get_span_context().span_id
    assert detail.attributes["nexent.node.kind"] == "context"
    assert detail.attributes["nexent.duration_ms"] >= 0
    assert not detail.events
