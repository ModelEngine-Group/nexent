# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Native Runner streaming and shutdown preserve per-run ownership on every exit."""

import asyncio
import json
from concurrent.futures import Future
from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, Mock

import pytest
from nexent.core.agents.contracts.config import AgentConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.jiuwen import a2a
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.concurrency import RunCancellationScope
from nexent.core.concurrency.cancellation import RunTerminated
from nexent.core.utils.observer import MessageObserver, ProcessType
from openjiuwen.core.foundation.tool import ToolCard


@pytest.fixture
def adapter():
    info = AgentRunInfo(query="Latest request", model_config_list=[],
        agent_config=AgentConfig(name="fixture", description="Fixture", model_name="model", tools=[],
        pre_run_tool_events=[{"type": "tool", "content": "prepared"}]), observer=MessageObserver(),
        stop_event=Event(), mcp_close_timeout_seconds=2)
    instance = JiuwenAdapter(info)
    instance.scope = RunCancellationScope(info.stop_event)
    instance.query = "Latest request"
    instance.manager = Mock()
    instance.native_agent = SimpleNamespace(ability_manager=Mock())
    instance.native_agent.ability_manager.list.return_value = [
        ToolCard(id="owned-tool", name="owned-tool", description="Owned fixture tool"),
    ]
    return instance


def test_python_ability_is_bound_without_allocating_and_leases_one_executor_at_use(adapter, mocker):
    executor = Mock()
    executor_output = SimpleNamespace(output="isolated", logs="", is_final_answer=False)
    adapter.resources = SimpleNamespace(agent=SimpleNamespace(python_executor=None))
    adapter.resource_bridge = SimpleNamespace(bindings=Mock(return_value={"trusted": object()}))

    def allocate(_config):
        adapter.resources.agent.python_executor = executor
        return executor

    build = mocker.patch.object(adapter, "_allocate_python_executor", side_effect=allocate)
    execute_code = mocker.patch(
        "nexent.core.agents.sandbox.execution._execute_with_tool_context", return_value=executor_output,
    )
    handler = mocker.patch.object(adapter, "_business_handler", return_value=Mock())
    adapter._bind_text_executor()
    build.assert_not_called()
    run_code = handler.call_args.args[1]

    assert json.loads(run_code("answer = 42"))["output"] == "isolated"
    assert json.loads(run_code("answer"))["output"] == "isolated"
    build.assert_called_once()
    assert execute_code.call_args_list == [
        mocker.call(executor, "answer = 42", trace_execution=True),
        mocker.call(executor, "answer", trace_execution=True),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["success", "stream_error", "mcp_error", "cancelled", "stop_event", "release_error"])
async def test_stream_exit_always_closes_stream_session_and_owned_tools(adapter, mocker, ending):
    from openjiuwen.core.runner import Runner

    closed, observed = [], []
    error = RuntimeError("controlled failure")
    adapter.events.emit = lambda event: observed.append(event)
    adapter.events.final_answer = "Completed"
    adapter.mcp = SimpleNamespace(terminal_error=None)
    tokens = []
    original_register = adapter.scope.register_closer

    def register(callback):
        token = original_register(callback)
        tokens.append(token)
        return token

    registered = mocker.patch.object(adapter.scope, "register_closer", side_effect=register)
    unregistered = mocker.patch.object(adapter.scope, "unregister_closer", wraps=adapter.scope.unregister_closer)
    before = set(asyncio.all_tasks())

    async def stream(*args, **kwargs):
        try:
            if ending == "stream_error":
                raise error
            if ending == "mcp_error":
                adapter.mcp.terminal_error = error
            if ending == "cancelled":
                adapter.scope.cancel()
            if ending == "stop_event":
                adapter.run_info.stop_event.set()
                await asyncio.sleep(.2)
            if ending == "release_error":
                adapter._tool_result_rail_enabled = True
                with adapter._observe_tool("owned-tool", {}, provider_call_id="provider-failure"):
                    adapter._resource_result('{"error": "Tool output before session release"}')
            yield {"type": "answer", "content": "Completed"}
        finally:
            closed.append(True)

    streaming = mocker.patch.object(Runner, "run_agent_streaming", side_effect=stream)
    release = mocker.patch.object(Runner, "release", new=AsyncMock(side_effect=error if ending == "release_error" else None))
    remove = mocker.patch.object(Runner.resource_mgr, "remove_tool")
    if ending == "success":
        assert await adapter._run_async() == "Completed"
        assert len(observed) == 1
    elif ending in {"cancelled", "stop_event"}:
        with pytest.raises(asyncio.CancelledError):
            await adapter._run_async()
    else:
        with pytest.raises(RuntimeError, match="controlled failure"):
            await adapter._run_async()
    assert closed == [True]
    release.assert_awaited_once_with(adapter.session_id)
    remove.assert_called_once_with("owned-tool")
    assert registered.call_count == 1
    unregistered.assert_called_once_with(tokens[0])
    streaming.assert_called_once_with(adapter.native_agent,
        {"query": "Latest request", "conversation_id": adapter.session_id}, session=adapter.session_id)
    assert {task for task in asyncio.all_tasks() - before if not task.done()} == set()
    queued = [json.loads(event) for event in adapter.run_info.observer.message_query]
    assert queued[0]["type"] == ProcessType.AGENT_NEW_RUN.value
    assert queued[1]["type"] == ProcessType.OTHER.value
    if ending == "release_error":
        result, = [event for event in queued if event["type"] == ProcessType.TOOL_RESULT.value]
        assert result["provider_call_id"] == "provider-failure"
        assert result["is_error"] is True
        assert json.loads(result["result"]) == {"error": "Tool output before session release"}
        assert not adapter._pending_tool_results


