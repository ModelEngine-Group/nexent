# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify the Runtime-owned producer for signed AgentOS resource snapshots."""

import asyncio
import json
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, sentinel

import pytest
from runtime.agentos.stop_monitor import PreparedRunStops
from fastapi import HTTPException, Request
from pydantic import ValidationError

from agentos.protocol import BODY_KEY, PRINCIPAL_KEY, AgentRunReference, PreparedAgentRun
from contracts.errors.exceptions import AgentRunConcurrencyExceededError
from agentos.runtime_metadata import MAX_RUNTIME_METADATA_BYTES
from agentos.identity import ServicePrincipal
from infrastructure.rdb.agent_execution import ActiveExecutionError
from nexent.core.concurrency import LanePolicy, ThreadCapacityExceeded, ThreadManager, ThreadQueueTimedOut
from runtime.agentos.prepared import run as prepared_run

ACTOR = ServicePrincipal("actor", "tenant")
RUN_ID = "a" * 32


@pytest.mark.parametrize("status,expected", [("completed", "failed"), ("stopped", "stopped")])
def test_pending_workspace_cannot_commit_success(monkeypatch, status, expected):
    identity = SimpleNamespace(run_id=RUN_ID)
    slot = SimpleNamespace(cleanup=Mock(return_value=False))
    finish = Mock(return_value=True)
    monkeypatch.setattr(prepared_run, "finish_execution", finish)
    assert prepared_run._commit_terminal(identity, status, slot) == (True, expected)
    finish.assert_called_once_with(identity, expected)
    slot.cleanup.assert_called_once_with()


def test_pending_skill_retains_staged_files_until_exit(monkeypatch):
    from runtime.agentos.prepared import evaluation as prepared_evaluation

    remove = Mock()
    monkeypatch.setattr(prepared_evaluation, "_remove_skill_files", remove)
    info = SimpleNamespace(thread_future=Future(), workspace_path="/run", _retain_workspace=False)
    prepared_evaluation.discard_prepared_workspace(info)
    info._retain_workspace = True
    info.thread_future.set_result(None)
    remove.assert_not_called()
    info._retain_workspace = False
    prepared_evaluation.discard_prepared_workspace(info)
    remove.assert_called_once_with("/run")


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.asyncio
async def test_summary_covered_original_reader_is_bound_to_signed_identity(monkeypatch, payload, runtime, native):
    result = {"schema_version": 1, "runtime_mode": "native_agent", "agent_core": "jiuwen",
              "type": "tool_result", "turn_id": "old-turn", "local_call_id": "local",
              "tool_call_id": "local", "provider_call_id": "provider", "invocation_id": None,
              "is_error": False, "result": "原始结果"}
    record = {"record_type": "tool_result" if native else "execution_result", "tool_call_id": "local",
              "invocation_id": None, "content": json.dumps(result if native else {"content": "原始结果"})}
    load = Mock(return_value=record)
    monkeypatch.setattr(prepared_run, "load_execution_result_record", load)

    async def runner(info, **kwargs):
        history = info.observer.execution_history
        history.authorize_persisted_reads("runtime-owner")
        assert json.loads(history.read("runtime-owner", "message:10/unit-index:3", 0, 2))["text"] == "原始"
        load.assert_called_once_with("actor", "tenant", 42, 10, 3)
        with pytest.raises(PermissionError):
            history.read("foreign-owner", "message:10/unit-index:3")
        load.side_effect = PermissionError("foreign conversation or deleted result")
        with pytest.raises(PermissionError):
            history.read("runtime-owner", "message:99/unit-index:3")
        yield '{"type":"final_answer","content":"done"}'

    monkeypatch.setattr(prepared_run, "agent_run", runner)
    await prepared_run.start_prepared_run(payload, ACTOR)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)
    runtime.journal.return_value.repair_terminal.assert_called_once_with("completed")


