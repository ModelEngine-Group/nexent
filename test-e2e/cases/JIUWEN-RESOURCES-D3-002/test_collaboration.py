# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import json
import re
import socket
import sys
from pathlib import Path
from uuid import uuid4
import pytest
ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT/'sdk'), str(ROOT/'backend'), str(ROOT/'test-e2e/infra/automation')]
from jiuwen_collaboration_runtime import run_collaboration
from jiuwen_bridge_runtime import stop_infrastructure
from jiuwen_bridge_fixture import jiuwen_a2a_runtime
from jiuwen_parallel_runtime import run_parallel_roots
from jiuwen_resource_runtime import resource_provider, run_native_a2a_image_inspection, run_native_parallel_resources

@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    stop_infrastructure()

pytestmark = [
    pytest.mark.case_id("JIUWEN-RESOURCES-D3-002"),
    pytest.mark.stage("D3"),
    pytest.mark.usefixtures("jiuwen_a2a_runtime"),
]


@pytest.mark.parametrize("parent,child,protocol", [
    ("jiuwen", "jiuwen", "native"), ("jiuwen", "jiuwen", "text"),
    ("jiuwen", "smolagents", "native"), ("jiuwen", "smolagents", "text"),
    ("smolagents", "jiuwen", "native"), ("smolagents", "jiuwen", "text"),
    ("smolagents", "smolagents", "native"),
])
def test_only_root_clarifies_after_child_returns_missing_information(monkeypatch, parent, child, protocol):
    from nexent.core.agents.prompt.clarification import child_information_policy

    info, state, output, cores = asyncio.run(run_collaboration(
        monkeypatch, parent, child, protocol, "JSONRPC", fault="missing_information"))
    assert info.attempt_outcome == "completed", output[-2:]
    assert ("delegate", child) in cores and ("parent", parent) in cores
    assert len(state["parent"]) == 2 and len(state["child"]) == 1
    assert not state["effects"] and not state["parent_effects"]
    child_request = state["child"][0]
    assert child_information_policy("en") in json.dumps(child_request)
    assert "ask_user(" not in json.dumps(child_request)
    assert all(tool.get("function", {}).get("name") != "ask_user" for tool in child_request.get("tools", []))
    assert "MISSING_INPUT: birth date" in json.dumps(state["parent"][1])
    forms = [event for event in output if event["type"] == "human_interaction"]
    assert len(forms) == 1 and not forms[0].get("invocation_id")
    form = forms[0]["content"]
    form = json.loads(form) if isinstance(form, str) else form
    assert form["questions"][0]["id"] == "birth"
    assert not any(event["type"] == "error" for event in output)
    assert sum(event["type"] == "subagent_start" for event in output) == 1
    assert sum(event["type"] == "subagent_end" for event in output) == 1


@pytest.mark.parametrize("parent,protocol", [("smolagents", "native"), ("jiuwen", "native"), ("jiuwen", "text")])
def test_root_clarifies_before_explicit_delegation(monkeypatch, parent, protocol):
    info, state, output, cores = asyncio.run(run_collaboration(
        monkeypatch, parent, "jiuwen", protocol, "JSONRPC", fault="pre_delegation_clarification"))
    assert info.attempt_outcome == "completed", output[-2:]
    assert ("parent", parent) in cores and not any(name == "delegate" for name, _ in cores)
    assert len(state["parent"]) == 1 and not state["child"]
    assert not state["effects"] and not state["parent_effects"]
    forms = [event for event in output if event["type"] == "human_interaction"]
    assert len(forms) == 1 and not forms[0].get("invocation_id")
    form = forms[0]["content"]
    form = json.loads(form) if isinstance(form, str) else form
    assert form["questions"][0]["id"] == "birth"
    assert not any(event["type"] in {"error", "subagent_start", "subagent_end"} for event in output)