@pytest.mark.parametrize("state,expected", [("completed", "completed"), ("failed", "failed"),
                                          ("stopped", "stopped"), ("waiting", "completed")])
def test_close_releases_only_owned_pending_executions_and_is_idempotent(adapter, mocker, state, expected):
    from openjiuwen.core.runner import Runner

    adapter.context_bridge = Mock()
    adapter.mcp, adapter.resources = Mock(), Mock()
    pending, done = Future(), Future()
    done.set_result("finished")
    adapter._tool_executions = [SimpleNamespace(execution_id="pending", future=pending),
                                SimpleNamespace(execution_id="done", future=done)]
    adapter._run_completed = state == "completed"
    adapter.events.waiting_for_input = state == "waiting"
    if state == "stopped":
        adapter.run_info.stop_event.set()
    finish = mocker.patch.object(adapter.events, "finish", return_value="public-result")
    mocker.patch.object(Runner.resource_mgr, "get_tool", return_value=object())
    remove = mocker.patch.object(Runner.resource_mgr, "remove_tool")
    adapter.close()
    adapter.close()
    finish.assert_called_once_with(expected)
    assert adapter.run_info.run_result == "public-result"
    adapter.context_bridge.close.assert_called_once()
    adapter.mcp.close.assert_called_once()
    adapter.resources.close.assert_called_once()
    remove.assert_called_once_with("owned-tool")
    adapter.manager.cancel.assert_called_once_with("pending", reason="Jiuwen tool cleanup",
        wait_timeout=2, mark_stuck_on_timeout=True)
    assert not pending.cancelled() and done.result() == "finished"


def test_mcp_close_failure_still_closes_resources_and_reports_failure(adapter, mocker):
    from openjiuwen.core.runner import Runner

    adapter._run_completed = True
    adapter.mcp = Mock()
    adapter.mcp.close.side_effect = RuntimeError("close failed")
    adapter.resources = Mock()
    mocker.patch.object(Runner.resource_mgr, "get_tool", return_value=None)
    finish = mocker.patch.object(adapter.events, "finish", return_value="failed-result")
    with pytest.raises(RuntimeError, match="close failed"):
        adapter.close()
    adapter.resources.close.assert_called_once()
    finish.assert_called_once_with("failed")
    assert adapter.run_info.run_result == "failed-result"


