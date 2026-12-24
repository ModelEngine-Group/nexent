# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from infrastructure.rdb import automation_execution
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from agentos.protocol import AgentRunLookup, AgentRunReference, AgentStop
from agentos.protocol import TrackedBackgroundResult
from agentos.ingress.automation import AutomationManualCompletion
from contracts.errors.exceptions import AgentRunAlreadyActiveError, AutomationNotFoundError, RunModelControlsError
from agentos.errors import RuntimeServiceUnavailableError, RuntimeUpstreamError
from contracts.agent.automation import ProjectedRun
from management.services.automation import runner


ACTOR = ("user", "tenant")
REFERENCE = AgentRunReference(run_id="a" * 32, conversation_id=100)


@pytest.fixture
def automation(mocker):
    run = {
        "run_id": 5, "runtime_run_id": REFERENCE.run_id, "status": "RUNNING",
        "trigger_type": "MANUAL", "conversation_id": REFERENCE.conversation_id,
        "task_id": 1, "user_id": ACTOR[0], "tenant_id": ACTOR[1],
        "started_at": datetime.now(timezone.utc),
    }
    task = {**run, "agent_id": 2, "instruction": "question", "status": "ACTIVE",
            "runtime_snapshot": {"model_id": 101}}
    client = SimpleNamespace(
        start_prepared_run=AsyncMock(return_value=REFERENCE), inspect_run=AsyncMock(),
        acknowledge_projection=AsyncMock(),
    )
    mocker.patch.object(runner, "_agentos_client", return_value=client)
    mocker.patch.object(
        runner,
        "get_config_snapshot",
        return_value=SimpleNamespace(
            get=lambda key: {"AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS": 1800}[key],
        ),
    )

    async def inline(_task, function, *args, lane, owner, **kwargs):
        return function(*args, **kwargs)

    mocker.patch.object(runner, "run_blocking", side_effect=inline)
    mocker.patch.object(runner, "get_conversation", return_value={
        "conversation_id": REFERENCE.conversation_id, "workbench_config": None, "selected_model_id": 102,
    })
    mocker.patch.object(runner, "validate_selected_model")
    mocker.patch.object(runner, "_bound_agent_deleted", return_value=False)
    mocker.patch.object(runner, "validate_bindings_available", return_value={"available": True})
    mocker.patch.object(runner.automation_conversation_adapter, "append_run_prompt", return_value={
        "user_message_id": 31, "history": [], "assistant_message_index": 9,
    })
    return runner.AgentAutomationRunner(), run, task, client


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "status", "code"), [
    (AgentRunAlreadyActiveError(), "SKIPPED", "AUTOMATION_RUN_ALREADY_ACTIVE"),
    (TimeoutError(), "TIMEOUT", "AUTOMATION_RUN_TIMEOUT"),
    (RunModelControlsError("model_not_available"), "FAILED", "AUTOMATION_MODEL_UNAVAILABLE"),
    (RunModelControlsError("invalid_controls"), "FAILED", "AUTOMATION_RUN_FAILED"),
    (RuntimeError("preparation failed"), "FAILED", "AUTOMATION_RUN_FAILED"),
])
async def test_manual_preparation_records_distinct_failures(automation, mocker, failure, status, code):
    executor, run, task, client = automation
    mocker.patch.object(executor, "_begin_task", return_value=(run, task, True))
    mocker.patch.object(executor, "_prepare_active_run", side_effect=failure)
    terminal = mocker.patch.object(executor, "_finish_run", side_effect=lambda r, t, s, values: {
        **r, **values, "status": s,
    })

    result, snapshot, remaining = await executor.prepare_manual_run(task)

    assert (result["status"], result["error_code"], snapshot, remaining) == (status, code, None, 0.0)
    terminal.assert_called_once()
    client.start_prepared_run.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["busy", "settled", "missing_snapshot", "lost_binding", "prepared"])
