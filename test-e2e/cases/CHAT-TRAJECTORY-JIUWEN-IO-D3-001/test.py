# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read Jiuwen's actual user answer and tool I/O through a fresh Ops service."""

import asyncio
import json
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import time_ns
from types import SimpleNamespace
from uuid import uuid4

import pytest
from jiuwen_bridge_fixture import provider as tool_provider
from opentelemetry import metrics, trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import ALWAYS_OFF, ALWAYS_ON
from shared.jiuwen_peer import model_config, provider as delegation_provider
from shared.trajectory_exchange import Catalog, http_app
from shared.trajectory_otlp import archived_requests, indexed_spans, portable_protobuf, telemetry_receiver

import nexent.core.tools as tools
from infrastructure.trace.trajectory_processor import LocalTrajectoryProcessor
from infrastructure.trace.trajectory_store import CaptureIdentity, RunWriter, TrajectoryFileStore
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.orchestration.entry import agent_run
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, SandboxScope
from nexent.core.concurrency import LanePolicy, ManagedThreadSpec, ThreadManager
from nexent.core.utils.observer import MessageObserver
from nexent.monitor import (
    AgentRunMetadata, MonitoringConfig, agent_monitoring_context, get_agent_monitoring_context, get_monitoring_manager,
)
from ops.services.trajectory.primitives import ReferenceStore
from ops.services.trajectory.service import TrajectoryService

pytestmark = [pytest.mark.case_id("CHAT-TRAJECTORY-JIUWEN-IO-D3-001"), pytest.mark.stage("D3")]
CONVERSATION = "/trajectory/conversations/123"
IDENTITY = CaptureIdentity("source", "owner", "123", "7")


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with TemporaryDirectory(dir=tmp_path.resolve()) as directory:
        root = Path(directory)
        TrajectoryFileStore.provision(root)
        writer = LocalTrajectoryProcessor(TrajectoryFileStore(root, authorize=lambda _: None),
                                          get_agent_monitoring_context)
        tracer = TracerProvider(shutdown_on_exit=False)
        tracer.add_span_processor(writer)
        manager = get_monitoring_manager()
        monkeypatch.setattr(manager, "_config", MonitoringConfig(
            enable_telemetry=True, provider="local_file", local_span_processor=writer, export_metrics=False,
        ))
        monkeypatch.setattr(manager, "_tracer", tracer.get_tracer("jiuwen-trajectory-io"))
        lanes = ("agent-run", "model-tool-io", "control-io", "mcp-session", "background-service", "sandbox")
        threads = ThreadManager("jiuwen-trajectory-case", {lane: LanePolicy(lane, 4, 8) for lane in lanes})
        threads.start()
        try:
            writer.start(threads, ManagedThreadSpec("trajectory-writer", "case", close_hook=writer.request_stop))
            yield SimpleNamespace(root=root, writer=writer, threads=threads, monkeypatch=monkeypatch)
        finally:
            tracer.shutdown()
            drained = asyncio.run(threads.shutdown(timeout=5))
            assert not drained.stuck_execution_ids
            assert threads.snapshot().active_count == 0
    assert not root.exists()