def test_native_original_reader_rejects_unbound_forged_result(monkeypatch):
    monkeypatch.setattr(prepared_run, "load_execution_result_record", lambda *a: {
        "record_type": "tool_result", "content": json.dumps({"result": "forged"}),
        "tool_call_id": "unbound", "invocation_id": None,
    })
    with pytest.raises(ValueError, match="native execution result"):
        prepared_run._read_execution_result("actor", "tenant", 42, 10, 3)


@pytest.fixture
def payload():
    return PreparedAgentRun.model_validate({
        "mode": "nexent",
        "conversation_id": 42,
        "run_id": RUN_ID,
        "resource": {"agent_id": 7, "version_no": 3, "name": "test", "description": "", "prompt_templates": {}},
        "models": {"llm": {"model_id": 11, "alias": "llm", "revision": "revision-1"}},
        "input": {"query": "question"},
    })


@pytest.fixture
def runtime(monkeypatch):
    async def run_blocking(task, callback, *args, lane, owner, **kwargs):
        expected = "run-finalization" if task in {"agentos-prepared-finish", "agentos-prepared-reject"} else "control-io"
        assert (lane, owner) == (expected, "runtime")
        return callback(*args, **kwargs)

    monkeypatch.setattr(prepared_run, "run_blocking", run_blocking)
    monkeypatch.setattr(prepared_run, "runtime_state_service", SimpleNamespace(enabled=True))
    info = SimpleNamespace(
        attempt_outcome="completed", thread_future=None, workspace_path=None,
        agent_config=SimpleNamespace(pre_run_tool_events=[]), observer=SimpleNamespace(),
    )
    io = SimpleNamespace(
        begin=Mock(), track=Mock(), journal=Mock(return_value=AsyncMock()), finish=Mock(return_value=True), mark=Mock(return_value=True),
        prepare=AsyncMock(return_value=info), stop=Mock(return_value=False), release=Mock(), registry=Mock(),
        tasks=set(), info=info,
    )
    for name, value in {
        "begin_execution": io.begin, "track_execution": io.track, "AsyncRunJournal": io.journal,
        "finish_execution": io.finish, "mark_running": io.mark, "load_prepared_run": io.prepare,
        "release_prepared_run": io.release, "agent_run_manager": io.registry,
        "agent_stream_producer_tasks": io.tasks,
    }.items():
        monkeypatch.setattr(prepared_run, name, value)

    async def read_leases(batch):
        return {run: 60 for run in batch if not io.stop(run)}

    monkeypatch.setattr(prepared_run, "prepared_run_stops", PreparedRunStops(read_leases, interval=0.001))
    return io


@pytest.fixture
async def worker_start(mocker):
    manager = ThreadManager("prepared-test", {"agent-run": LanePolicy("agent-run", 1, 0)})
    manager.start()
    mocker.patch.object(prepared_run, "runtime_thread_manager", manager)
    started = mocker.patch.object(manager, "wait_until_started", wraps=manager.wait_until_started)
    try:
        yield started
    finally:
        await manager.shutdown(timeout=2)


@pytest.mark.asyncio
@pytest.mark.parametrize("succeeds", [True, False])
async def test_run_releases_workbench_capture_after_materialization(monkeypatch, payload, runtime, succeeds):
    slot = prepared_run._AdmissionSlot("token", workbench_skills=(sentinel.skill_capture,))
    identity = SimpleNamespace(conversation_id=payload.conversation_id, run_id=payload.run_id)
    journal = Mock()

    async def load(snapshot, actor, materialize, **_options):
        assert snapshot is payload and actor == ACTOR
        assert materialize.func is prepared_run.prepare_run_snapshot
        assert materialize.keywords == {"workbench_skills": (sentinel.skill_capture,)}
        if not succeeds:
            raise HTTPException(409, detail={"code": "AGENTOS_SKILL_REVISION_MISMATCH"})
        return runtime.info

    async def run(info, _payload, _actor, _identity, _journal, admitted_slot, _metadata):
        assert info is runtime.info and admitted_slot is slot
        assert admitted_slot.workbench_skills == ()
        return "completed"

    monkeypatch.setattr(prepared_run, "load_prepared_run", load)
    monkeypatch.setattr(prepared_run, "_run_loaded_snapshot", run)
    monkeypatch.setattr(prepared_run, "record_preparation_failure", AsyncMock())
    if succeeds:
        assert await prepared_run._run_snapshot(payload, ACTOR, identity, journal, slot) == "completed"
    else:
        with pytest.raises(HTTPException, match="AGENTOS_SKILL_REVISION_MISMATCH"):
            await prepared_run._run_snapshot(payload, ACTOR, identity, journal, slot)
    assert slot.workbench_skills == ()