async def test_manual_snapshot_is_returned_only_after_projection_binding(automation, mocker, state):
    executor, run, task, client = automation
    final = {**run, "status": "CANCELED"}
    snapshot = SimpleNamespace(run_id=REFERENCE.run_id)
    mocker.patch.object(executor, "_begin_task", return_value=(run, task, state != "busy"))
    prepare = mocker.patch.object(executor, "_prepare_active_run", return_value=(
        final if state == "settled"
        else runner.PreparedAutomationInput(runner.AgentRequest(query="question", agent_id=2),
                                            None if state == "missing_snapshot" else snapshot, 9, 31)
    ))
    fail = mocker.patch.object(executor, "_fail_run", return_value={**run, "status": "FAILED"})
    bind = mocker.patch.object(executor, "_bind_run_projection", return_value=state != "lost_binding")
    load = mocker.patch.object(automation_execution, "get_run", return_value=final)

    result, compiled, remaining = await executor.prepare_manual_run(task)

    assert prepare.await_count == int(state != "busy")
    assert fail.call_count == int(state == "missing_snapshot")
    assert bind.call_count == int(state in {"lost_binding", "prepared"})
    assert load.call_count == int(state == "lost_binding")
    assert result["status"] == {
        "busy": "RUNNING", "settled": "CANCELED", "missing_snapshot": "FAILED",
        "lost_binding": "CANCELED", "prepared": "RUNNING",
    }[state]
    if state == "prepared":
        assert compiled is snapshot
        assert remaining > 0
    else:
        assert compiled is None and remaining == 0
    client.start_prepared_run.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["missing_run", "foreign_reference", "unbound", "missing_task"])
async def test_manual_completion_checks_ownership_and_bound_projection(automation, mocker, state):
    executor, run, task, _ = automation
    if state != "unbound":
        run["projection_message_index"] = 9
    reference = REFERENCE.model_copy(update={"run_id": "b" * 32}) if state == "foreign_reference" else REFERENCE
    load = mocker.patch.object(automation_execution, "get_run",
                              return_value=None if state == "missing_run" else run)
    lookup = mocker.patch.object(automation_execution, "get_task",
                                return_value=None if state == "missing_task" else task)
    project = mocker.patch.object(executor, "_project_prepared_run")
    payload = AutomationManualCompletion(run_id=run["run_id"], reference=reference, outcome="project")

    if state == "unbound":
        assert await executor.complete_manual_run(payload, *ACTOR) == run
    else:
        with pytest.raises(AutomationNotFoundError, match="Automation (run|task) not found"):
            await executor.complete_manual_run(payload, *ACTOR)

    load.assert_called_once_with(run["run_id"], ACTOR[1], ACTOR[0])
    assert lookup.call_count == int(state == "missing_task")
    project.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("outcome", "defer_projection"), [
    ("timeout", False), ("skipped", False), ("rejected", False), ("project", False), ("project", True),
])
async def test_manual_completion_projects_or_records_terminal_outcome(automation, mocker, outcome, defer_projection):
    executor, run, task, client = automation
    run["projection_message_index"] = 9
    task["timeout_seconds"] = 12
    mocker.patch.object(automation_execution, "get_run", return_value=run)
    lookup = mocker.patch.object(automation_execution, "get_task", return_value=task)
    projection = ProjectedRun(31, "completed", [])
    project = mocker.patch.object(executor, "_project_prepared_run", return_value=projection,
                                  side_effect=RuntimeServiceUnavailableError("offline") if defer_projection else None)
    finish = mocker.patch.object(executor, "_finish_prepared_projection", return_value={"status": "projected"})
    persist = mocker.patch.object(executor, "_finish_run", side_effect=lambda r, t, status, changes: {"status": status})
    payload = AutomationManualCompletion(run_id=run["run_id"], reference=REFERENCE, outcome=outcome)

    result = await executor.complete_manual_run(payload, *ACTOR)

    lookup.assert_called_once_with(run["task_id"], ACTOR[1], ACTOR[0])
    if outcome in {"timeout", "skipped"}:
        assert result["status"] == ("TIMEOUT" if outcome == "timeout" else "SKIPPED")
        persist.assert_called_once()
    elif defer_projection:
        assert result is run
    else:
        assert result == {"status": "projected"}
        finish.assert_called_once_with(run, task, projection if outcome == "project" else None)
    if outcome == "project":
        project.assert_awaited_once_with(client, REFERENCE, run)
    else:
        project.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("memory_enabled", [False, True])