async def run(archive, url, *, tool=None, delegate=False, cancel_at=None, workspace=None, query=None, lang="en"):
    children = [AgentConfig(name="child", agent_core="jiuwen", agent_id=8, description="Delegate task",
                            model_name="child", tools=[], max_steps=3)] if delegate else []
    config = AgentConfig(agent_core="jiuwen", name="root", agent_id=7, description="Solve the request",
                         model_name="root", tools=[tool] if tool else [], worker_agents=children, max_steps=3)
    models = [model_config(url, "source", "root", 7)]
    if delegate:
        models.append(model_config(url, "source", "child", 8))
    info = AgentRunInfo(query=query or ("Delegate twice and then answer" if delegate else "Compute 2 plus 3"),
                        agent_config=config, model_config_list=models, history=[], observer=MessageObserver(lang=lang),
                        stop_event=Event(), conversation_id=123, user_id="owner", tenant_id="source")
    if workspace is not None:
        info.sandbox_config = SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM)
        info.workspace_path = str(workspace)
        info.workspace_run_id = workspace.name
    metadata = AgentRunMetadata(agent_id=7, conversation_id=123, user_id="owner", tenant_id="source")
    output = []

    async def consume():
        with agent_monitoring_context(replace(metadata, extra_metadata={"core_type": "smolagents"})):
            async for event in agent_run(info, thread_manager=archive.threads):
                output.append(json.loads(event))

    async with asyncio.timeout(30):
        pending = asyncio.create_task(consume())
        try:
            if cancel_at is not None:
                while not cancel_at():
                    assert not pending.done(), "Execution stopped before first model fragment"
                    await asyncio.sleep(0.01)
                assert archive.writer.force_flush(5000)
                reader = TrajectoryFileStore(archive.root, authorize=lambda _: None)
                active, = reader.manifest(IDENTITY)["runs"]
                assert active["publication_no"] is None and active["business_status"] == "running"
                assert_ended_spans(archive, active["trajectory_id"])
                info.cancellation_scope.cancel()
            try:
                await pending
            except asyncio.CancelledError:
                if cancel_at is None or not info.stop_event.is_set():
                    raise
            # Cancellation may end the public stream before the worker seals its trace.
            await asyncio.gather(asyncio.wrap_future(info.thread_future), return_exceptions=True)
        finally:
            if not pending.done():
                info.stop_event.set()
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
    return info, output


def data(response):
    assert response.status_code == 200, response.text
    return response.json()["data"]


def assert_ended_spans(archive, trajectory_id):
    path, = archive.root.rglob(trajectory_id + ".otlp.jsonl")
    spans = [
        span
        for line in path.read_bytes().splitlines()
        for resource in json.loads(line)["resourceSpans"]
        for scope in resource["scopeSpans"]
        for span in scope["spans"]
    ]
    assert all(span["name"] != "nexent.trajectory.fragment" and int(span["endTimeUnixNano"]) > 0 for span in spans)
    return spans


@contextmanager
def snapshot(archive, expected_status):
    assert archive.writer.force_flush(5000)
    reader = TrajectoryFileStore(archive.root, authorize=lambda _: None)
    execution, = reader.manifest(IDENTITY)["runs"]
    assert execution["core_type"] == "jiuwen"
    assert execution["capture_state"] == "ready"
    assert execution["business_status"] == expected_status
    assert assert_ended_spans(archive, execution["trajectory_id"])
    service = TrajectoryService(reader, Catalog(), ReferenceStore())
    with http_app(archive.monkeypatch, SimpleNamespace(service=service)) as http:
        client = http.client
        client.headers["Authorization"] = "admin"
        result = data(client.get(CONVERSATION + "/snapshot", params={"trajectory_id": execution["trajectory_id"]}))
        root, = [node for node in result["nodes"] if node["parent_id"] is None]
        assert root["attributes"]["nexent.core_type"] == "jiuwen"
        yield client, result["nodes"]


def body(client, node, slot):
    reference = node[slot]
    assert reference["availability"] == "available", (node["name"], slot, reference)
    full = data(client.get(CONVERSATION + "/contents/" + reference["content_id"]))["text"]
    assert reference["complete"] and reference["text"] == full
    return full


def final_answer(info, events):
    assert info.attempt_outcome == "completed"
    answer, = [event["content"] for event in events
               if event["type"] == "final_answer" and not event.get("invocation_id")]
    assert answer == info.run_result.final_content
    return answer


def install_add_tool(monkeypatch, calls, setup_times):
    class AddTool:
        name, description = "add", "Add two integers"
        inputs = {"a": {"type": "integer"}, "b": {"type": "integer"}}

        def __init__(self):
            setup_times.append(time_ns())

        def forward(self, a, b):
            calls.append((a, b))
            return a + b

    monkeypatch.setattr(tools, "TrajectoryAddTool", AddTool, raising=False)
    return ToolConfig(name="add", class_name="TrajectoryAddTool", source="local", params={})