@pytest.mark.parametrize("parent,child,protocol,remote_protocol", [
    ("jiuwen", "jiuwen", "native", "JSONRPC"),
    ("jiuwen", "jiuwen", "text", "JSONRPC"),
    ("jiuwen", "smolagents", "native", "JSONRPC"),
    ("jiuwen", "smolagents", "text", "JSONRPC"),
    ("smolagents", "jiuwen", "native", "JSONRPC"),
    ("smolagents", "a2a", "native", "JSONRPC"),
    ("jiuwen", "a2a", "native", "JSONRPC"),
    ("jiuwen", "a2a", "text", "HTTP+JSON"),
])
def test_configured_collaboration(monkeypatch, parent, child, protocol, remote_protocol):
    info, state, output, cores = asyncio.run(run_collaboration(
        monkeypatch, parent, child, protocol, remote_protocol, structured_context=True,
    ))
    assert info.attempt_outcome == "completed", output[-2:]
    assert len(state["parent"]) == 2
    request = state["parent"][0]
    system = "\n".join(str(message["content"]) for message in request["messages"] if message["role"] == "system")
    if parent == "smolagents":
        assert system.count("result = delegate(task=") == 1
        assert "'task': {'type': 'string'" in system and "Returns output type: string" in system
        assert "additional_args" not in system
    elif protocol == "native":
        delegate = next(tool["function"] for tool in request["tools"] if tool["function"]["name"] == "delegate")
        assert delegate["parameters"]["required"] == ["task"]
        assert delegate["parameters"]["properties"]["task"]["type"] == "string"
        assert "result = delegate(task=" not in system
    else:
        assert not request.get("tools")
        messages = json.dumps(request["messages"])
        assert "available_tools" in messages and "delegate" in messages and "Task to execute." in messages
        assert "result = delegate(task=" not in system
    assert state["parent_effects"] == []
    assert ("parent", parent) in cores
    assert state["auth_ok"] and all(state["auth_ok"])
    assert len(state["native_invocations"]) == int(parent == "jiuwen")
    for agent_card, child_session in state["native_invocations"]:
        assert agent_card.rsplit("_agent_", 1)[0] in child_session
    assert sum(event.get("type") == "subagent_start" for event in output) == 1
    assert sum(event.get("type") == "subagent_end" for event in output) == 1
    start = next(event for event in output if event.get("type") == "subagent_start")
    end = next(event for event in output if event.get("type") == "subagent_end")
    assert start["invocation_id"] == end["invocation_id"]
    assert "CHILD_DONE" in str(output) and "PARENT_DONE" in str(output)
    if child == "a2a":
        assert len(state["remote"]) == 1 and not state["child"]
        assert state["remote_auth"] == [True]
        body = state["remote"][0]
        message = body.get("params", body)["message"]
        assert message["metadata"]["user_context"] == {"user_id": "trusted"}
        assert message["metadata"]["request_tag"] == "authorized-metadata"
        assert message["parts"] == [{"text": "CHILD_TASK_ONLY"}]
        assert "model" not in str(body) and "history" not in body
    else:
        assert ("delegate", child) in cores
        assert len(state["child"]) == 2 and not state["remote"]
        assert state["effects"] == ["child"]
        body = state["child"][0]
        assert "parent_only" not in str(body)
        assert "child_echo" in str(body)
        assert body["temperature"] == 0.2 and state["parent"][0]["temperature"] == 0.9
        assert "PARENT_SYSTEM_ONLY" not in str(body) and "PARENT_TASK_ONLY" not in str(body)
        assert "CHILD_TASK_ONLY" in str(body)
        assert "parent-only" not in str(body) and "child-only" not in str(body)


@pytest.mark.parametrize("remote_protocol", ["JSONRPC", "HTTP+JSON"])
def test_native_a2a_stream_has_same_child_result_live_and_in_history(monkeypatch, remote_protocol):
    from web.server.message_stream import AssistantMessageProjection, finalize_buffered_unit_fragments
    from nexent.core.agents.output.stream_adapter import NexentOutputAdapter
    from management.services.conversation.history_projection import normalize_nexent_history, project_runtime_history

    info, state, events, _ = asyncio.run(run_collaboration(
        monkeypatch, child_core="a2a", remote_protocol=remote_protocol, remote_stream=True,
    ))
    assert info.attempt_outcome == "completed"
    assert state["remote_methods"] == ["SendStreamingMessage" if remote_protocol == "JSONRPC"
                                       else "/remote/message:stream"]
    assert len(state["native_invocations"]) == 1 and state["remote_auth"] == [True]
    storage, projection = AssistantMessageProjection(persist_units=True), NexentOutputAdapter()
    live = []
    for event in events:
        live.extend(projection.push(event))
        storage.project(json.dumps(event))
    live.extend(projection.close("completed"))
    finalize_buffered_unit_fragments(storage.units)
    answer, units, invalid = project_runtime_history(info.run_result.final_content, storage.units)
    restored, status = normalize_nexent_history([
        {"type": unit["unit_type"], "content": unit["unit_content"], "unit_index": unit["unit_index"],
         "tool_call_id": unit["tool_call_id"], "invocation_id": unit["invocation_id"]}
        for unit in units
    ], "completed")
    assert not invalid and status == "completed" and answer == "PARENT_DONE"
    for stream in (live, restored):
        start, = [event for event in stream if event["type"] == "subagent_start"]
        end, = [event for event in stream if event["type"] == "subagent_end"]
        child_id = start["invocation_id"]
        assert child_id == end["invocation_id"]
        assert json.loads(end["content"])["status"] == "completed"
        answers = [event for event in stream if event["type"] == "final_answer"]
        previews = [event for event in answers if event["answer_phase"] == "delta"]
        assert previews and all(event["answer_preview"] and event["invocation_id"] == child_id for event in previews)
        assert "".join(event["content"] for event in previews) == "CHILD_DONE"
        if stream is live:
            assert [event["content"] for event in previews] == ["CHILD_", "DONE"]
        assert [(event.get("invocation_id"), event["answer_phase"], event["content"])
                for event in answers if event not in previews] == [
            (child_id, "complete", "CHILD_DONE"), (None, "complete", "PARENT_DONE"),
        ]
        assert all(stream.index(start) < stream.index(event) < stream.index(end) for event in previews)
        assert not {"model_output", "run_terminal", "tool_result"} & {event["type"] for event in stream}