async def test_automation_records_projection_before_dispatch_and_keeps_uncertain_start(automation, mocker, memory_enabled):
    executor, run, task, client = automation
    snapshot = SimpleNamespace(memory_enabled=memory_enabled, resource=SimpleNamespace(agent_id=2))
    compile_snapshot = mocker.patch.object(runner, "prepare_conversation_snapshot", return_value=snapshot)
    legacy = mocker.patch.object(runner, "forward_tracked_background")
    writes = []

    def persist(run_id, values, user_id, *, expected_statuses, tenant_id):
        assert (run_id, user_id, tenant_id, expected_statuses) == (run["run_id"], *ACTOR, ["RUNNING"])
        writes.append(values)
        return {**run, **values}

    async def lose_ack(payload, user_id, tenant_id):
        assert payload is snapshot and (user_id, tenant_id) == ACTOR
        assert writes == [{"generated_prompt": "question", "user_message_id": 31}, {
            "projection_message_index": 9,
            "projection_memory_agent_id": 2 if memory_enabled else None,
        }]
        raise RuntimeServiceUnavailableError("lost response")

    mocker.patch.object(automation_execution, "update_run", side_effect=persist)
    client.start_prepared_run.side_effect = lose_ack
    result = await executor._execute_active_run(run, task)
    assert result["status"] == "RUNNING" and result["projection_message_index"] == 9
    runner.validate_selected_model.assert_called_once_with(102, ACTOR[1])
    assert runner.validate_bindings_available.await_args.kwargs["model_id"] == 102
    assert compile_snapshot.await_args.args[0].model_id == 102
    assert compile_snapshot.await_args.args[1:] == (REFERENCE, *ACTOR)
    assert compile_snapshot.await_args.kwargs["current_user_message_id"] == 31
    assert compile_snapshot.await_args.kwargs["automation_execution"] is True
    assert compile_snapshot.await_args.args[0].enable_automation_tool is False
    assert compile_snapshot.await_args.kwargs["owned_conversation"] == runner.get_conversation.return_value
    runner.get_conversation.assert_called_once_with(REFERENCE.conversation_id, user_id=ACTOR[0], tenant_id=ACTOR[1])
    legacy.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("selected_model_id", [None, 102])
async def test_unavailable_conversation_model_stops_before_prompt(automation, selected_model_id):
    executor, run, task, client = automation
    runner.get_conversation.return_value["selected_model_id"] = selected_model_id
    runner.validate_selected_model.side_effect = RunModelControlsError("model_not_available")

    with pytest.raises(RunModelControlsError, match="model_not_available"):
        await executor._execute_active_run(run, task)

    assert runner.validate_selected_model.call_count == int(selected_model_id is not None)
    runner.validate_bindings_available.assert_not_awaited()
    runner.automation_conversation_adapter.append_run_prompt.assert_not_called()
    client.start_prepared_run.assert_not_awaited()


@pytest.mark.asyncio
async def test_automation_missing_projection_index_does_not_launch_legacy_run(automation, mocker):
    executor, run, task, client = automation
    runner.automation_conversation_adapter.append_run_prompt.return_value = {"user_message_id": 31, "history": []}
    compile_snapshot = mocker.patch.object(runner, "prepare_conversation_snapshot")
    legacy = mocker.patch.object(runner, "forward_tracked_background")

    with pytest.raises(KeyError, match="assistant_message_index"):
        await executor._execute_active_run(run, task)

    compile_snapshot.assert_not_awaited()
    legacy.assert_not_awaited()
    client.start_prepared_run.assert_not_awaited()