@pytest.mark.asyncio
@pytest.mark.parametrize("parallel", [False, True])
@pytest.mark.parametrize("outcome,status,category", [
    ("answer", "completed", None),
    ("cancelled", "stopped", None),
    ("timeout", "failed", "a2a_timeout"),
    ("expired", "failed", "a2a_timeout"),
    ("error", "failed", "a2a_execution_error"),
])
async def test_remote_delegate_emits_public_terminal_and_uses_owned_settings(adapter, mocker, caplog,
                                                                     outcome, status, category, parallel):
    external = SimpleNamespace(name="External", timeout=9, agent_id="remote-id", to_a2a_agent_info=Mock())
    info = adapter.run_info
    info.runtime_metadata = {"trace": "parent-id"}
    info.user_context = {"user_id": "authorized"}
    adapter.manager = Mock()
    slots = asyncio.Semaphore(4)
    mocker.patch("nexent.core.agents.cores.jiuwen.collaboration.current_a2a_batch_slots", return_value=slots)
    clock = mocker.patch("nexent.core.agents.cores.jiuwen.adapter.time")
    clock.monotonic.return_value = 100
    mocker.patch.object(adapter, "_collaboration_deadline", return_value=99 if outcome == "expired" else 103)

    async def invoke_observed(forward, *, task):
        return await forward(task)

    tool = SimpleNamespace(name="remote_lookup", invoke_async=AsyncMock(side_effect=invoke_observed))
    error = {
        "cancelled": asyncio.CancelledError(), "timeout": TimeoutError("private response"),
        "error": RuntimeError("private response"),
    }.get(outcome)
    native = mocker.patch.object(a2a, "invoke_native_a2a", side_effect=error,
                                 return_value="<final_answer>Public reply</final_answer>")
    invoke = adapter._remote_handler(tool, external, parallel=parallel)
    if outcome == "answer":
        assert await invoke("search") == "Public reply"
    elif outcome == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await invoke("search")
    elif category == "a2a_timeout":
        with pytest.raises(TimeoutError, match="^A2A request timed out$"):
            await invoke("search")
    else:
        with pytest.raises(RuntimeError, match="^A2A request failed$"):
            await invoke("search")

    tool.invoke_async.assert_awaited_once()
    assert tool.invoke_async.await_args.kwargs == {"task": "search"}
    if outcome == "expired":
        native.assert_not_awaited()
        external.to_a2a_agent_info.assert_not_called()
    else:
        native.assert_awaited_once_with(
            external.to_a2a_agent_info.return_value, "search", scope=adapter.scope,
            runtime_metadata=info.runtime_metadata, user_context=info.user_context,
            timeout=3, close_timeout=info.mcp_close_timeout_seconds, batch_slots=slots if parallel else None,
            manager=adapter.manager if parallel else None, on_preview=ANY,
        )
    events = [json.loads(item) for item in info.observer.message_query]
    terminal, = [event for event in events if event["type"] == ProcessType.RUN_TERMINAL.value]
    assert terminal["status"] == status
    assert terminal["final_content"] == ("Public reply" if outcome == "answer" else "")
    assert (terminal["error"]["category"] if terminal.get("error") else None) == category
    assert "private response" not in json.dumps(events) and "private response" not in caplog.text


@pytest.mark.asyncio
async def test_remote_delegate_publishes_preview_without_a_second_body(adapter, mocker):
    external = SimpleNamespace(name="External", timeout=9, agent_id="remote-id", to_a2a_agent_info=Mock())
    observer = adapter.run_info.observer
    mocker.patch.object(adapter, "_collaboration_deadline", return_value=float("inf"))

    async def remote(*args, on_preview, **kwargs):
        on_preview("First ")
        on_preview("First second")
        events = [json.loads(item) for item in observer.message_query]
        assert [e["content"] for e in events if e["type"] == "final_answer"] == ["First ", "second"]
        assert not any(e["type"] == "run_terminal" for e in events)
        return "First second"

    async def invoke_observed(forward, *, task):
        return await forward(task)

    mocker.patch.object(a2a, "invoke_native_a2a", side_effect=remote)
    tool = SimpleNamespace(name="remote_lookup", invoke_async=AsyncMock(side_effect=invoke_observed))
    observer.add_subagent_start("remote-id", "External", invocation_id="child")
    try:
        assert await adapter._remote_handler(tool, external)("search") == "First second"
    finally:
        observer.add_subagent_end("remote-id", "External", invocation_id="child")

    events = [json.loads(item) for item in observer.message_query if '"sequence"' in item]
    assert [e["type"] for e in events] == ["final_answer", "final_answer", "run_terminal"]
    assert all(e["invocation_id"] == "child" for e in events)
    assert all(e["answer_phase"] == "delta" and e["answer_preview"] for e in events[:2])
    assert events[-1]["final_content"] == "First second"


@pytest.mark.parametrize("mode,completed,stopped,stuck", [
    ("read_only", True, False, False), ("sandbox", True, False, False),
    ("sandbox", False, False, False), ("sandbox", True, True, False), ("sandbox", False, False, True),
])
def test_parallel_child_cleanup_leaves_shared_outputs_to_parent(adapter, mode, completed, stopped, stuck):
    adapter.run_info.parallel_child_mode = mode
    adapter._run_completed = completed
    adapter.native_agent.ability_manager.list.return_value = []
    adapter.resources = Mock()
    parent = SimpleNamespace(_retain_workspace=False)
    adapter.run_info._parallel_workspace_parent = parent
    adapter._tool_executions = [SimpleNamespace(execution_id="owned", future=Future())]
    adapter.manager.cancel.return_value.stuck = stuck
    if stopped:
        adapter.scope.cancel()
    if stuck:
        with pytest.raises(RuntimeError, match="retaining its owned resources"):
            adapter._close_resources()
        adapter.resources.close.assert_not_called()
        assert parent._retain_workspace
    else:
        adapter._close_resources()
        adapter.resources.close.assert_called_once_with(publish_outputs=False)
        assert not parent._retain_workspace
    assert adapter.manager.cancel.call_args.args == ("owned",)