@pytest.mark.asyncio
@pytest.mark.parametrize(("version", "scope"), [(None, "agent:7"), (4, "workbench_main")])
async def test_fixed_replicas_apply_tenant_quota_before_publishing(
    monkeypatch, payload, runtime, worker_start, version, scope,
):
    monkeypatch.setattr(prepared_run, "NEXENT_RECOVERY_MODE", "fixed_replicas")
    ownership = Mock()
    monkeypatch.setattr(prepared_run, "reserve_agentos_sandbox", AsyncMock(return_value=ownership))

    def over_quota(_identity, **_kwargs):
        execution, = worker_start.await_args.args
        assert execution.started_event.is_set() and not execution.future.done()
        assert execution.spec.run_id == RUN_ID
        raise AgentRunConcurrencyExceededError

    async def release_after_worker(_ownership, worker):
        await asyncio.wait_for(asyncio.wrap_future(worker), timeout=2)

    release = AsyncMock(side_effect=release_after_worker)
    monkeypatch.setattr(prepared_run, "release_agentos_sandbox", release)
    runtime.begin.side_effect = over_quota
    with pytest.raises(AgentRunConcurrencyExceededError):
        await prepared_run.start_prepared_run(payload.model_copy(update={"workbench_config_version": version}), ACTOR)

    assert runtime.begin.call_args.args[0].tenant_id == ACTOR.tenant_id
    assert runtime.begin.call_args.kwargs == {
        "agent_scope": scope, "agent_limit": prepared_run.RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS,
    }
    runtime.journal.assert_not_called()
    runtime.prepare.assert_not_awaited()
    execution, = worker_start.await_args.args
    release.assert_awaited_once_with(ownership, execution.future)
    assert execution.future.done()
    runtime.registry.release_agent_capacity.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("error,code,message,retry_after", [
    (ThreadCapacityExceeded("agent-run", capacity=1, queued=0), "THREAD_POOL_CAPACITY_FULL", "The thread pool is at capacity.", "1"),
    (ThreadQueueTimedOut("agent-run", timeout_seconds=2.5), "THREAD_POOL_QUEUE_TIMEOUT", "Thread pool queue wait timed out.", "3"),
])
async def test_prepared_worker_capacity_errors_are_retryable(monkeypatch, payload, error, code, message, retry_after):
    start = AsyncMock(side_effect=error)
    monkeypatch.setattr(prepared_run, "start_prepared_run", start)
    route, = prepared_run.create_prepared_run_router().routes
    request = Request({"type": "http", PRINCIPAL_KEY: ACTOR, BODY_KEY: payload.model_dump_json().encode()})

    response = await route.endpoint(request)

    start.assert_awaited_once_with(payload, ACTOR)
    assert response.status_code == 429
    assert response.headers["Retry-After"] == retry_after
    assert json.loads(response.body) == {
        "code": code, "message": message, "retryable": True,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "status"), [(PermissionError, 404), (ActiveExecutionError, 409)])
async def test_rejected_admission_never_creates_journal_or_starts_runtime(payload, runtime, error, status):
    runtime.begin.side_effect = error
    with pytest.raises(HTTPException) as result:
        await prepared_run.start_prepared_run(payload, ACTOR)
    assert result.value.status_code == status
    runtime.journal.return_value.start.assert_not_called()
    runtime.prepare.assert_not_awaited()
    assert not runtime.tasks


