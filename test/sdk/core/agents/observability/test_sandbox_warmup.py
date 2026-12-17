# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""SDK-UT-013: sandbox warm-up duration, identity and parentage."""

import threading
import time
from types import SimpleNamespace

import pytest
from opentelemetry import trace
from opentelemetry.trace import StatusCode

from nexent.core.agents.contracts.config import AgentConfig
from nexent.core.agents.cores.smolagents.agent import NexentAgent
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, SandboxScope
from nexent.core.concurrency import ManagedTaskSpec
from nexent.core.utils.observer import MessageObserver
from nexent.monitor import AgentRunMetadata, get_agent_monitoring_context

from .conftest import assert_child, by_name


def config(name="root", display_name="主智能体", children=()):
    return AgentConfig(
        name=name, display_name=display_name, description="Warm-up test", model_name="test-model",
        tools=[], worker_agents=list(children),
    )


@pytest.fixture
def factory(mocker):
    class WarmupAgent(SimpleNamespace):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.state = {}

        def __call__(self, task):
            return task

    runtime = NexentAgent(
        observer=MessageObserver(), model_config_list=[], stop_event=threading.Event(),
        sandbox_config=SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM),
        tool_fastpath_enabled=False,
    )
    mocker.patch.object(NexentAgent, "create_model", side_effect=lambda *_args: mocker.Mock())
    mocker.patch("nexent.core.agents.cores.smolagents.agent.CoreAgent", new=WarmupAgent)
    mocker.patch("nexent.core.agents.sandbox.execution.SandboxSkillScriptRunner")
    mocker.patch("nexent.core.agents.sandbox.execution.release_python_executor")
    return runtime


def warmups(spans):
    return [s for s in spans.exporter.get_finished_spans() if s.name == "agent.sandbox.warmup"]


def test_sdk_ut_013_01_lazy_agent_warmups_are_timed_children_of_invocation(spans, mocker, factory):
    intervals = []

    def execute(code):
        assert code == "[0, None]"
        start = time.time_ns()
        with spans.tracer.start_as_current_span("warmup-probe"):
            pass
        intervals.append((start, time.time_ns()))

    executors = [mocker.Mock(_nexent_backend="docker", side_effect=execute) for _ in range(2)]
    build = mocker.patch("nexent.core.agents.sandbox.execution.build_python_executor", side_effect=executors)
    child = config("child", "子智能体")
    child._sub_agent_id = 23
    metadata = AgentRunMetadata(
        agent_id=7, agent_name="root", agent_display_name="主智能体", conversation_id=42,
        user_id="internal-user", user_email="warmup@example.test",
    )
    with spans.tracer.start_as_current_span("request"), spans.manager.start_agent_run(metadata):
        parent = trace.get_current_span()
        agent = factory.create_single_agent(config(children=[child]))
        assert build.call_count == 1
        assert len(warmups(spans)) == 1
        assert trace.get_current_span() is parent
        assert get_agent_monitoring_context() is metadata
        assert agent.managed_agents[0](task="warm up child") == "warm up child"
        assert build.call_count == 2
        assert trace.get_current_span() is parent
        assert get_agent_monitoring_context() is metadata

    observations = warmups(spans)
    assert len(observations) == 2
    tree = by_name(spans)
    assert_child(tree["agent.run"], tree["request"])
    assert tree["agent.run"].attributes["langfuse.trace.name"] == "主智能体"
    assert sum(s.name == "agent.run" for s in spans.exporter.get_finished_spans()) == 1
    child_call = tree["agent.subagent.子智能体"]
    assert_child(child_call, tree["agent.run"])
    assert sum(s.name.startswith("agent.subagent.") for s in spans.exporter.get_finished_spans()) == 1
    for span, interval, executor, name, display, agent_id, parent_span in zip(
        observations, intervals, executors, ("root", "child"), ("主智能体", "子智能体"), (7, 23),
        (tree["agent.run"], child_call), strict=True,
    ):
        assert_child(span, parent_span)
        assert span.start_time <= interval[0] <= interval[1] <= span.end_time
        assert span.attributes["openinference.span.kind"] == "CHAIN"
        assert span.attributes["agent.step.type"] == "sandbox_warmup"
        assert span.attributes["agent.name"] == name
        assert span.attributes["agent.display_name"] == display
        assert span.attributes["agent.id"] == agent_id
        assert span.attributes["user.id"] == "warmup@example.test"
        assert span.attributes["session.id"] == "42"
        assert span.attributes["langfuse.trace.name"] == "主智能体"
        assert "input.value" not in span.attributes
        executor.assert_called_once_with("[0, None]")
    probes = [s for s in spans.exporter.get_finished_spans() if s.name == "warmup-probe"]
    for probe, span in zip(probes, observations, strict=True):
        assert_child(probe, span)
    assert get_agent_monitoring_context() is None


@pytest.mark.parametrize("level,backend", [(SandboxLevel.DOCKER, "docker"), (SandboxLevel.WASM, "wasm"),
                                         (SandboxLevel.WASM, "local"), (SandboxLevel.DOCKER, "local")])