@pytest.mark.parametrize("remote_protocol", ["JSONRPC", "HTTP+JSON"])
def test_smolagents_a2a_stream_publishes_preview_and_returns_full_child_result(monkeypatch, remote_protocol):
    info, state, events, _ = asyncio.run(run_collaboration(
        monkeypatch, parent_core="smolagents", child_core="a2a", remote_protocol=remote_protocol,
        remote_stream=True,
    ))
    assert info.attempt_outcome == "completed"
    expected_method = "SendStreamingMessage" if remote_protocol == "JSONRPC" else "/remote/message:stream"
    assert state["remote_methods"] == [expected_method] and state["remote_auth"] == [True]
    start, = [event for event in events if event["type"] == "subagent_start"]
    end, = [event for event in events if event["type"] == "subagent_end"]
    child_id = start["invocation_id"]
    answers = [event for event in events if event["type"] == "final_answer" and event.get("invocation_id") == child_id]
    assert [(e["answer_phase"], e["content"]) for e in answers] == [
        ("delta", "CHILD_"), ("delta", "DONE"), ("complete", ""),
    ]
    assert all(e["answer_preview"] for e in answers[:2])
    assert answers[-1]["accepted_answer"] == "CHILD_DONE" and child_id == end["invocation_id"]
    assert events.index(start) < events.index(answers[0]) < events.index(answers[-1]) < events.index(end)
    assert "CHILD_DONE" in json.dumps(state["parent"][-1])


def test_identical_child_calls_keep_read_only_contract(monkeypatch):
    info, state, events, _ = asyncio.run(run_collaboration(monkeypatch, repeat_child=True))
    assert info.attempt_outcome == "completed"
    assert len(state["child"]) == 2 and all("CHILD_TASK_ONLY" in str(body) for body in state["child"])
    assert all(not body.get("tools") for body in state["child"])
    issued_ids = {"call-child", "call-child-repeat"}
    assert {session.rsplit(":", 1)[1] for _, session in state["native_invocations"]} == issued_ids
    root_events = [event for event in events if not event.get("invocation_id")]
    for kind in ("tool", "tool_result"):
        calls = [event for event in root_events if event["type"] == kind and event.get("local_call_id")]
        assert len(calls) == 2 and {call["provider_call_id"] for call in calls} == issued_ids
    children = [event for event in events if event["type"] == "run_terminal" and event.get("invocation_id")]
    assert len({event["invocation_id"] for event in children}) == 2
    assert all(event["status"] == "completed" for event in children)
    _assert_native_parallel_output(info, events, tool_count=2, child_count=2)


def test_native_a2a_polls_known_task_without_resending_message(monkeypatch):
    info, state, events, _ = asyncio.run(run_collaboration(
        monkeypatch, child_core="a2a", fault="remote_poll",
    ))
    assert info.attempt_outcome == "completed" and state["remote_methods"] == ["SendMessage", "GetTask"]
    assert state["remote"][1]["params"]["id"] == "remote-task" and state["remote_auth"] == [True, True]
    child, = [event for event in events if event["type"] == "run_terminal" and event.get("invocation_id")]
    assert child["status"] == "completed" and child["final_content"] == "CHILD_DONE"


@pytest.mark.parametrize("fault,status", [("partial_timeout", "failed"), ("partial_cancel", "stopped"),
                                          ("partial_timeout_unresponsive_cancel", "failed"),
                                          ("remote_failed", "failed")])
def test_native_a2a_ends_child_without_publishing_failed_partial_result(monkeypatch, caplog, fault, status):
    _, state, events, _ = asyncio.run(run_collaboration(
        monkeypatch, child_core="a2a", fault=fault, remote_stream=True,
        run_timeouts={"mcp_close_timeout_seconds": 0.25},
    ))
    child_turns = [event for event in events if event["type"] == "run_terminal" and event.get("invocation_id")]
    assert len(child_turns) == 1 and child_turns[0]["status"] == status
    assert not child_turns[0]["final_content"]
    child_id = child_turns[0]["invocation_id"]
    child_answers = [event for event in events if event.get("invocation_id") == child_id
                     and event["type"] == "final_answer"]
    assert child_answers and all(event.get("answer_phase") == "delta" and event["answer_preview"]
                                 for event in child_answers)
    assert [event["type"] for event in events if event["type"] in {"subagent_start", "subagent_end"}] == [
        "subagent_start", "subagent_end",
    ]
    if fault != "remote_failed":
        assert state["remote_methods"] == ["SendStreamingMessage", "CancelTask"]
        assert state["remote"][1]["params"]["id"] == "remote-task"
        assert state["closed"]
    else:
        assert state["remote_methods"] == ["SendStreamingMessage"]
    if fault == "partial_timeout_unresponsive_cancel":
        assert "event=a2a_remote_cancel_failed" in caplog.text
    assert all(state["remote_auth"])