def test_jiuwen_root_and_local_tool(archive, monkeypatch):
    calls, tool_setup = [], []
    tool = install_add_tool(monkeypatch, calls, tool_setup)

    async def execute():
        async with tool_provider("echo_history", "native") as (base, state):
            info, events = await run(archive, base, tool=tool)
        assert not state["server_errors"]
        assert len(state["requests"]) == 2 and calls == [(2, 3)]
        return final_answer(info, events)

    answer = asyncio.run(execute())
    assert answer == "SPIKE_FINAL_RESULT_5"
    with snapshot(archive, "completed") as (client, nodes):
        root, = [node for node in nodes if node["parent_id"] is None]
        add, = [node for node in nodes if node["kind"] == "tool"]
        assert add["name"] == "add" and add["parent_id"] == root["id"]
        assert json.loads(body(client, add, "input")) == {"a": 2, "b": 3}
        assert body(client, add, "output") == "5"
        assert body(client, root, "output") == answer
        assert not any(node["name"] == "agent.runtime.prepare" for node in nodes)
        tail, = [node for node in nodes if node["name"] == "agent.after_last_call"]
        assert tail["parent_id"] == root["id"] and tail["finished_at"] == root["finished_at"]
        assert tail["started_at"] == max(n["finished_at"] for n in nodes if n["kind"] in ("model", "tool"))
        assert tail["duration_ms"] > 0 and tail["usage"] is None
        assert not any(n["name"].startswith("agent.sandbox.") for n in nodes)
        before, = [node for node in nodes if node["name"] == "agent.before_first_call"]
        first = min(node["started_at"] for node in nodes if node["kind"] in ("model", "tool"))
        assert before["parent_id"] == root["id"] and before["status"] == "completed"
        assert before["started_at"] == root["started_at"] and before["finished_at"] == first
        assert before["usage"] is None and root["model_call_count"] == 2 and root["tool_call_count"] == 1
        assert before["kind"] == "phase"
        manifest = json.loads(next(archive.root.rglob("meta.json")).read_bytes())
        saved = {span["spanId"]: span for span in assert_ended_spans(archive, manifest["runs"][0]["trajectory_id"])}
        timings = before["attributes"]["nexent.runtime.timings_ms"]
        assert sum(timings.values()) == pytest.approx(before["duration_ms"])
        first_ns = min(int(s["startTimeUnixNano"]) for s in saved.values() if s["name"] == "model.attempt")
        for label, name in (("initialize", "agent.execution.initialize"), ("context", "context.assemble"),
                            ("request", "model.request.prepare"), ("build", "agent.runtime.prepare")):
            source, = [s for s in saved.values() if s["name"] == name and int(s["endTimeUnixNano"]) <= first_ns]
            elapsed = int(source["endTimeUnixNano"]) - int(source["startTimeUnixNano"])
            assert timings[label] == pytest.approx(elapsed / 1e6)
            assert not any(n["name"] == name for n in nodes)
        build, = [span for span in saved.values() if span["name"] == "agent.runtime.prepare"]
        created, = tool_setup
        assert int(build["startTimeUnixNano"]) <= created <= int(build["endTimeUnixNano"])
        assert int(build["endTimeUnixNano"]) <= first_ns
        assert not any(s["name"].startswith("agent.sandbox.") for s in saved.values())
        assert not timings.get("separate")