@pytest.mark.asyncio
async def test_source_is_recorded_before_resource_compilation_failure(automation, mocker):
    executor, run, task, client = automation
    writes = []

    def persist(run_id, values, user_id, *, expected_statuses, tenant_id):
        assert (run_id, user_id, tenant_id, expected_statuses) == (run["run_id"], *ACTOR, ["RUNNING"])
        writes.append(values)
        return {**run, **values}

    async def failed_compile(request, reference, user, tenant, **kwargs):
        assert writes == [{"generated_prompt": "question", "user_message_id": 31}]
        assert reference == REFERENCE and kwargs["current_user_message_id"] == 31
        raise RuntimeServiceUnavailableError("compile interrupted")

    mocker.patch.object(automation_execution, "update_run", side_effect=persist)
    mocker.patch.object(runner, "prepare_conversation_snapshot", side_effect=failed_compile)
    fallback = mocker.patch.object(runner, "forward_tracked_background")
    with pytest.raises(RuntimeServiceUnavailableError):
        await executor._execute_active_run(run, task)
    assert run["user_message_id"] == 31 and run["runtime_run_id"] == REFERENCE.run_id
    assert run.get("projection_message_index") is None
    fallback.assert_not_awaited()
    client.start_prepared_run.assert_not_awaited()


@pytest.mark.asyncio
async def test_lost_source_write_stops_preparation_before_runtime(automation, mocker):
    executor, run, task, client = automation
    mocker.patch.object(automation_execution, "update_run", return_value=None)
    current = {**run, "status": "CANCELED"}
    mocker.patch.object(automation_execution, "get_run", return_value=current)
    compile_run = mocker.patch.object(runner, "prepare_conversation_snapshot", side_effect=AssertionError("not persisted"))
    fallback = mocker.patch.object(runner, "forward_tracked_background")
    assert await executor._execute_active_run(run, task) == current
    compile_run.assert_not_awaited()
    fallback.assert_not_awaited()
    client.start_prepared_run.assert_not_awaited()


@pytest.mark.asyncio
async def test_preparation_retry_reuses_the_source_prompt_and_runtime_id(automation, mocker):
    executor, run, task, client = automation
    run.update(user_message_id=31, generated_prompt="original instruction")
    task["instruction"] = "edited instruction"
    append = runner.automation_conversation_adapter.append_run_prompt
    append.side_effect = AssertionError("second user message")
    load = mocker.patch.object(runner.automation_conversation_adapter, "load_run_prompt", return_value={
        "user_message_id": 31, "assistant_message_index": 9, "history": [],
    })
    mocker.patch.object(automation_execution, "update_run", side_effect=lambda _id, values, *_args, **_kw: {**run, **values})

    async def interrupted(request, reference, user, tenant, **kwargs):
        assert request.query == "original instruction" and reference == REFERENCE
        assert kwargs["current_user_message_id"] == 31
        raise RuntimeServiceUnavailableError("interrupted again")

    mocker.patch.object(runner, "prepare_conversation_snapshot", side_effect=interrupted)
    with pytest.raises(RuntimeServiceUnavailableError):
        await executor._execute_active_run(run, task)
    load.assert_called_once_with(100, 31, "original instruction", *ACTOR)
    append.assert_not_called()
    assert runner.validate_bindings_available.await_args.kwargs["instruction"] == "original instruction"
    client.start_prepared_run.assert_not_awaited()