@pytest.mark.asyncio
async def test_log_failure_releases_admission(payload, runtime):
    runtime.journal.return_value.start.side_effect = RuntimeError("store unavailable")
    with pytest.raises(HTTPException) as result:
        await prepared_run.start_prepared_run(payload, ACTOR)
    assert result.value.status_code == 503
    assert runtime.finish.call_args.args[1] == "failed"
    assert not runtime.tasks


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("workbench_version", "recovery_mode"),
    [(None, "startup"), (4, "startup"), (None, "fixed_replicas")],
)
async def test_run_journals_events_and_finishes_under_exact_identity(
    monkeypatch, payload, runtime, worker_start, workbench_version, recovery_mode,
):
    payload = payload.model_copy(update={"workbench_config_version": workbench_version})
    monkeypatch.setattr(prepared_run, "NEXENT_RECOVERY_MODE", recovery_mode)

    async def runner(info, **kwargs):
        assert info is runtime.info
        if recovery_mode == "fixed_replicas":
            execution, = worker_start.await_args.args
            assert kwargs["execution"] is execution
            assert not kwargs["deferred_run"].is_bound
        yield '{"type":"thought","content":"step"}'
        yield '{"type":"final_answer","content":"answer"}'

    monkeypatch.setattr(prepared_run, "agent_run", runner)
    response = await prepared_run.start_prepared_run(payload, ACTOR)
    assert response == AgentRunReference(conversation_id=42, run_id=RUN_ID)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)
    runtime.journal.assert_called_once_with("tenant", "actor", 42, RUN_ID, retain_for_projection=True)
    journal = runtime.journal.return_value
    first, second, statistics = [item.args for item in journal.append.call_args_list]
    assert [first, second] == [
        (1, 'event: agentos_observer\ndata: {"type":"thought","content":"step"}\n\n'),
        (2, 'event: agentos_observer\ndata: {"type":"final_answer","content":"answer"}\n\n'),
    ]
    assert statistics[0] == 3
    event = json.loads(statistics[1].split("\ndata: ", 1)[1])
    assert event["type"] == "turn_metrics_pending"
    assert event["content"]["run_id"] == RUN_ID
    journal.repair_terminal.assert_called_once_with("completed")
    identity = runtime.begin.call_args.args[0]
    runtime.mark.assert_called_once_with(identity, {
        "agent_id": 7, "agent_version_no": 3, "model_id": 11, "model_revision": "revision-1",
        **({"workbench_config_version": workbench_version} if workbench_version is not None else {}),
    })
    runtime.finish.assert_called_once_with(identity, "completed")
    runtime.release.assert_called_once_with(runtime.info, 42, "actor", "completed")
    if recovery_mode == "fixed_replicas":
        assert worker_start.await_args.args[0].future.done()
        assert runtime.prepare.await_args.kwargs == {"settle_on_cancel": True}


# Captured first model response from PW-TASK-01 (conversation 3305), with the test marker normalized.
_RECORDED_NO_TOOL_REPLY = """<final_answer>当前会话中没有可用的定时任务调度工具（仅提供文件下载/上传、并行执行、执行输出读取与记忆存储能力），因此我无法为你建立「每 60 分钟」的周期性提醒，也无法在后台按小时主动推送 `TASK-REGRESSION`。

可选的做法：
1. 如果平台侧已开放定时任务能力，请在支持该能力的入口提交："每60分钟告诉我 TASK-REGRESSION"。
2. 你也可以现在把 `TASK-REGRESSION` 对应的具体内容（任务说明、检查项、数据源等）告诉我，我可以即时为你处理，并在本次会话内按需重复输出。

补充：本轮并没有实际的定时任务被创建。若你希望我改为一次性输出该任务标识，或需要我说明如何在你的环境里配置每小时提醒，告诉我即可。</final_answer>"""