@pytest.mark.parametrize("protocol", ["native", "text"])
def test_parallel_roots_and_first_child_attempts_share_a_managed_runner_loop(monkeypatch, protocol):
    infos, outputs, state = asyncio.run(run_parallel_roots(monkeypatch, protocol))
    assert len(infos) == len(outputs) == 6
    for info, events in zip(infos, outputs):
        assert info.attempt_outcome == "completed"
        assert not [event for event in events if event.get("type") == "error"]
        starts = [event for event in events if event.get("type") == "subagent_start"]
        ends = [event for event in events if event.get("type") == "subagent_end"]
        terminals = [event for event in events if event.get("type") == "run_terminal" and event.get("invocation_id")]
        assert len(starts) == len(ends) == len(terminals) == 3
        assert {event["invocation_id"] for event in starts} == {event["invocation_id"] for event in terminals}
        assert all(event["status"] == "completed" for event in terminals)
        assert "bound to a different event loop" not in str(events)
        own = info.agent_config.name[-1]
        assert all(f"child_{own}_" in json.loads(event["content"])["invocation_name"] for event in starts)
        if protocol == "native":
            _assert_native_parallel_output(info, events)
    assert all(len(requests) == 4 for requests in state["requests"].values())
    if protocol == "native":
        assert len(state["overlapping_child_batches"]) == 6
        assert len(state["overlapping_read_batches"]) == 18
        for route, requests in state["requests"].items():
            for request in requests:
                names = {tool["function"]["name"] for tool in request.get("tools", [])}
                assert "parallel_executor" not in names
                if route.startswith("child"):
                    assert names == {"read_file"}
            if route.startswith("root"):
                for request_no in (1, 3):
                    messages = requests[request_no]["messages"]
                    ids = {f"call-{route}-{request_no}-{index}" for index in range(3)}
                    assert {message["tool_call_id"] for message in messages if message["role"] == "tool"} == ids


def _assert_native_parallel_output(info, events, *, tool_count=9, child_count=3):
    from web.server.message_stream import AssistantMessageProjection, finalize_buffered_unit_fragments
    from nexent.core.agents.output.stream_adapter import NexentOutputAdapter
    from management.services.conversation.history_projection import normalize_nexent_history, project_runtime_history

    output = NexentOutputAdapter()
    storage = AssistantMessageProjection(persist_units=True)
    live = []
    for event in events:
        live.extend(output.push(event))
        storage.project(json.dumps(event))
    live.extend(output.close("completed"))

    finalize_buffered_unit_fragments(storage.units)
    answer, units, invalid = project_runtime_history(info.run_result.final_content, storage.units)
    restored, status = normalize_nexent_history([
        {"type": unit["unit_type"], "content": unit["unit_content"], "unit_index": unit["unit_index"],
         "tool_call_id": unit["tool_call_id"], "invocation_id": unit["invocation_id"]}
        for unit in units
    ], "completed")
    assert not invalid and status == "completed"
    assert answer == info.run_result.final_content

    def identities(stream, kind):
        return [(event.get("invocation_id"), event.get("tool_call_id")) for event in stream
                if event["type"] == kind and (kind != "execution_logs" or event.get("local_call_id"))]

    for stream in (live, restored):
        calls = identities(stream, "tool")
        results = identities(stream, "execution_logs")
        assert len(calls) == len(set(calls)) == len(results) == tool_count
        assert set(calls) == set(results)
        starts = identities(stream, "subagent_start")
        ends = identities(stream, "subagent_end")
        assert len(starts) == len(ends) == child_count
        assert {item[0] for item in starts} == {item[0] for item in ends}
        assert not any(event["type"] in {"error", "model_output", "tool_result", "run_terminal"} for event in stream)
        assert [event["content"] for event in stream
                if event["type"] == "final_answer" and not event.get("invocation_id")] == [answer]

    for kind in ("tool", "execution_logs", "subagent_start", "subagent_end"):
        assert identities(live, kind) == identities(restored, kind)