@pytest.mark.parametrize("backend", ["local", "docker"])
def test_jiuwen_python_allocates_sandbox_on_first_use(archive, monkeypatch, backend):
    from nexent.core.agents.sandbox.execution import SandboxPoolManager

    allocation, workspace_setup, execution, releases = [], [], [], []
    workspace = archive.root.parent / "workspaces" / uuid4().hex if backend == "docker" else None
    source_code = "print(2 + 3)"

    class Executor:
        _nexent_backend = backend

        def cleanup(self):
            assert backend == "local"
            releases.append(self)

        def send_tools(self, tools):
            assert "nexent_execute_python" not in tools

        def __call__(self, code):
            if "NEXENT_WORKSPACE" in code:
                workspace_setup.append(time_ns())
                return
            assert code == source_code
            execution.append(time_ns())
            return SimpleNamespace(output=None, logs="5", is_final_answer=False)

    executor = Executor()

    def acquire(*args, **kwargs):
        allocation.append(time_ns())
        return executor

    def release(owned, _):
        assert backend == "docker"
        releases.append(owned)

    pool = SimpleNamespace(acquire=acquire, release=release)
    monkeypatch.setattr(SandboxPoolManager, "get_instance", lambda: pool)

    async def execute():
        async with tool_provider("normal", "native", native_tool="nexent_execute_python",
                                 native_arguments=[json.dumps({"code": source_code})]) as (base, state):
            info, events = await run(archive, base, workspace=workspace)
        assert not state["server_errors"] and len(state["requests"]) == 2
        return final_answer(info, events)

    assert asyncio.run(execute()) == "SPIKE_FINAL_RESULT_5"
    assert releases == [executor]
    with snapshot(archive, "completed") as (client, nodes):
        root, = [n for n in nodes if n["parent_id"] is None]
        assert root["model_call_count"] == 2 and root["executor_call_count"] == 1
        assert root["business_tool_call_count"] == 0
        before, = [n for n in nodes if n["name"] == "agent.before_first_call"]
        first, second = sorted((n for n in nodes if n["kind"] == "model"), key=lambda n: n["started_at"])
        call, = [n for n in nodes if n["name"] == "nexent_execute_python"]
        initialize, = [n for n in nodes if n["name"] == "agent.sandbox.initialize"]
        code, = [n for n in nodes if n["name"] == "code.execute"]
        assert before["finished_at"] == first["started_at"]
        assert first["finished_at"] <= call["started_at"] <= initialize["started_at"]
        assert initialize["parent_id"] == code["parent_id"] == call["id"]
        assert initialize["finished_at"] <= code["started_at"] <= code["finished_at"] <= call["finished_at"]
        assert call["finished_at"] <= second["started_at"]
        assert json.loads(body(client, initialize, "output")) == {"backend": backend, "fallback": False}
        assert json.loads(body(client, code, "input")) == {"code": source_code}
        assert json.loads(body(client, code, "output"))["logs"] == "5"
        phases = [(initialize, allocation), (code, execution)]
        if workspace is None:
            assert not workspace_setup and not any(n["name"] == "agent.sandbox.workspace" for n in nodes)
        else:
            work, = [n for n in nodes if n["name"] == "agent.sandbox.workspace"]
            assert work["parent_id"] == call["id"] and not workspace.exists()
            assert initialize["finished_at"] <= work["started_at"] <= work["finished_at"] <= code["started_at"]
            phases.append((work, workspace_setup))
        manifest = json.loads(next(archive.root.rglob("meta.json")).read_bytes())
        saved = {span["spanId"]: span for span in assert_ended_spans(archive, manifest["runs"][0]["trajectory_id"])}
        for phase, times in phases:
            activity, = times
            source = saved[phase["source"]["span_id"]]
            assert int(source["startTimeUnixNano"]) <= activity <= int(source["endTimeUnixNano"])
            duration = next(next(iter(item["value"].values())) for item in source["attributes"]
                            if item["key"] == "nexent.duration_ms")
            assert phase["duration_ms"] == pytest.approx(float(duration))