def test_sdk_ut_013_02_backend_and_fallback(spans, mocker, factory, level, backend):
    factory.sandbox_config.level = level
    executor = mocker.Mock(_nexent_backend=backend)
    mocker.patch("nexent.core.agents.sandbox.execution.build_python_executor", return_value=executor)
    if level == SandboxLevel.DOCKER and backend == "local":
        with spans.manager.start_agent_run(), pytest.raises(ValueError, match="configured isolated backend"):
            factory.create_single_agent(config())
        executor.assert_not_called()
        assert not warmups(spans)
        return
    with spans.manager.start_agent_run():
        factory.create_single_agent(config())
    span, = warmups(spans)
    assert span.attributes["sandbox.level"] == level.value
    assert span.attributes["sandbox.scope"] == "system"
    assert span.attributes["sandbox.backend"] == backend
    assert span.status.status_code == StatusCode.OK
    executor.assert_called_once_with("[0, None]")


@pytest.mark.parametrize("level", [SandboxLevel.DOCKER, SandboxLevel.WASM])
def test_sdk_ut_013_03_failure_respects_backend_policy(spans, mocker, factory, caplog, level):
    factory.sandbox_config.level = level
    executor = mocker.Mock(_nexent_backend=level.value, side_effect=RuntimeError("warm-up unavailable"))
    mocker.patch("nexent.core.agents.sandbox.execution.build_python_executor", return_value=executor)
    with spans.manager.start_agent_run():
        parent = trace.get_current_span()
        if level == SandboxLevel.DOCKER:
            with pytest.raises(ValueError, match="Sandbox FAILED phase=warmup"):
                factory.create_single_agent(config())
        else:
            result = factory.create_single_agent(config())
            assert result.name == "root"
            assert "Sandbox warm-up failed" in caplog.text
        assert trace.get_current_span() is parent
        with spans.tracer.start_as_current_span("after-failure"):
            pass
    span, = warmups(spans)
    assert span.status.status_code == StatusCode.ERROR
    assert span.attributes["error.type"] == "RuntimeError"
    assert span.attributes["sandbox.backend"] == level.value
    assert any(event.name == "exception" for event in span.events)
    tree = by_name(spans)
    assert tree["agent.run"].status.status_code == StatusCode.OK
    assert_child(tree["after-failure"], tree["agent.run"])
    executor.assert_called_once_with("[0, None]")


@pytest.mark.parametrize("mode", ["local", "absent", "disabled"])
def test_sdk_ut_013_04_no_spurious_warmups(spans, mocker, factory, mode):
    if mode == "absent":
        factory.sandbox_config = None
    elif mode == "local":
        factory.sandbox_config.level = SandboxLevel.LOCAL
    else:
        spans.manager._config.enable_telemetry = False
    executor = mocker.Mock(_nexent_backend="docker")
    build = mocker.patch("nexent.core.agents.sandbox.execution.build_python_executor", return_value=executor)
    factory.create_single_agent(config())
    assert not warmups(spans)
    if mode == "disabled":
        executor.assert_called_once_with("[0, None]")
    else:
        executor.assert_not_called()
    assert build.call_count == (0 if mode == "absent" else 1)


def test_sdk_ut_013_05_concurrent_runs_keep_warmup_contexts_isolated(spans, threads, mocker, factory):
    barrier = threading.Barrier(2)

    def execute(_code):
        barrier.wait(timeout=3)
        with spans.tracer.start_as_current_span("concurrent-probe"):
            pass

    mocker.patch(
        "nexent.core.agents.sandbox.execution.build_python_executor",
        side_effect=lambda **kwargs: mocker.Mock(_nexent_backend="docker", side_effect=execute),
    )

    def build(index):
        metadata = AgentRunMetadata(agent_name=f"agent-{index}", conversation_id=index, user_email=f"u{index}@test.dev")
        with spans.tracer.start_as_current_span(f"request-{index}"), spans.manager.start_agent_run(metadata):
            factory.create_single_agent(config(f"agent-{index}"))

    executions = [threads.submit("agent-run", ManagedTaskSpec("warmup-test", "test"), build, i) for i in (1, 2)]
    for execution in executions:
        execution.future.result(timeout=5)
    observations = warmups(spans)
    assert len(observations) == 2
    exported = {s.context.span_id: s for s in spans.exporter.get_finished_spans()}
    for span in observations:
        run = exported[span.parent.span_id]
        assert run.name == "agent.run"
        assert_child(span, run)
        assert span.attributes["agent.name"] == run.attributes["agent.name"]
        assert span.attributes["session.id"] == run.attributes["session.id"]
        assert span.attributes["user.id"] == run.attributes["user.id"]
    assert len({s.context.trace_id for s in observations}) == 2
    for probe in (s for s in exported.values() if s.name == "concurrent-probe"):
        assert exported[probe.parent.span_id] in observations
    assert get_agent_monitoring_context() is None