@pytest.mark.skipif(sys.platform == "win32", reason="Run the Docker legacy workspace fixture from a Linux worker")
@pytest.mark.parametrize(("scenario", "scope"), [
    ("overlap", "system"), ("overlap", "session"), ("identical-invocations", "system"),
    ("isolated-timeout", "system"), ("parent-cancellation", "system"),
])
def test_native_python_children_overlap_in_parent_workspace(monkeypatch, tmp_path, scenario, scope):
    import docker

    from nexent.core.agents.sandbox import execution as sandbox

    pool = sandbox.SandboxPoolManager()
    suffix = uuid4().hex[:12]
    network_name = f"jiuwen-parallel-test-{suffix}"
    monkeypatch.setattr(sandbox, "SANDBOX_CONTAINER_NAME", network_name)
    monkeypatch.setattr(sandbox, "SANDBOX_NETWORK_NAME", network_name)
    monkeypatch.setattr(sandbox.SandboxPoolManager, "_instance", pool)
    acquired = []
    original = sandbox.build_python_executor

    def capture(config, *args, **kwargs):
        lease = original(config, *args, **kwargs)
        acquired.append((config, lease, lease.kernel_id, lease.container.id))
        return lease

    monkeypatch.setattr(sandbox, "build_python_executor", capture)
    client = docker.from_env()
    timeout_child = scenario == "isolated-timeout"
    cancel_parent = scenario == "parent-cancellation"

    def ready(barrier):
        if not acquired:
            return False
        check = "from pathlib import Path; import sys; assert len(list(Path(sys.argv[1]).glob('*'))) == 3"
        return acquired[0][1].container.exec_run(["python", "-c", check, barrier]).exit_code == 0

    try:
        infos, outputs, state = asyncio.run(run_parallel_roots(
            monkeypatch, "native", sandbox_workspace=tmp_path, sandbox_timeout=timeout_child,
            cancel_one=cancel_parent, sandbox_ready=ready, repeat_sandbox_child=scenario == "identical-invocations",
            sandbox_scope=sandbox.SandboxScope(scope),
        ))
        info, events = infos[0], outputs[0]
        assert info.attempt_outcome == ("stopped" if cancel_parent else "completed")
        # Each child executes Python. The coordinating parent does not acquire a kernel.
        assert len(acquired) == len({item[2] for item in acquired}) == 3
        assert len({item[3] for item in acquired}) == 1
        assert all(config.network_disabled and config.scope.value == scope for config, *_ in acquired)
        assert all(lease._closed for _, lease, *_ in acquired)
        assert not pool._executors and not pool._lease_owners
        lease = acquired[0][1]
        if scope == "system":
            kernels = lease._requests.get(f"{lease.base_url}/api/kernels", timeout=5)
            kernels.raise_for_status()
            assert kernels.json() == []
        else:
            with pytest.raises(docker.errors.NotFound):
                client.containers.get(lease.container.id)
        assert not tmp_path.exists() or not any(tmp_path.iterdir())
        if cancel_parent:
            assert not state["uploads"] and len(state["requests"]["root0"]) == 1
            return

        intervals = {}
        python_calls = {event["local_call_id"] for event in events
                        if event.get("tool_name") == "nexent_execute_python" and event["type"] == "tool"}
        for event in events:
            if (event["type"] == "tool_result" and event.get("local_call_id") in python_calls
                    and not event["is_error"] and event["result"].startswith("{")):
                logs = json.loads(event["result"])["logs"]
                match = re.search(r"SANDBOX_INTERVAL ([ABC]) ([\d.]+) ([\d.]+)", logs)
                assert match, logs
                intervals[match[1]] = float(match[2]), float(match[3])
        expected = {"B", "C"} if timeout_child else {"A", "B", "C"}
        assert set(intervals) == expected
        assert max(start for start, _ in intervals.values()) < min(end for _, end in intervals.values())
        assert len(state["uploads"]) == len(expected) and set(state["uploads"].values()) == expected
        assert all(key.endswith(f"/root0/outputs/child-{value}.txt") for key, value in state["uploads"].items())
        assert not [event for event in events if event["type"] == "file_artifact" and event.get("invocation_id")]
        returned = [message["content"] for message in state["requests"]["root0"][1]["messages"]
                    if message["role"] == "tool"]
        assert len(returned) == 3
        assert sum(result.startswith("DONE_child") for result in returned) == len(expected)
        if scenario == "identical-invocations":
            parent_calls = [event for event in events if event["type"] == "tool" and not event.get("invocation_id")]
            assert len(parent_calls) == 3
            assert all(call["tool_name"] == "child_0_A" and call["tool_arguments"] == {"task": "Task 0:A"}
                       for call in parent_calls)
            assert {call["provider_call_id"] for call in parent_calls} == {f"call-root0-1-{i}" for i in range(3)}
        if timeout_child:
            failed = [event for event in events if event["type"] == "tool_result"
                      and not event.get("invocation_id") and event["is_error"]]
            assert [event["provider_call_id"] for event in failed] == ["call-root0-1-0"]
            assert not info.stop_event.is_set()
        else:
            _assert_native_parallel_output(info, events, tool_count=6)
    finally:
        try:
            pool.shutdown(sandbox.logger)
            try:
                network = client.networks.get(network_name)
            except docker.errors.NotFound:
                pass
            else:
                if sandbox._is_containerized_runtime():
                    network.disconnect(socket.gethostname(), force=True)
                network.remove()
        finally:
            client.close()