@pytest.mark.asyncio
async def test_first_preparation_preserves_existing_instruction_normalization(automation, mocker):
    executor, run, task, _ = automation
    task["instruction"] = " question \n"
    mocker.patch.object(automation_execution, "update_run", side_effect=lambda _id, values, *_args, **_kw: {**run, **values})

    async def interrupted(request, *_args, **_kwargs):
        assert request.query == "question"
        raise RuntimeServiceUnavailableError("preparation interrupted")

    mocker.patch.object(runner, "prepare_conversation_snapshot", side_effect=interrupted)
    with pytest.raises(RuntimeServiceUnavailableError):
        await executor._execute_active_run(run, task)
    assert runner.validate_bindings_available.await_args.kwargs["instruction"] == " question \n"


@pytest.mark.asyncio
@pytest.mark.parametrize("acknowledged", [False, True])
async def test_background_handoff_refreshes_projection_ownership_without_losing_lease(automation, mocker, acknowledged):
    executor, run, task, _ = automation
    run["_lease_owner"] = "scheduler-original"
    mocker.patch.object(automation_execution, "update_run", side_effect=lambda _id, values, *_args, **_kw: {**run, **values})
    mocker.patch.object(runner, "prepare_conversation_snapshot", return_value=None)
    current = {key: value for key, value in run.items() if not key.startswith("_")}

    async def handoff(**kwargs):
        assert kwargs["run_id"] == REFERENCE.run_id
        current.update(projection_message_index=9, user_message_id=31)
        if not acknowledged:
            raise RuntimeServiceUnavailableError("reply lost")
        return TrackedBackgroundResult(**REFERENCE.model_dump(), assistant_message_id=61, chunks=3)

    mocker.patch.object(runner, "forward_tracked_background", side_effect=handoff)
    mocker.patch.object(automation_execution, "get_run", side_effect=lambda *_: current.copy())
    finish = mocker.patch.object(executor, "_finish_prepared_projection", return_value={"status": "SUCCEEDED"})
    legacy_finish = mocker.patch.object(executor, "_finish_run", side_effect=AssertionError("unfenced task finalization"))
    if acknowledged:
        assert await executor._execute_active_run(run, task) == {"status": "SUCCEEDED"}
        finish.assert_called_once_with(run, task, ProjectedRun(61, "completed", 3))
    else:
        with pytest.raises(RuntimeServiceUnavailableError):
            await executor._execute_active_run(run, task)
        finish.assert_not_called()
    assert run["projection_message_index"] == 9 and run["_lease_owner"] == "scheduler-original"
    legacy_finish.assert_not_called()


@pytest.mark.asyncio
async def test_recovery_uses_the_original_reference_and_never_dispatches(automation, mocker):
    executor, run, task, client = automation
    run["projection_message_index"] = 9
    client.inspect_run.return_value = SimpleNamespace(**REFERENCE.model_dump(), status="completed")
    mocker.patch.object(automation_execution, "get_task", return_value=task)
    project = mocker.patch.object(executor, "_project_prepared_run", return_value=ProjectedRun(55, "completed", 2))
    finish = mocker.patch.object(executor, "_finish_prepared_projection")
    await executor.recover_prepared_run(run)
    client.inspect_run.assert_awaited_once_with(AgentRunLookup(**REFERENCE.model_dump()), *ACTOR)
    project.assert_awaited_once_with(client, REFERENCE, run)
    finish.assert_called_once_with(run, task, project.return_value)
    client.start_prepared_run.assert_not_awaited()


@pytest.mark.asyncio
async def test_recovery_reuses_a_committed_receipt_after_journal_expiry(automation, mocker):
    executor, run, _, client = automation
    run["projection_message_index"] = 9
    client.resume = AsyncMock()
    receipt = Mock(return_value=(55, "completed"))

    mocker.patch.object(runner, "get_prepared_projection_receipt", receipt)
    result = await executor._project_prepared_run(client, REFERENCE, run)
    assert result.assistant_message_id == 55 and result.status == "completed"
    assert receipt.call_args.kwargs["message_index"] == 9
    assert receipt.call_args.kwargs["user_id"] == ACTOR[0]
    assert receipt.call_args.kwargs["tenant_id"] == ACTOR[1]
    client.resume.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_id", [None, 2])