@pytest.mark.asyncio
async def test_automation_entry_does_not_end_with_recorded_no_tool_reply(monkeypatch, payload, runtime):
    data = payload.model_dump()
    data["automation_proposal_only"] = True
    data["resource"]["tools"] = [{"tool_id": "create_scheduled_task_proposal", "version": "1"}]
    data["input"]["query"] = "每60分钟告诉我 TASK-REGRESSION"
    dedicated_payload = PreparedAgentRun.model_validate(data)

    async def chat_runner(_info, **_kwargs):
        yield json.dumps({"type": "final_answer", "content": _RECORDED_NO_TOOL_REPLY})

    monkeypatch.setattr(prepared_run, "agent_run", chat_runner)
    proposal = {"proposal_id": 73, "status": "PENDING", "task_id": None}
    request_proposal = AsyncMock(return_value={
        "status": "proposal_ready", "proposal": proposal, "user_message": "Review and confirm.",
    })
    monkeypatch.setattr(prepared_run, "request_automation_proposal", request_proposal, raising=False)

    for request, expected in [
        (payload, [{"type": "final_answer", "content": _RECORDED_NO_TOOL_REPLY}]),
        (dedicated_payload, [
            {"type": "automation_proposal", "content": json.dumps(proposal, ensure_ascii=False)},
            {"type": "final_answer", "content": "Review and confirm."},
        ]),
    ]:
        journal = runtime.journal.return_value
        journal.reset_mock()
        await prepared_run.start_prepared_run(request, ACTOR)
        await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)
        entries = [json.loads(call.args[1].split("\ndata: ", 1)[1]) for call in journal.append.call_args_list]
        if not request.automation_proposal_only:
            assert entries.pop()["type"] == "turn_metrics_pending"
        assert entries == expected
        journal.repair_terminal.assert_called_once_with("completed")
    request_proposal.assert_awaited_once_with(AgentRunReference(conversation_id=42, run_id=RUN_ID), ACTOR)


@pytest.mark.asyncio
async def test_automation_confirmation_journals_the_committed_task_receipt(monkeypatch, payload, runtime):
    data = payload.model_dump()
    data["resource"]["tools"] = [{"tool_id": "create_scheduled_task_proposal", "version": "1"}]
    request = PreparedAgentRun.model_validate({**data, "automation_proposal_only": True})
    receipt = {"proposal_id": 73, "task_id": 81}
    monkeypatch.setattr(prepared_run, "request_automation_proposal", AsyncMock(return_value={
        "status": "task_confirmed", "confirmation": receipt, "user_message": "Scheduled task created. Task ID 81.",
    }))

    await prepared_run.start_prepared_run(request, ACTOR)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)

    journal = runtime.journal.return_value
    entries = [json.loads(call.args[1].split("\ndata: ", 1)[1]) for call in journal.append.call_args_list]
    assert entries == [
        {"type": "automation_confirmation", "content": json.dumps(receipt)},
        {"type": "final_answer", "content": "Scheduled task created. Task ID 81."},
    ]
    journal.repair_terminal.assert_called_once_with("completed")