@pytest.mark.skipif(sys.platform == "win32", reason="Run the Docker legacy workspace fixture from a Linux worker")
@pytest.mark.parametrize(("fail_generated", "workflow"), [
    (False, False), (True, False), (False, True),
], ids=["chat-success", "chat-failure", "workflow-success"])
def test_native_skill_and_workspace_scripts_reuse_the_run_workspace(monkeypatch, tmp_path, fail_generated, workflow):
    import docker

    from web.server.message_stream import AssistantMessageProjection, finalize_buffered_unit_fragments
    from nexent.core.agents.output.stream_adapter import NexentOutputAdapter
    from management.services.conversation.history_projection import normalize_nexent_history, project_runtime_history
    from nexent.core.agents.sandbox import execution as sandbox

    name = f"jiuwen-parallel-test-{uuid4().hex[:12]}"
    pool = sandbox.SandboxPoolManager()
    monkeypatch.setattr(sandbox, "SANDBOX_CONTAINER_NAME", name)
    monkeypatch.setattr(sandbox, "SANDBOX_NETWORK_NAME", name)
    monkeypatch.setattr(sandbox.SandboxPoolManager, "_instance", pool)
    workspaces = tmp_path / "runs"
    workspace_skills = workspaces / "root0" / "skills"
    package_copies, package_removals = [], []
    put_archive = docker.models.containers.Container.put_archive
    exec_run = docker.models.containers.Container.exec_run

    def capture_archive(container, path, data):
        if Path(path).is_relative_to(workspace_skills):
            package_copies.append(path)
        return put_archive(container, path, data)

    def capture_exec(container, command, *args, **kwargs):
        result = exec_run(container, command, *args, **kwargs)
        if command[:3] == ["rm", "-rf", "--"] and Path(command[-1]).is_relative_to(workspace_skills):
            package_removals.append((command[-1], result.exit_code))
        return result

    monkeypatch.setattr(docker.models.containers.Container, "put_archive", capture_archive)
    monkeypatch.setattr(docker.models.containers.Container, "exec_run", capture_exec)
    library = tmp_path / "library"
    skill = library / "spike-tenant" / "sample"
    (skill / "scripts").mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: sample\ndescription: Parallel script fixture\n"
        "script_outputs:\n  scripts/bundled.py:\n    kind: file\n    mime_types: [text/plain]\n---\n",
        encoding="utf-8",
    )

    def script(bundled, fail=False):
        content = (
            "import os\nimport sys\nimport time\nfrom pathlib import Path\n"
            "assert Path(sys.argv[1]).resolve() == Path('../inputs/attached.txt').resolve()\n"
            "assert Path(sys.argv[1]).read_text() == 'authorized input'\n"
            "assert Path('previous.txt').read_text() == 'prepared'\n"
            "assert Path.cwd() == Path(os.environ['NEXENT_WORKSPACE']) / 'outputs'\n"
            "label = sys.argv[2]\n"
            "output = Path(f'{label}.txt')\n"
        )
        if not workflow:
            content += (
                "barrier = Path('.cache/parallel')\n"
                "barrier.mkdir(parents=True, exist_ok=True)\n"
                "(barrier / label).touch()\n"
                "deadline = time.monotonic() + 8\n"
                "while len(list(barrier.iterdir())) < 3:\n"
                "    assert time.monotonic() < deadline, 'Skill subprocesses did not overlap'\n"
                "    time.sleep(0.05)\n"
            )
        if fail:
            return content + "print('started before failure')\nraise RuntimeError('controlled failure')\n"
        content += "output.write_text(label)\n"
        if bundled:
            content += (
                "import json\n"
                "print(json.dumps({'status': 'success', 'artifacts': [{'kind': 'file', 'file_name': output.name, "
                "'mime_type': 'text/plain', 'absolute_path': str(output.resolve()), "
                "'file_size_bytes': output.stat().st_size}]}))\n"
            )
        else:
            content += "print(label)\n"
        return content

    (skill / "scripts" / "bundled.py").write_text(script(True), encoding="utf-8")
    client = docker.from_env()
    try:
        infos, outputs, state = asyncio.run(run_parallel_roots(
            monkeypatch, "native", sandbox_workspace=workspaces,
            skill_fixture=(library, script(False, fail_generated)),
            skill_response_mode="python_workflow" if workflow else "chat",
        ))
        assert infos[0].attempt_outcome == "completed"
        calls = [event for event in outputs[0] if event["type"] == "tool_result"]
        assert {event["provider_call_id"]: event["is_error"] for event in calls} == {
            "skill-0": False, "skill-1": False, "skill-2": fail_generated,
        }
        assert len(state["requests"]["root0"]) == 2
        model_results = {}
        for item in state["requests"]["root0"][1]["messages"]:
            if item["role"] != "tool":
                continue
            execution_note, separator, output = item["content"].partition("\n[Tool output]\n")
            assert separator and execution_note.startswith("[Nexent execution] run_skill_script")
            assert "actual_backend=docker" in execution_note
            model_results[item["tool_call_id"]] = output
        assert {event["provider_call_id"]: event["result"] for event in calls} == model_results
        script_ids = {event["local_call_id"] for event in calls}
        assert not any(event["type"] == "execution_logs" and event.get("tool_call_id") in script_ids
                       for event in outputs[0])
        if workflow:
            projection = NexentOutputAdapter()
            storage = AssistantMessageProjection(persist_units=True)
            live = []
            for event in outputs[0]:
                live.extend(projection.push(event))
                storage.project(json.dumps(event))
            live.extend(projection.close("completed"))
            finalize_buffered_unit_fragments(storage.units)
            _, units, invalid = project_runtime_history(infos[0].run_result.final_content, storage.units)
            assert not invalid
            restored, status = normalize_nexent_history([
                {"type": unit["unit_type"], "content": unit["unit_content"], "unit_index": unit["unit_index"],
                 "tool_call_id": unit["tool_call_id"], "invocation_id": unit["invocation_id"]}
                for unit in units
            ], "completed")
            assert status == "completed"
            for stream in (live, restored):
                public_ids = {event["tool_call_id"] for event in stream
                              if event["type"] == "tool" and event["tool_name"] == "run_skill_script"}
                assert len(public_ids) == len(model_results)
                results = [(event["provider_call_id"], event["content"]) for event in stream
                           if event["type"] == "execution_logs" and event.get("tool_call_id") in public_ids]
                assert sorted(results) == sorted(model_results.items())
        if fail_generated:
            assert "RuntimeError: controlled failure" in model_results["skill-2"]
            assert "started before failure" in model_results["skill-2"]
        else:
            assert model_results["skill-2"] == "generated\n"
        assert not list(workspaces.glob("*"))
        assert not pool._executors and not pool._lease_owners
        copied_package, = package_copies
        assert package_removals == [(copied_package, 0)]
        expected = ["bundled-a", "bundled-b"] + ([] if fail_generated else ["generated"])
        uploads = {key: value for key, value in state["uploads"].items() if value in expected}
        assert sorted(uploads.values()) == expected
        assert all(key.endswith(f"/root0/outputs/{value}.txt") for key, value in uploads.items())
        assert all(any(f"s3://fixture/{key}" in result for result in model_results.values())
                   for key, value in uploads.items() if value.startswith("bundled"))
    finally:
        try:
            pool.shutdown(sandbox.logger)
            try:
                network = client.networks.get(name)
            except docker.errors.NotFound:
                pass
            else:
                if sandbox._is_containerized_runtime():
                    network.disconnect(socket.gethostname(), force=True)
                network.remove()
        finally:
            client.close()