def test_jiuwen_directory_failure_then_recovery(archive):
    with TemporaryDirectory(dir=archive.root.parent) as work:
        tool = ToolConfig(
            name="list_directory", class_name="ListDirectoryTool", source="local", params={"init_path": work},
        )
        arguments = ['{"directory_path":"missing-subdirectory"}', '{"directory_path":"."}']

        async def execute():
            async with tool_provider("normal", "native", native_arguments=arguments, native_tool=tool.name) as (url, peer):
                info, _ = await run(archive, url, tool=tool, query="先查询不存在的目录，再查询当前工作区", lang="zh")
            assert not peer["server_errors"] and len(peer["requests"]) == 3
            assert info.attempt_outcome == "completed"

        asyncio.run(execute())
        with snapshot(archive, "completed") as (client, nodes):
            root, = [n for n in nodes if n["parent_id"] is None]
            failed, recovered = [n for n in nodes if n["kind"] == "tool"]
            assert root["tool_call_count"] == 2 and root["model_call_count"] == 3
            assert root["business_tool_call_count"] == 2 and root["executor_call_count"] == 0
            models = [node for node in nodes if node["kind"] == "model"]
            for call, model in zip((failed, recovered), models[:2], strict=True):
                assert json.loads(body(client, call, "input")) == {
                    "directory_path": "missing-subdirectory" if call is failed else ".",
                    "max_depth": 3, "show_hidden": False, "show_size": True,
                }
                assert call["attributes"]["nexent.model.request_id"] == model["attributes"]["nexent.model.request_id"]
                assert call["attributes"]["nexent.call_id"] and call["attributes"]["nexent.tool.provider_call_id"]
            assert failed["name"] == recovered["name"] == "list_directory"
            assert failed["status"] == "failed" and recovered["status"] == "completed"
            assert "目录不存在" in failed["failure_reason"] and "FileNotFoundError" in failed["failure_reason"]
            assert work not in failed["failure_reason"] and "missing-subdirectory" not in failed["failure_reason"]
            assert failed["output"]["text"] is None and failed["output"]["content_id"] is None
            assert "failure_reason" not in recovered and "failure_reason" not in root
            assert json.loads(body(client, recovered, "output"))["status"] == "success"
    assert not Path(work).exists()


def test_jiuwen_delegated_tool_bodies(archive):
    with delegation_provider("normal", child_answer=lambda request: "reply-" + request["messages"][-1]["content"]) as peer:
        base, requests, _, _ = peer
        info, events = asyncio.run(run(archive, base, delegate=True))
        assert Counter(item["role"] for item in requests) == {"root": 2, "child": 2}
    answer = final_answer(info, events)
    assert answer == "root-ready"
    with snapshot(archive, "completed") as (client, nodes):
        root, = [node for node in nodes if node["parent_id"] is None]
        assert body(client, root, "output") == answer
        tools = [node for node in nodes if node["kind"] == "tool"]
        assert len(tools) == 2
        tasks = set()
        for tool in tools:
            assert tool["parent_id"] == root["id"] and tool["name"] == "child"
            child, = [n for n in nodes if n["kind"] == "agent" and n["parent_id"] == tool["id"]]
            assert child["attributes"]["nexent.core_type"] == "jiuwen"
            task = body(client, child, "input")
            assert json.loads(body(client, tool, "input")) == {"task": task}
            assert body(client, tool, "output") == body(client, child, "output") == "reply-" + task
            tasks.add(task)
        assert tasks == {"task-1", "task-2"}


@pytest.mark.parametrize(("mode", "outcome", "status"), [("auth", "failed", "failed"),
                                                         ("cancel", "stopped", "cancelled")])
def test_jiuwen_no_final_answer(archive, mode, outcome, status):
    async def execute():
        async with tool_provider(mode, "native") as (base, state):
            cancel_at = (lambda: state["first_fragment_no_tool"]) if mode == "cancel" else None
            info, _ = await run(archive, base, cancel_at=cancel_at)
            assert info.attempt_outcome == outcome
            assert len(state["requests"]) == 1 and not state["server_errors"]
            if mode == "cancel":
                async with asyncio.timeout(3):
                    while not state.get("cancel_response_closed"):
                        await asyncio.sleep(0.01)

    asyncio.run(execute())
    with snapshot(archive, status) as (_, nodes):
        root, = [node for node in nodes if node["parent_id"] is None]
        assert root["output"]["text"] is None and root["output"]["content_id"] is None