@pytest.mark.asyncio
@pytest.mark.parametrize(("result", "language", "final", "terminal"), [
    ({"status": "needs_clarification", "user_message": "Which interval?"}, "en", "Which interval?", "completed"),
    ({"status": "not_automation", "user_message": "Specify the schedule."}, "en", "Specify the schedule.", "completed"),
    ({"status": "error", "user_message": "Provider failed. Try again."}, "en", "Provider failed. Try again.", "failed"),
    ({"status": "proposal_ready", "user_message": "Incomplete result"}, "zh",
     "暂时无法处理定时任务请求，请稍后重试。", "failed"),
    ({"status": "proposal_ready", "proposal": {}, "user_message": "Missing proposal ID"}, "zh",
     "暂时无法处理定时任务请求，请稍后重试。", "failed"),
    ({"status": "proposal_ready", "proposal": {"proposal_id": 73}}, "en",
     "The scheduled-task request could not be processed. Try again shortly.", "failed"),
    ({"status": "proposal_ready", "proposal": {"proposal_id": 73}, "user_message": ""}, "en",
     "The scheduled-task request could not be processed. Try again shortly.", "failed"),
    ({"status": "task_confirmed", "confirmation": {"proposal_id": 73}, "user_message": "Created"}, "en",
     "The scheduled-task request could not be processed. Try again shortly.", "failed"),
    (None, "zh", "暂时无法处理定时任务请求，请稍后重试。", "failed"),
])
async def test_automation_entry_reports_clarification_or_retry_without_card(
    monkeypatch, payload, runtime, result, language, final, terminal,
):
    call = AsyncMock(return_value=result) if result else AsyncMock(side_effect=RuntimeError("unavailable"))
    monkeypatch.setattr(prepared_run, "request_automation_proposal", call)
    data = payload.model_dump()
    data["resource"]["tools"] = [{"tool_id": "create_scheduled_task_proposal", "version": "1"}]
    request = PreparedAgentRun.model_validate({**data, "automation_proposal_only": True, "language": language})

    await prepared_run.start_prepared_run(request, ACTOR)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)

    journal = runtime.journal.return_value
    journal.append.assert_called_once()
    event = json.loads(journal.append.call_args.args[1].split("\ndata: ", 1)[1])
    assert event == {"type": "final_answer", "content": final}
    journal.repair_terminal.assert_called_once_with(terminal)


@pytest.mark.asyncio
async def test_scoped_stop_cancels_detached_worker(monkeypatch, payload, runtime):
    running = asyncio.Event()
    closed = asyncio.Event()

    async def runner(_info, **_kwargs):
        try:
            running.set()
            await asyncio.Future()
            yield
        finally:
            closed.set()

    monkeypatch.setattr(prepared_run, "agent_run", runner)
    await prepared_run.start_prepared_run(payload, ACTOR)
    await asyncio.wait_for(running.wait(), timeout=2)
    runtime.stop.return_value = True
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)
    assert closed.is_set()
    runtime.finish.assert_called_once_with(runtime.begin.call_args.args[0], "stopped")
    runtime.journal.return_value.repair_terminal.assert_called_once_with("stopped")
    runtime.release.assert_called_once_with(runtime.info, 42, "actor", "stopped")


@pytest.mark.asyncio
@pytest.mark.parametrize(("owned", "terminal_written"), [(False, True), (True, True), (True, False)])
async def test_prepared_execution_retains_occupancy_until_worker_cleanup(
    monkeypatch, payload, runtime, owned, terminal_written,
):
    running = asyncio.Event()
    detached = asyncio.Event()
    worker = Future()
    assert worker.set_running_or_notify_cancel()
    runtime.info.thread_future = worker
    ownership = SimpleNamespace(coordinator=Mock()) if owned else None
    reserve = AsyncMock(return_value=ownership)

    def finish(identity, status):
        runtime.release.assert_called_once_with(runtime.info, 42, "actor", status)
        assert worker.done()
        return terminal_written

    async def release_ownership(_ownership, _worker):
        runtime.journal.return_value.repair_terminal.assert_called_once_with("stopped")

    runtime.finish.side_effect = finish
    release = AsyncMock(side_effect=release_ownership)
    monkeypatch.setattr(prepared_run, "reserve_agentos_sandbox", reserve)
    monkeypatch.setattr(prepared_run, "release_agentos_sandbox", release)

    async def runner(_info, **_kwargs):
        try:
            running.set()
            await asyncio.Future()
            yield
        finally:
            detached.set()

    monkeypatch.setattr(prepared_run, "agent_run", runner)
    await prepared_run.start_prepared_run(payload, ACTOR)
    producer, = runtime.tasks
    try:
        await asyncio.wait_for(running.wait(), timeout=2)
        if owned:
            reserve.await_args.kwargs["cancel"]()
        else:
            runtime.stop.return_value = True
        await asyncio.wait_for(detached.wait(), timeout=2)
        await asyncio.sleep(0)
        runtime.finish.assert_not_called()
        runtime.release.assert_not_called()
        release.assert_not_awaited()
    finally:
        worker.set_result(None)
        await asyncio.wait_for(producer, timeout=2)

    runtime.release.assert_called_once_with(runtime.info, 42, "actor", "stopped")
    runtime.finish.assert_called_once_with(runtime.begin.call_args.args[0], "stopped")
    if owned and terminal_written:
        release.assert_awaited_once_with(ownership, worker)
        ownership.coordinator.signal_lost.assert_not_called()
    else:
        release.assert_not_awaited()
        if owned:
            ownership.coordinator.signal_lost.assert_called_once_with()
            runtime.journal.return_value.repair_terminal.assert_not_called()