async def test_automation_projects_only_the_durable_memory_scope(automation, mocker, agent_id):
    executor, run, _, client = automation
    run.update(projection_message_index=9, projection_memory_agent_id=agent_id, user_message_id=31)
    client.resume = AsyncMock()
    mocker.patch.object(runner, "get_prepared_projection_receipt", return_value=None)
    project = mocker.patch.object(runner, "resume_assistant_projection")
    await executor._project_prepared_run(client, REFERENCE, run)
    options = project.await_args.kwargs
    assert options.get("memory_agent_id") == agent_id
    assert options.get("memory_source_message_id") == (31 if agent_id is not None else None)


@pytest.mark.asyncio
async def test_recovery_fences_missing_expired_run_before_advancing(automation, mocker):
    executor, run, task, client = automation
    run["projection_message_index"] = 9
    task["timeout_seconds"] = 5
    run["started_at"] -= timedelta(seconds=6)
    client.inspect_run.side_effect = RuntimeUpstreamError(404, b"", {})
    client.stop_run = AsyncMock(return_value=SimpleNamespace(**REFERENCE.model_dump(), status="stopped"))
    mocker.patch.object(automation_execution, "get_task", return_value=task)
    finish = mocker.patch.object(executor, "_finish_run")
    await executor.recover_prepared_run(run)
    client.stop_run.assert_awaited_once_with(AgentStop(**REFERENCE.model_dump(), prevent_start=True), *ACTOR)
    assert finish.call_args.args[:3] == (run, task, "TIMEOUT")
    assert "projection_message_index" not in finish.call_args.args[3]
    client.start_prepared_run.assert_not_awaited()


def test_canceled_projection_preserves_status_and_advances_the_occurrence(automation, mocker):
    executor, run, task, _ = automation
    run.update(
        status="CANCELED", trigger_type="SCHEDULED", projection_message_index=9,
        finished_at=datetime.now(timezone.utc), error_message="Canceled by owner",
    )
    mocker.patch.object(executor, "_advance_scheduled_task", return_value=(1, None, "COMPLETED"))
    mocker.patch.object(automation_execution, "get_task", return_value=task)
    finish = mocker.patch.object(automation_execution, "finish_prepared_run", return_value=run)

    assert executor._finish_prepared_projection(run, task, ProjectedRun(55, "stopped", 2)) == run

    _, run_values, task_values = finish.call_args.args
    assert run_values["status"] == "CANCELED" and run_values["finished_at"] == run["finished_at"]
    assert run_values["assistant_message_id"] == 55 and run_values["projection_message_index"] is None
    assert run_values["projection_memory_agent_id"] is None
    assert task_values["last_run_status"] == "CANCELED" and task_values["fire_count"] == 1


@pytest.mark.asyncio
async def test_background_refresh_failure_keeps_outcome_pending(automation, mocker):
    from sqlalchemy.exc import SQLAlchemyError

    executor, run, task, client = automation
    run["_lease_owner"] = "scheduler-original"
    mocker.patch.object(runner, "prepare_conversation_snapshot", return_value=None)
    mocker.patch.object(automation_execution, "update_run", side_effect=lambda _id, values, *_args, **_kw: {**run, **values})
    mocker.patch.object(automation_execution, "get_run", side_effect=SQLAlchemyError("unavailable"))
    mocker.patch.object(runner, "forward_tracked_background", return_value=TrackedBackgroundResult(
        **REFERENCE.model_dump(), assistant_message_id=55, chunks=2,
    ))
    finish = mocker.patch.object(executor, "_finish_run")
    finish_prepared = mocker.patch.object(executor, "_finish_prepared_projection")
    result = await executor._execute_active_run(run, task)
    assert result["status"] == "RUNNING" and result["_background_outcome_unknown"] is True
    assert result["_lease_owner"] == "scheduler-original"
    finish.assert_not_called()
    finish_prepared.assert_not_called()
    client.start_prepared_run.assert_not_awaited()