def test_native_resource_batches_overlap_and_serialize_conflicts(monkeypatch, tmp_path):
    with resource_provider(tmp_path) as url:
        info, state, events, trace, workspace = asyncio.run(run_native_parallel_resources(monkeypatch, tmp_path, url))
    assert info.attempt_outcome == "completed" and info.run_result.final_content == "PARALLEL_RESOURCES_DONE"
    assert state["model_calls"] == 6

    for names in (("skill-md", "skill-config"), ("left.txt:left", "right.txt:right"),
                  ("file-download-left", "file-download-right", "file-create")):
        assert max(trace.index((name, "start")) for name in names) < min(trace.index((name, "end")) for name in names)
    assert trace.index(("combined.txt:left", "end")) < trace.index(("combined.txt:right", "start"))
    assert trace.index(("file-create", "end")) < trace.index(("parent-python", "start"))
    assert trace.index(("parent-python", "end")) < trace.index(("file-delete", "start"))

    mcp_reads = [(label, event) for group, label, event in state["parallel_trace"] if group == "mcp-read"]
    assert mcp_reads[:2] == [("warmup", "start"), ("warmup", "end")]
    assert [event for _, event in mcp_reads[2:]] == ["start", "start", "end", "end"]
    assert {label for label, _ in mcp_reads[2:4]} == {"left", "right"}
    assert {label for label, _ in mcp_reads[4:]} == {"left", "right"}
    assert [pair for group, *pair in state["parallel_trace"] if group == "mcp-write"] == [
        [label, action] for label in ("first", "second") for action in ("start", "end")
    ]
    remote_events = [event for group, _, event in state["parallel_trace"] if group == "a2a"]
    assert remote_events == ["start", "start", "start", "end", "end", "end"]

    provider_results = {message["tool_call_id"]: message["content"] for body in state["requests"]
                        for message in body["messages"] if message["role"] == "tool"}
    assert "PARALLEL_SKILL_GUIDE" in provider_results["resources-1-0"]
    assert "PARALLEL_SKILL_CONFIG" in provider_results["resources-1-1"]
    assert "MCP_warmup" in provider_results["resources-1-2"]
    assert "file-download-left" in provider_results["resources-5-3"]
    assert "WRITE_BEFORE_READ" in provider_results["resources-5-4"]
    assert "PARENT_PYTHON" in provider_results["resources-5-5"]
    assert (workspace / "left.txt").read_text() == "file-download-left"
    assert (workspace / "right.txt").read_text() == "file-download-right"
    assert not (workspace / "new.txt").exists()
    results = [event for event in events if event["type"] == "tool_result"]
    assert {event["provider_call_id"] for event in results} == provider_results.keys()
    assert all(not event["is_error"] for event in results)
    _assert_native_parallel_output(info, events, tool_count=21)