@pytest.mark.parametrize("operation,message", [
    ("workspace", "Workspace still has an active operation"),
    ("skill", "Sandbox still has an active operation"),
])
def test_shutdown_retains_owned_resources_when_parallel_operation_cannot_stop(adapter, operation, message):
    adapter.native_agent.ability_manager.list.return_value = []
    adapter.resources = Mock()
    execution = SimpleNamespace(execution_id="still-running", future=Future())
    adapter._tool_executions = [execution]
    if operation == "workspace":
        adapter._interrupted_workspace_executions.add(execution.execution_id)
    else:
        adapter._shared_workspace_executions.add(execution.execution_id)
    adapter.manager.cancel.return_value.stuck = True

    with pytest.raises(RuntimeError, match=message):
        adapter._close_resources()

    assert adapter.manager.cancel.call_args.args == (execution.execution_id,)
    assert adapter.manager.cancel.call_args.kwargs["mark_stuck_on_timeout"] is True
    adapter.resources.close.assert_not_called()
    assert adapter.run_info._retain_workspace


@pytest.mark.parametrize("ending", ["answer", "missing_terminal", "boundary", "cancel", "cancel_at_boundary"])
def test_run_converts_terminal_and_cancellation_outcomes_without_fabricated_answers(adapter, mocker, ending):
    loop = Mock()
    mocker.patch("nexent.core.agents.cores.jiuwen.execution_loop.get_execution_loop", return_value=loop)
    loop.run.return_value = "Answer"
    adapter.events.final_answer = "Answer" if ending == "answer" else None
    if ending in {"boundary", "cancel_at_boundary"}:
        adapter.run_info.observer.boundary_reached = True
    if ending in {"cancel", "cancel_at_boundary"}:
        loop.run.side_effect = asyncio.CancelledError
    if ending == "missing_terminal":
        with pytest.raises(RuntimeError, match="without a terminal answer"):
            adapter.run()
        assert adapter.events.last_error is not None and not adapter._run_completed
    elif ending == "cancel":
        with pytest.raises(RunTerminated):
            adapter.run()
        assert not adapter._run_completed
    else:
        assert adapter.run() == ("Answer" if ending == "answer" else "")
        assert adapter._run_completed
        assert adapter.events.waiting_for_input is (ending != "answer")
    loop.run.assert_called_once_with(adapter._run_async, cancel=adapter.scope.cancel)


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["deadline", "caller_cancel", "tool_timeout", "already_cancelled"])
async def test_business_call_cancels_only_its_managed_execution_and_preserves_timeout_origin(adapter, ending):
    import time

    future = Future()
    execution = SimpleNamespace(execution_id="owned", future=future)
    adapter.manager.submit.return_value = execution
    adapter.run_info.collaboration_timeout_seconds = 1
    adapter.run_info.model_deadline = time.monotonic() - 1 if ending == "deadline" else None
    adapter._observe_tool = Mock(return_value=nullcontext())
    forward = Mock()
    lane = "model-tool-io" if ending == "tool_timeout" else "control-io"
    if ending == "tool_timeout":
        future.set_exception(TimeoutError("tool deadline"))
    if ending == "already_cancelled":
        adapter.scope.cancel()
    handler = adapter._business_handler("child", forward, lane=lane)
    if ending == "caller_cancel":
        task = asyncio.create_task(handler(task="Work"))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    elif ending == "already_cancelled":
        with pytest.raises(asyncio.CancelledError):
            await handler(task="Work")
        adapter.manager.submit.assert_not_called()
    else:
        with pytest.raises(TimeoutError):
            await handler(task="Work")
    if ending in {"deadline", "caller_cancel"}:
        assert adapter.manager.cancel.call_args.args[0] == "owned"
        assert adapter.manager.cancel.call_args.kwargs["mark_stuck_on_timeout"] is False
        assert adapter.scope.cancelled is (ending == "deadline")
    else:
        adapter.manager.cancel.assert_not_called()
    forward.assert_not_called()