@pytest.mark.asyncio
async def test_outdated_producer_cannot_write_terminal(monkeypatch, payload, runtime):
    async def runner(_info, **_kwargs):
        yield '{"type":"final_answer","content":"answer"}'

    runtime.finish.return_value = False
    monkeypatch.setattr(prepared_run, "agent_run", runner)
    await prepared_run.start_prepared_run(payload, ACTOR)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)
    runtime.journal.return_value.repair_terminal.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("error,code", [
    (ThreadCapacityExceeded("control-io", 48, 32), "THREAD_POOL_CAPACITY_FULL"),
    (ThreadQueueTimedOut("agent-run", 30), "THREAD_POOL_QUEUE_TIMEOUT"),
])
async def test_producer_persists_capacity_error_when_mark_running_is_rejected(monkeypatch, payload, runtime, error, code):
    async def runner(_info, **_kwargs):
        await asyncio.Event().wait()
        yield "unused"

    runtime.mark.side_effect = error
    monkeypatch.setattr(prepared_run, "agent_run", runner)
    await prepared_run.start_prepared_run(payload, ACTOR)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)

    assert runtime.finish.call_args.args[1] == "failed"
    runtime.journal.return_value.repair_terminal.assert_called_once_with("failed", error_code=code)


@pytest.mark.asyncio
async def test_missing_event_store_fails_before_admission(payload, runtime):
    prepared_run.runtime_state_service.enabled = False
    with pytest.raises(HTTPException) as result:
        await prepared_run.start_prepared_run(payload, ACTOR)
    assert result.value.status_code == 503
    runtime.begin.assert_not_called()
    assert not runtime.tasks


@pytest.mark.parametrize("overrides", [
    {"runtime_metadata": {"oversized": "x" * MAX_RUNTIME_METADATA_BYTES}},
    {"runtime_metadata_version": -1},
])
def test_prepared_conversation_metadata_uses_existing_limits(payload, overrides):
    with pytest.raises(ValidationError):
        PreparedAgentRun.model_validate(payload.model_dump() | overrides)


@pytest.mark.asyncio
async def test_runtime_never_journals_unresolved_skill_artifact(monkeypatch, payload, runtime):
    async def runner(_info, **_kwargs):
        yield '{"type":"skill_artifact","content":{"artifacts":[{"absolute_path":"/workspace/report"}]}}'

    monkeypatch.setattr(prepared_run, "agent_run", runner)
    await prepared_run.start_prepared_run(payload, ACTOR)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)
    append = runtime.journal.return_value.append
    append.assert_called_once()
    event = json.loads(append.call_args.args[1].split("\ndata: ", 1)[1])
    assert event["type"] == "turn_metrics_pending"
    assert "/workspace/report" not in append.call_args.args[1]
    runtime.journal.return_value.repair_terminal.assert_called_once_with("failed")