@pytest.mark.parametrize(("shared_budget", "expected_peak"), [(False, 4), (True, 3)])
def test_same_endpoint_a2a_inspects_each_image_in_a_bounded_batch(monkeypatch, tmp_path, shared_budget, expected_peak):
    from web.server.message_stream import AssistantMessageProjection, finalize_buffered_unit_fragments
    from nexent.core.agents.output.stream_adapter import NexentOutputAdapter
    from management.services.conversation.history_projection import normalize_nexent_history, project_runtime_history

    with resource_provider(tmp_path) as url:
        info, state, output = asyncio.run(run_native_a2a_image_inspection(monkeypatch, url,
                                                                        shared_budget=shared_budget))
    assert info.attempt_outcome == "completed" and info.run_result.final_content == "QUALITY_BATCH_DONE"
    labels = ["a.png", "b.png", "bad.png", "d.png", "e.png", "d.png?signature=repeat", "shared"]
    assert sorted(label for label, _ in state["quality_requests"]) == sorted(labels)
    assert len({message_id for _, message_id in state["quality_requests"]}) == len(labels)
    trace = state["quality_trace"]
    active = set()
    peak = 0
    for label, action in trace:
        if action == "start":
            assert label not in active
            active.add(label)
            peak = max(peak, len(active))
            if label == "shared":
                assert active == {"shared"}
        else:
            assert action == "end"
            active.remove(label)
    assert peak == expected_peak and not active
    assert max(trace.index([label, "end"]) for label in labels[:5]) < trace.index([labels[5], "start"])
    assert trace.index(["d.png?signature=repeat", "end"]) < trace.index(["shared", "start"])

    expected = {
        0: "Quality: a.png 20x24 PASS", 1: "Quality: b.png 32x24 PASS", 3: "Quality: d.png 48x24 PASS",
        4: "Quality: e.png 12x24 TOO_SMALL", 5: "Quality: d.png?signature=repeat 48x24 PASS",
        6: "Quality: shared report updated",
    }
    results = {event["provider_call_id"]: event for event in output if event["type"] == "tool_result"}
    assert set(results) == {f"quality-{i}" for i in range(len(labels))}
    assert results["quality-2"]["is_error"] is True
    assert "partial-invalid-image" not in json.dumps(list(results.values()))
    for index, answer in expected.items():
        event = results[f"quality-{index}"]
        assert event["content"] == answer and not event["is_error"]

    adapter = NexentOutputAdapter()
    storage = AssistantMessageProjection(persist_units=True)
    live = []
    for event in output:
        live.extend(adapter.push(event))
        storage.project(json.dumps(event))
    live.extend(adapter.close("completed"))
    finalize_buffered_unit_fragments(storage.units)
    answer, units, invalid = project_runtime_history(info.run_result.final_content, storage.units)
    assert not invalid and answer == "QUALITY_BATCH_DONE"
    restored, status = normalize_nexent_history([{
        "type": unit["unit_type"], "content": unit["unit_content"], "unit_index": unit["unit_index"],
        "tool_call_id": unit["tool_call_id"], "invocation_id": unit["invocation_id"],
    } for unit in units], "completed")
    assert status == "completed"
    tasks = [f"Inspect image {url}/quality-inputs/{label}" if label != "shared"
             else "Continue editing the shared report" for label in labels]
    for stream in (live, restored):
        starts = {json.loads(event["content"])["task"]: event["invocation_id"] for event in stream
                  if event["type"] == "subagent_start"}
        ends = {event["invocation_id"]: json.loads(event["content"])["status"] for event in stream
                if event["type"] == "subagent_end"}
        answers = {event["invocation_id"]: event["content"] for event in stream
                   if event["type"] == "final_answer" and event.get("invocation_id")
                   and event.get("answer_phase") == "complete"}
        assert set(starts) == set(tasks) and set(starts.values()) == set(ends) and len(ends) == len(labels)
        failed_id = starts[tasks[2]]
        assert ends[failed_id] == "failed"
        assert all(event["invocation_id"] == failed_id and event.get("answer_phase") == "delta"
                   and event["answer_preview"] for event in stream if "partial-invalid-image" in str(event["content"]))
        assert answers == {starts[tasks[index]]: result for index, result in expected.items()}


@pytest.mark.parametrize("protocol", ["native", "text"])
def test_configured_deadlines_allow_delayed_a2a_completion(monkeypatch, protocol):
    monkeypatch.setenv("RUNTIME_AGENT_COLLABORATION_TIMEOUT_SECONDS", "1.5")
    monkeypatch.setenv("DEFAULT_TOOL_CALL_TIMEOUT", "2.5")
    info, state, events, _ = asyncio.run(run_collaboration(
        monkeypatch, child_core="a2a", protocol=protocol, remote_delay=0.2, use_deployment_timeouts=True,
    ))
    assert info.collaboration_timeout_seconds == 1.5
    assert info.tool_call_timeout_seconds == 2.5
    assert info.attempt_outcome == "completed"
    assert "CHILD_DONE" in str(events) and len(state["remote"]) == 1
    assert not state["effects"] and not state["parent_effects"]