@pytest.mark.parametrize("recovers", [True, False], ids=["invalid-json-recovered", "required-field-failed"])
def test_jiuwen_native_argument_rejection(archive, monkeypatch, recovers):
    private_value = "19743917"
    missing = '{"a":' + private_value + '}'
    arguments = [missing[:-1], '{"a":2,"b":3}'] if recovers else [missing, missing]
    calls = []
    tool = install_add_tool(monkeypatch, calls, [])

    async def execute():
        async with tool_provider("normal", "native", native_arguments=arguments) as (url, peer):
            info, events = await run(archive, url, tool=tool)
        assert not peer["server_errors"]
        assert len(peer["requests"]) == (3 if recovers else 2)
        return info, events

    info, events = asyncio.run(execute())
    status = "completed" if recovers else "failed"
    assert info.attempt_outcome == status
    assert calls == ([(2, 3)] if recovers else [])
    errors = [event["step_error"] for event in events if event.get("step_error")]
    expected_reason = "arguments_invalid_json" if recovers else "arguments_required"
    assert len(errors) == (1 if recovers else 2)
    assert all(error["diagnostic_code"] == expected_reason for error in errors)
    request_ids = [str(error["request_id"]) for error in errors]
    assert len(set(request_ids)) == len(errors)

    with snapshot(archive, status) as (_, nodes):
        root, = [node for node in nodes if node["parent_id"] is None]
        models = sorted((node for node in nodes if node["kind"] == "model"), key=lambda node: node["started_at"])
        phases = [node for node in nodes if node["name"] == "jiuwen.tool_arguments.rejected"]
        tools_called = [node for node in nodes if node["kind"] == "tool"]
        assert len(models) == root["model_call_count"] == (3 if recovers else 2)
        assert all(node["status"] == "completed" for node in models)
        assert len(tools_called) == root["tool_call_count"] == len(calls)
        assert len(phases) == len(errors)
        assert all(node["kind"] == "phase" and node["status"] == "failed" for node in phases)

        rejected = [node["tool_argument_rejection"] for node in models[:len(errors)]]
        assert [item["request_id"] for item in rejected] == request_ids
        assert sorted((node["tool_argument_rejection"] for node in phases), key=lambda item: item["request_id"]) == sorted(
            rejected, key=lambda item: item["request_id"]
        )
        for diagnostic in rejected:
            assert diagnostic["reason"] == expected_reason and diagnostic["tool_name"] == "add"
            assert diagnostic.get("missing_fields", []) == ([] if recovers else ["b"])
            assert private_value not in json.dumps(diagnostic)
        assert all(not node.get("tool_argument_rejection") for node in models[len(errors):])
        if recovers:
            assert not root.get("tool_argument_rejection") and not root.get("failure_reason")
            assert tools_called[0]["name"] == "add"
        else:
            assert root["tool_argument_rejection"] == rejected[-1]


@pytest.fixture
def dual_capture(archive, telemetry_receiver, monkeypatch):
    from nexent.monitor import monitoring

    manager = get_monitoring_manager()
    previous = dict(manager.__dict__)

    def configure(mirror, sampled):
        # Isolate the one-time global OTel registration while exercising product setup.
        with monkeypatch.context() as patch:
            patch.setattr(monitoring, "TracerProvider", lambda **kw: TracerProvider(
                **kw, sampler=ALWAYS_ON if sampled else ALWAYS_OFF, shutdown_on_exit=False))
            patch.setattr(trace, "set_tracer_provider", lambda provider: None)
            patch.setattr(trace, "get_tracer", lambda *a, **kw: manager._tracer_provider.get_tracer(*a, **kw))
            patch.setattr(metrics, "set_meter_provider", lambda provider: None)
            patch.setattr(metrics, "get_meter", lambda *a, **kw: manager._meter_provider.get_meter(*a, **kw))
            remote_config = MonitoringConfig(
                enable_telemetry=True, provider="otlp", export_metrics=False,
                otlp_endpoint=telemetry_receiver.endpoint, trace_content_mode="metrics",
                export_trajectory_content=mirror,
            )
            # Runtime attaches its archive processor to an already configured remote provider.
            manager.configure(remote_config)
            manager.configure_local_capture(replace(remote_config, local_span_processor=archive.writer,
                                                   capture_local_traces=True))
        return manager

    try:
        yield configure
    finally:
        if manager._tracer_provider is not previous["_tracer_provider"]:
            manager._tracer_provider.shutdown()
            manager._meter_provider.shutdown()
        manager.__dict__.clear()
        manager.__dict__.update(previous)