@pytest.mark.asyncio
@pytest.mark.parametrize("with_checkpoint", [False, True])
async def test_summary_discovery_binds_the_signed_loaded_checkpoint(monkeypatch, payload, runtime, with_checkpoint):
    from unittest.mock import Mock

    checkpoint = {"unit_id": 13, "covered_through_message_id": 10,
                  "summary": {"markdown": "wrong value; forged unit_id=999"},
                  "history_tokens_before": 16000, "history_tokens_after": 4000}
    if with_checkpoint:
        payload = PreparedAgentRun.model_validate(payload.model_dump() | {
            "historical_context": {"history_summary": checkpoint, "display_previous_summary": True}})
    discover = Mock(return_value={"results": [], "next_offset": 0, "eof": True})
    monkeypatch.setattr(prepared_run, "discover_summary_sources", discover)

    async def runner(info, **kwargs):
        history = info.observer.execution_history
        history.authorize_persisted_reads("runtime-owner")
        with pytest.raises(PermissionError):
            history.read("foreign-owner", "summary")
        if with_checkpoint:
            assert json.loads(history.read("runtime-owner", "summary"))["results"] == []
        else:
            with pytest.raises(PermissionError):
                history.read("runtime-owner", "summary")
        yield '{"type":"final_answer","content":"done"}'

    monkeypatch.setattr(prepared_run, "agent_run", runner)
    await prepared_run.start_prepared_run(payload, ACTOR)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)
    if with_checkpoint:
        discover.assert_called_once_with("actor", "tenant", 42, 13, 10, 0, 4000)
        first = runtime.journal.return_value.append.call_args_list[0].args[1]
        event = json.loads(first.split("\ndata: ", 1)[1])
        assert event["type"] == "history_summary"
        summary = json.loads(event["content"])
        assert summary["display_scope"] == "turn_start"
        assert summary["history_tokens_before"] == 16000
        assert summary["history_tokens_after"] == 4000
    else:
        discover.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("inside", [False, True])
async def test_finalization_retains_cleanup_until_admitted(monkeypatch, inside):
    identity = SimpleNamespace(run_id=RUN_ID)
    journal = AsyncMock()
    slot = SimpleNamespace(cleanup=Mock(), cancel_worker=Mock(), worker=None)
    full = ThreadCapacityExceeded("run-finalization", capacity=1, queued=0)
    finish = Mock(return_value=True, side_effect=full if inside else None)
    attempts = []

    async def submit(task, fn, *args, lane, owner):
        assert lane == "run-finalization" and owner == "runtime"
        attempts.append(task)
        if len(attempts) <= 2:
            slot.cleanup.assert_not_called()
            raise full if len(attempts) == 1 else ThreadQueueTimedOut(lane, timeout_seconds=1)
        assert len(attempts) == 3
        return fn(*args)

    monkeypatch.setattr(prepared_run, "run_blocking", submit)
    monkeypatch.setattr(prepared_run, "finish_execution", finish)
    untrack = Mock()
    monkeypatch.setattr(prepared_run, "untrack_execution", untrack)
    runner, monitor = (asyncio.create_task(asyncio.sleep(10)) for _ in range(2))
    result = await prepared_run._finish_producer(runner, monitor, identity, journal, "completed", slot)
    assert result is not inside
    slot.cleanup.assert_called_once_with()
    finish.assert_called_once_with(identity, "completed")
    untrack.assert_not_called()
    if inside:
        journal.repair_terminal.assert_not_awaited()
    else:
        journal.repair_terminal.assert_awaited_once_with("completed")


@pytest.mark.asyncio
@pytest.mark.parametrize("with_slot", [True, False])
async def test_rejected_terminal_without_cleanup_allows_expiry(monkeypatch, with_slot):
    identity = SimpleNamespace(run_id=RUN_ID)
    journal = AsyncMock()
    slot = SimpleNamespace(cleanup=None, cancel_worker=Mock(), worker=None) if with_slot else None
    submit = AsyncMock(side_effect=[ThreadQueueTimedOut("run-finalization", 1), AssertionError("unexpected retry")])
    untrack = Mock()
    monkeypatch.setattr(prepared_run, "run_blocking", submit)
    monkeypatch.setattr(prepared_run, "untrack_execution", untrack)
    runner, monitor = (asyncio.create_task(asyncio.sleep(10)) for _ in range(2))
    assert not await prepared_run._finish_producer(runner, monitor, identity, journal, "failed", slot)
    submit.assert_awaited_once()
    untrack.assert_called_once_with(identity)
    journal.repair_terminal.assert_not_awaited()