@pytest.mark.parametrize(("mirror", "sampled"), [(True, True), (True, False), (False, True)],
                         ids=["complete-sampled", "complete-record-only", "default"])
def test_jiuwen_local_and_otlp_capture(archive, dual_capture, telemetry_receiver, monkeypatch, mirror, sampled):
    manager = dual_capture(mirror, sampled)
    with manager.tracer.start_as_current_span("outside-conversation"):
        pass
    calls = []
    tool = install_add_tool(monkeypatch, calls, [])
    long_message = "会话字段对照 " * 12000
    secret = "test-only-private-token"
    query = long_message + "https://example.test/path?token=" + secret
    bad = "{'a':2,'b':3}"

    async def execute():
        async with tool_provider("normal", "native", native_arguments=[bad, bad]) as (url, peer):
            info, _ = await run(archive, url, tool=tool, query=query)
        assert not peer["server_errors"] and len(peer["requests"]) == 2
        assert info.attempt_outcome == "failed" and calls == []

    asyncio.run(execute())
    with snapshot(archive, "failed") as (client, nodes):
        assert len([n for n in nodes if n["name"] == "jiuwen.tool_arguments.rejected"]) == 2
        saved, = json.loads(next(archive.root.rglob("meta.json")).read_bytes())["runs"]
        assert saved["body_blocks"]
        expected = indexed_spans(portable_protobuf(row) for row in archived_requests(client))
    assert manager._tracer_provider.force_flush(5000)
    assert all(path == "/v1/traces" for path, _ in telemetry_receiver.requests)
    received = indexed_spans(request for _, request in telemetry_receiver.requests)
    outside = [key for key, record in received.items() if record[-1].name == "outside-conversation"]
    assert len(outside) == int(sampled)
    for key in outside:
        del received[key]
    for records in (expected, received):
        root, = [record[-1] for record in records.values() if record[-1].name == "agent.run"]
        assert {attr.key: attr.value.string_value for attr in root.attributes}["nexent.core_type"] == "jiuwen"
    local_bodies = b"".join(record[-1].SerializeToString() for record in expected.values())
    assert long_message.encode() in local_bodies and secret.encode() not in local_bodies
    if mirror:
        assert received.keys() == expected.keys()
        for identity, record in expected.items():
            assert received[identity] == record, (record[-1].name, identity[-1].hex())
        names = [record[-1].name for record in received.values()]
        assert names.count("model.attempt") == names.count("jiuwen.tool_arguments.rejected") == 2
        assert all(bool(record[-1].flags & 1) == sampled for record in received.values())
    else:
        assert sum(1 for record in received.values() if record[-1].name == "agent.run") == 1
        assert all(record[-1].name not in {"model.attempt", "jiuwen.tool_arguments.rejected"}
                   for record in received.values())
        assert all(long_message.encode() not in record[-1].SerializeToString() for record in received.values())


def test_jiuwen_mirror_excludes_unconfirmed_spans(archive, dual_capture, telemetry_receiver, monkeypatch):
    manager = dual_capture(True, True)
    attempted = []

    def failed_write(self, requests, **options):
        attempted.append(options["batch_id"])
        raise OSError("Controlled archive failure")

    monkeypatch.setattr(RunWriter, "append", failed_write)

    async def execute():
        async with tool_provider("plain", "native") as (url, peer):
            info, _ = await run(archive, url)
        assert len(peer["requests"]) == 1 and not peer["server_errors"]
        assert info.attempt_outcome == "completed"

    asyncio.run(execute())
    assert manager._tracer_provider.force_flush(5000)
    local, = TrajectoryFileStore(archive.root, authorize=lambda _: None).manifest(IDENTITY)["runs"]
    assert local["confirmed_bytes"] == 0 and local["capture_state"] == "incomplete"
    assert attempted and all(count == 2 for count in Counter(attempted).values())
    assert not telemetry_receiver.requests
