# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from infrastructure.rdb import automation_execution
from infrastructure.rdb import workbench_mounts
import asyncio
import importlib
import sys
import types
from contextlib import contextmanager
from unittest.mock import AsyncMock, Mock
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql


class _Payload:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


def _load_runner_with_stubs(monkeypatch):
    consts_model = types.ModuleType("contracts.agent.requests")
    consts_model.__dict__.update(vars(importlib.import_module("contracts.agent.requests")))
    consts_model.AgentRequest = _Payload
    consts_model.HistoryItem = _Payload
    consts_model.MessageRequest = _Payload
    consts_model.MessageUnit = _Payload

    async def fail_run_agent_background(*args, **kwargs):
        raise AssertionError("Agent should not run when automation capabilities are unavailable.")

    conversation_service = types.ModuleType("management.services.conversation.service")
    conversation_service.get_conversation_history_service = lambda conversation_id, user_id: [{"message": []}]
    conversation_service.save_message = lambda request, user_id, tenant_id: 1
    conversation_service.save_message_unit = lambda **kwargs: None
    conversation_service.update_unit_content = lambda *args, **kwargs: None

    monkeypatch.setitem(sys.modules, "contracts.agent.requests", consts_model)
    monkeypatch.setitem(sys.modules, "management.services.conversation.service", conversation_service)
    sys.modules.pop("management.services.automation.runner", None)
    runner_module = importlib.import_module("management.services.automation.runner")
    configuration = types.SimpleNamespace(
        get=lambda key: {"AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS": 1800}[key],
    )
    monkeypatch.setattr(runner_module, "get_config_snapshot", lambda: configuration)
    monkeypatch.setattr(runner_module, "get_conversation", lambda *args, **kwargs: {"selected_model_id": 102})
    monkeypatch.setattr(runner_module, "validate_selected_model", Mock())
    monkeypatch.setattr(runner_module, "_bound_agent_deleted", lambda agent_id, tenant_id: False)
    monkeypatch.setattr(runner_module, "prepare_conversation_snapshot", AsyncMock(return_value=None))
    monkeypatch.setattr(runner_module, "forward_tracked_background", fail_run_agent_background)
    monkeypatch.setattr(runner_module, "forward_scoped_stop", AsyncMock())
    monkeypatch.setattr(runner_module, "forward_active_run", AsyncMock(return_value=None))
    monkeypatch.setattr(automation_execution, "get_task", lambda *args: None)
    monkeypatch.setattr(automation_execution, "get_run", lambda *args: None)
    monkeypatch.setattr(
        runner_module,
        "automation_conversation_adapter",
        types.SimpleNamespace(
            append_run_prompt=lambda conversation_id, prompt, user_id, tenant_id, **kwargs: {
                "user_message_id": 101,
                "assistant_message_index": 1,
                "history": [],
            },
            append_run_assistant=lambda *args, **kwargs: 456,
        ),
    )
    from test.backend.services.automation_transaction_stub import stub_runner_transactions
    stub_runner_transactions(monkeypatch, runner_module)
    return runner_module


def _base_task():
    return {
        "task_id": 1,
        "tenant_id": "tenant",
        "user_id": "user",
        "conversation_id": 100,
        "agent_id": 2,
        "agent_version_no": None,
        "title": "每日检索",
        "instruction": "每天检索项目动态",
        "capability_bindings": [{"type": "TOOL", "name": "search", "binding_ref": "tool:search"}],
        "next_fire_at": datetime.now(timezone.utc),
        "schedule_config": {
            "mode": "ONCE",
            "rule_type": "AT",
            "timezone": "Asia/Shanghai",
            "start_at": "2030-01-01T09:00:00+08:00",
        },
        "fire_count": 0,
        "consecutive_failures": 0,
        "status": "ACTIVE",
    }


@pytest.mark.asyncio
async def test_automation_cancel_sends_only_the_owned_run_to_signed_runtime(monkeypatch):
    module = _load_runner_with_stubs(monkeypatch)
    run_id = "a" * 32
    list_runs = Mock(return_value=[run_id])
    monkeypatch.setattr(module.agent_automation_db, "list_active_runtime_run_ids", list_runs)
    stop = AsyncMock()
    monkeypatch.setattr(module, "forward_scoped_stop", stop)

    await module.AgentAutomationRunner().cancel_for_conversation(7, "user", "tenant")

    list_runs.assert_called_once_with(7, "user", "tenant")
    stop.assert_awaited_once_with(module.AgentStop(run_id=run_id, conversation_id=7, prevent_start=True), "user", "tenant")


def test_scheduled_task_state_update_is_fenced_by_lease_owner(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    captured = {}

    def fake_update_owned(task_id, tenant_id, user_id, lock_owner, values):
        captured.update(
            task_id=task_id,
            tenant_id=tenant_id,
            user_id=user_id,
            lock_owner=lock_owner,
            values=values,
        )
        return {"task_id": task_id, **values}

    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "update_task_if_lock_owner",
        fake_update_owned,
    )
    monkeypatch.setattr(
        automation_execution,
        "update_task",
        lambda *args, **kwargs: pytest.fail("scheduled state must use a fenced update"),
    )

    result = runner_module.AgentAutomationRunner()._update_task_state(
        _base_task(),
        {"status": "COMPLETED"},
        "SCHEDULED",
        "scheduler-a",
    )

    assert result["status"] == "COMPLETED"
    assert captured["lock_owner"] == "scheduler-a"


@pytest.mark.asyncio
async def test_runner_fails_without_calling_agent_when_capability_unavailable(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    updates = {}

    async def fake_validate_bindings_available(*args, **kwargs):
        return {
            "available": False,
            "unavailable_bindings": [{"type": "TOOL", "name": "search"}],
        }

    monkeypatch.setattr(runner_module, "validate_bindings_available", fake_validate_bindings_available)
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "has_active_run_for_conversation",
        lambda *_scope: False,
    )
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "create_run",
        lambda run_data, user_id: {
            **run_data,
            "run_id": 12,
            "started_at": datetime.now(timezone.utc),
        },
    )

    def fake_update_run(run_id, values, user_id=None, expected_statuses=None, *, tenant_id=None, db_session=None):
        updates["run"] = {"run_id": run_id, **values}
        return updates["run"]

    def fake_update_task(task_id, tenant_id, user_id, values, **kwargs):
        updates["task"] = {"task_id": task_id, **values}
        return updates["task"]

    monkeypatch.setattr(automation_execution, "update_run", fake_update_run)
    monkeypatch.setattr(automation_execution, "update_task", fake_update_task)

    run = await runner_module.AgentAutomationRunner().execute_task(_base_task())

    assert run["status"] == "FAILED"
    assert run["error_code"] == "AUTOMATION_CAPABILITY_UNAVAILABLE"
    assert updates["task"]["last_run_status"] == "FAILED"


@pytest.mark.asyncio
async def test_runner_skips_when_conversation_agent_is_running(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    monkeypatch.setattr(runner_module, "forward_active_run", AsyncMock(return_value="a" * 32))
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "has_active_run_for_conversation",
        lambda *_scope: False,
    )
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "create_run",
        lambda run_data, user_id: {
            **run_data,
            "run_id": 13,
            "started_at": datetime.now(timezone.utc),
        },
    )

    monkeypatch.setattr(automation_execution, "update_run", lambda run_id, values, *a, **k: {"run_id": run_id, **values})
    task_updates = {}

    def fake_update_task(task_id, tenant_id, user_id, values, **kwargs):
        task_updates.update(values)
        return {"task_id": task_id, **values}

    monkeypatch.setattr(automation_execution, "update_task", fake_update_task)

    run = await runner_module.AgentAutomationRunner().execute_task(_base_task())

    assert run["status"] == "SKIPPED"
    assert run["error_code"] == "AUTOMATION_RUN_ALREADY_ACTIVE"
    assert task_updates["last_run_status"] == "SKIPPED"
    assert task_updates["fire_count"] == 1
    assert task_updates["status"] == "COMPLETED"


@pytest.mark.asyncio
async def test_runner_passes_model_and_tool_params_to_background_agent(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    captured = {}

    async def fake_validate_bindings_available(*args, **kwargs):
        return {"available": True, "unavailable_bindings": []}

    async def fake_run_agent_background(agent_request, run_id, user_id, tenant_id):
        captured["agent_request"] = agent_request
        captured["user_id"] = user_id
        captured["tenant_id"] = tenant_id
        return _Payload(assistant_message_id=456)

    monkeypatch.setattr(runner_module, "validate_bindings_available", fake_validate_bindings_available)
    monkeypatch.setattr(runner_module, "forward_tracked_background", fake_run_agent_background)
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "has_active_run_for_conversation",
        lambda *_scope: False,
    )
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "create_run",
        lambda run_data, user_id: {
            **run_data,
            "run_id": 14,
            "started_at": datetime.now(timezone.utc),
        },
    )
    monkeypatch.setattr(
        automation_execution,
        "update_run",
        lambda run_id, values, user_id=None, expected_statuses=None, *, tenant_id=None, db_session=None: {"run_id": run_id, **values},
    )
    monkeypatch.setattr(
        automation_execution,
        "update_task",
        lambda task_id, tenant_id, user_id, values, **kwargs: {"task_id": task_id, **values},
    )

    task = {
        **_base_task(),
        "runtime_snapshot": {
            "model_id": 55,
            "tool_params": {"tools": {"search": {"top_k": 5}}},
        },
    }

    run = await runner_module.AgentAutomationRunner().execute_task(task)

    assert run["status"] == "SUCCEEDED"
    assert captured["agent_request"].model_id == 102
    assert captured["agent_request"].tool_params == {"tools": {"search": {"top_k": 5}}}
    assert captured["agent_request"].conversation_id == 100


@pytest.mark.asyncio
async def test_runner_appends_fresh_message_for_each_execution(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    user_message_ids = iter([101, 102])
    runs = {}
    agent_conversation_ids = []
    prompt_conversation_ids = []
    agent_history_lengths = []

    async def fake_validate_bindings_available(*args, **kwargs):
        return {"available": True, "unavailable_bindings": []}

    async def fake_run_agent_background(agent_request, *args, **kwargs):
        agent_conversation_ids.append(agent_request.conversation_id)
        agent_history_lengths.append(len(agent_request.history))
        return _Payload(assistant_message_id=456)

    def fake_create_run(values, user_id):
        run = {
            **values,
            "run_id": len(runs) + 1,
            "started_at": datetime.now(timezone.utc),
        }
        runs[run["run_id"]] = run
        return run

    def fake_update_run(run_id, values, user_id=None, expected_statuses=None, *, tenant_id=None, db_session=None):
        run = runs[run_id]
        if expected_statuses and run["status"] not in expected_statuses:
            return None
        run.update(values)
        return run

    monkeypatch.setattr(runner_module, "validate_bindings_available", fake_validate_bindings_available)
    monkeypatch.setattr(runner_module, "forward_tracked_background", fake_run_agent_background)
    monkeypatch.setattr(runner_module.agent_automation_db, "has_active_run_for_conversation", lambda *args: False)
    monkeypatch.setattr(runner_module.agent_automation_db, "create_run", fake_create_run)
    monkeypatch.setattr(automation_execution, "update_run", fake_update_run)
    monkeypatch.setattr(automation_execution, "get_run", lambda run_id, *args: runs.get(run_id))
    monkeypatch.setattr(
        automation_execution,
        "update_task",
        lambda task_id, tenant_id, user_id, values, **kwargs: {"task_id": task_id, **values},
    )

    def fake_append_run_prompt(conversation_id, *args, run_id):
        prompt_conversation_ids.append(conversation_id)
        message_id = next(user_message_ids)
        runs[run_id]["user_message_id"] = message_id
        return {
            "user_message_id": message_id,
            "assistant_message_index": (message_id - 100) * 2 - 1,
            "history": [_Payload(role="user", content="previous")] * (message_id - 100),
        }

    monkeypatch.setattr(
        runner_module.automation_conversation_adapter,
        "append_run_prompt",
        fake_append_run_prompt,
    )

    first_run = await runner_module.AgentAutomationRunner().execute_task(
        _base_task(),
        trigger_type="MANUAL",
    )
    second_run = await runner_module.AgentAutomationRunner().execute_task(
        _base_task(),
        trigger_type="MANUAL",
    )

    assert first_run["conversation_id"] == 100
    assert second_run["conversation_id"] == 100
    assert first_run["user_message_id"] == 101
    assert second_run["user_message_id"] == 102
    assert agent_conversation_ids == [100, 100]
    assert prompt_conversation_ids == [100, 100]
    assert agent_history_lengths == [1, 2]


@pytest.mark.asyncio
async def test_runner_uses_confirmed_instruction_with_current_runtime_configuration(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    captured = {}

    async def fake_validate_bindings_available(*args, **kwargs):
        return {
            "available": True,
            "unavailable_bindings": [],
            "resolution": {
                "agent_snapshot": {
                    "agent_id": 2,
                    "name": "最新周报智能体",
                    "description": "使用最新配置生成管理周报",
                    "tools_count": 2,
                },
                "matched_capabilities": [
                    {
                        "type": "TOOL",
                        "name": "latest-search",
                        "binding_ref": "tool:latest-search",
                    }
                ],
            },
        }

    async def fake_run_agent_background(agent_request, *args, **kwargs):
        captured["agent_request"] = agent_request
        return _Payload(assistant_message_id=456)

    monkeypatch.setattr(runner_module, "validate_bindings_available", fake_validate_bindings_available)
    monkeypatch.setattr(runner_module, "forward_tracked_background", fake_run_agent_background)
    monkeypatch.setattr(runner_module.agent_automation_db, "has_active_run_for_conversation", lambda *args: False)
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "create_run",
        lambda values, user_id, **kwargs: {
            "run_id": 18,
            "started_at": datetime.now(timezone.utc),
            **values,
        },
    )
    monkeypatch.setattr(
        automation_execution,
        "update_run",
        lambda run_id, values, user_id=None, expected_statuses=None, *, tenant_id=None, db_session=None: {"run_id": run_id, **values},
    )
    monkeypatch.setattr(
        automation_execution,
        "update_task",
        lambda task_id, tenant_id, user_id, values, **kwargs: {"task_id": task_id, **values},
    )

    task = {
        **_base_task(),
        "runtime_snapshot": {
            "name": "旧周报智能体",
            "description": "旧描述",
            "model_id": 55,
            "tool_params": {"tools": {"search": {"top_k": 5}}},
            "original_instruction": "发送一份管理周报",
        },
    }

    run = await runner_module.AgentAutomationRunner().execute_task(task)

    assert run["status"] == "SUCCEEDED"
    assert captured["agent_request"].query == task["instruction"]
    assert captured["agent_request"].model_id == 102
    assert captured["agent_request"].tool_params == {"tools": {"search": {"top_k": 5}}}


@pytest.mark.asyncio
async def test_runner_enforces_task_timeout_and_stops_agent(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    updates = {}
    stopped = {}

    async def fake_validate_bindings_available(*args, **kwargs):
        return {"available": True, "unavailable_bindings": []}

    async def slow_run_agent_background(*args, **kwargs):
        stopped["dispatched_run_id"] = kwargs["run_id"]
        await asyncio.sleep(1)
        return _Payload(assistant_message_id=456)

    monkeypatch.setattr(runner_module, "validate_bindings_available", fake_validate_bindings_available)
    monkeypatch.setattr(runner_module, "forward_tracked_background", slow_run_agent_background)
    monkeypatch.setattr(runner_module.agent_automation_db, "has_active_run_for_conversation", lambda *args: False)
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "create_run",
        lambda values, user_id, **kwargs: {"run_id": 15, **values},
    )
    monkeypatch.setattr(
        automation_execution,
        "update_run",
        lambda run_id, values, user_id=None, expected_statuses=None, *, tenant_id=None, db_session=None: {"run_id": run_id, **values},
    )
    monkeypatch.setattr(
        automation_execution,
        "update_task",
        lambda task_id, tenant_id, user_id, values, **kwargs: updates.setdefault("task", values),
    )
    monkeypatch.setattr(
        runner_module,
        "forward_scoped_stop",
        AsyncMock(side_effect=lambda payload, user_id, tenant_id: stopped.update({
            "conversation_id": payload.conversation_id,
            "cancelled_run_id": payload.run_id,
            "prevent_start": payload.prevent_start,
            "user_id": user_id,
            "tenant_id": tenant_id,
        })),
    )

    run = await runner_module.AgentAutomationRunner().execute_task({
        **_base_task(),
        "timeout_seconds": 0.01,
    })

    assert run["status"] == "TIMEOUT"
    assert run["error_code"] == "AUTOMATION_RUN_TIMEOUT"
    assert updates["task"]["last_run_status"] == "TIMEOUT"
    assert updates["task"]["consecutive_failures"] == 1
    assert stopped == {
        "conversation_id": 100, "user_id": "user", "tenant_id": "tenant", "prevent_start": True,
        "dispatched_run_id": stopped["cancelled_run_id"], "cancelled_run_id": stopped["dispatched_run_id"],
    }
    assert len(stopped["dispatched_run_id"]) == 32


@pytest.mark.asyncio
async def test_runner_default_timeout_reads_changed_snapshot(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    values = {"AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS": 1800}
    snapshot = types.SimpleNamespace(get=lambda key: values[key])
    monkeypatch.setattr(runner_module, "get_config_snapshot", lambda: snapshot)
    runner = runner_module.AgentAutomationRunner()
    task = _base_task()
    monkeypatch.setattr(
        runner,
        "_begin_task",
        AsyncMock(return_value=({"run_id": 1}, task, True)),
    )
    monkeypatch.setattr(
        runner,
        "_execute_active_run",
        AsyncMock(return_value={"status": "SUCCEEDED"}),
    )
    timeouts = []

    async def wait_for(awaitable, timeout):
        timeouts.append(timeout)
        return await awaitable

    monkeypatch.setattr(
        runner_module,
        "asyncio",
        types.SimpleNamespace(
            wait_for=wait_for,
            TimeoutError=asyncio.TimeoutError,
            CancelledError=asyncio.CancelledError,
        ),
    )

    await runner.execute_task(task)
    values["AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS"] = 3600
    await runner.execute_task(task)

    assert timeouts == [1800, 3600]


def test_finish_run_does_not_overwrite_canceled_run(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    task_update_called = False

    monkeypatch.setattr(
        automation_execution,
        "update_run",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        automation_execution,
        "get_run",
        lambda run_id, tenant_id, user_id: {"run_id": run_id, "status": "CANCELED"},
    )

    def fail_update_task(*args, **kwargs):
        nonlocal task_update_called
        task_update_called = True

    monkeypatch.setattr(automation_execution, "update_task", fail_update_task)

    result = runner_module.AgentAutomationRunner()._finish_run(
        {"run_id": 16, "started_at": datetime.now(timezone.utc)},
        _base_task(),
        "SUCCEEDED",
        {},
    )

    assert result["status"] == "CANCELED"
    assert task_update_called is False


def test_finish_run_preserves_task_paused_during_execution(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    captured = {}
    monkeypatch.setattr(
        automation_execution,
        "update_run",
        lambda run_id, values, user_id=None, expected_statuses=None, *, tenant_id=None, db_session=None: {"run_id": run_id, **values},
    )
    monkeypatch.setattr(
        automation_execution,
        "get_task",
        lambda *args: {"status": "PAUSED"},
    )
    monkeypatch.setattr(
        automation_execution,
        "update_task",
        lambda task_id, tenant_id, user_id, values, **kwargs: captured.update(values),
    )

    runner_module.AgentAutomationRunner()._finish_run(
        {"run_id": 17, "started_at": datetime.now(timezone.utc)},
        _base_task(),
        "SUCCEEDED",
        {},
    )

    assert captured["status"] == "PAUSED"


def test_scheduled_failure_advances_to_next_occurrence(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    captured = {}
    started_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    monkeypatch.setattr(
        automation_execution,
        "update_run",
        lambda run_id, values, user_id=None, expected_statuses=None, *, tenant_id=None, db_session=None: {"run_id": run_id, **values},
    )
    monkeypatch.setattr(automation_execution, "get_task", lambda *args: None)
    monkeypatch.setattr(
        automation_execution,
        "update_task",
        lambda task_id, tenant_id, user_id, values, **kwargs: captured.update(values),
    )
    task = {
        **_base_task(),
        "schedule_config": {
            "mode": "RECURRING",
            "rule_type": "CRON",
            "timezone": "Asia/Shanghai",
            "start_at": "2020-01-01T09:00:00+08:00",
            "cron_expr": "0 9 * * *",
        },
    }

    runner_module.AgentAutomationRunner()._finish_run(
        {"run_id": 19, "started_at": started_at, "trigger_type": "SCHEDULED"},
        task,
        "FAILED",
        {"error_message": "temporary failure"},
    )

    assert captured["fire_count"] == 1
    assert captured["next_fire_at"] > datetime.now(timezone.utc)
    assert captured["status"] == "ACTIVE"
    assert captured["consecutive_failures"] == 1


def test_manual_run_does_not_consume_scheduled_occurrence(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    captured = {}
    initial_next_fire = datetime.now(timezone.utc) + timedelta(days=2)
    monkeypatch.setattr(
        automation_execution,
        "update_run",
        lambda run_id, values, user_id=None, expected_statuses=None, *, tenant_id=None, db_session=None: {"run_id": run_id, **values},
    )
    monkeypatch.setattr(automation_execution, "get_task", lambda *args: None)
    monkeypatch.setattr(
        automation_execution,
        "update_task",
        lambda task_id, tenant_id, user_id, values, **kwargs: captured.update(values),
    )
    task = {
        **_base_task(),
        "fire_count": 4,
        "consecutive_failures": 2,
        "next_fire_at": initial_next_fire,
        "schedule_config": {
            "mode": "RECURRING",
            "rule_type": "CRON",
            "timezone": "Asia/Shanghai",
            "start_at": "2020-01-01T09:00:00+08:00",
            "cron_expr": "0 9 * * *",
        },
    }

    runner_module.AgentAutomationRunner()._finish_run(
        {
            "run_id": 20,
            "started_at": datetime.now(timezone.utc) - timedelta(seconds=1),
            "trigger_type": "MANUAL",
        },
        task,
        "SUCCEEDED",
        {},
    )

    assert not {"fire_count", "next_fire_at", "status", "consecutive_failures"} & captured.keys()


def test_datetime_helper_covers_fallback_inputs(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    parsed = runner_module._parse_dt("2030-01-01T00:00:00Z")
    fallback = runner_module._parse_dt(None)

    assert parsed == datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert fallback.tzinfo == timezone.utc


@pytest.mark.asyncio
async def test_execute_task_carries_lease_owner_into_active_run(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    runner = runner_module.AgentAutomationRunner()
    captured = {}
    monkeypatch.setattr(runner_module.agent_automation_db, "has_active_run_for_conversation", lambda *args: False)
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "create_run",
        lambda values, user_id, **kwargs: {"run_id": 21, **values},
    )

    async def capture_active_run(run, task):
        captured.update(run)
        return run

    monkeypatch.setattr(runner, "_execute_active_run", capture_active_run)

    result = await runner.execute_task(_base_task(), lease_owner="scheduler-a")

    assert result["_lease_owner"] == "scheduler-a"
    assert captured["_lease_owner"] == "scheduler-a"


@pytest.mark.asyncio
async def test_execute_task_cancels_interrupted_run_and_maps_unexpected_failure(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    runner = runner_module.AgentAutomationRunner()
    canceled = []
    monkeypatch.setattr(runner_module.agent_automation_db, "has_active_run_for_conversation", lambda *args: False)
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "create_run",
        lambda values, user_id, **kwargs: {"run_id": 22, **values},
    )
    monkeypatch.setattr(
        automation_execution,
        "cancel_run",
        lambda *args: canceled.append(args) or {"run_id": 22, "status": "CANCELED"},
    )
    monkeypatch.setattr(runner, "cancel_runtime_run", AsyncMock(side_effect=lambda *args: canceled.append(args)))

    monkeypatch.setattr(automation_execution, "update_run", lambda run_id, values, *a, **k: {"run_id": run_id, **values})
    monkeypatch.setattr(automation_execution, "update_task", lambda *a, **k: {})

    async def interrupt(*args):
        raise asyncio.CancelledError

    monkeypatch.setattr(runner, "_execute_active_run", interrupt)
    with pytest.raises(asyncio.CancelledError):
        await runner.execute_task(_base_task())
    assert len(canceled) == 1
    runtime_run_id, conversation_id, user_id, tenant_id = canceled[0]
    assert len(runtime_run_id) == 32
    assert (conversation_id, user_id, tenant_id) == (100, "user", "tenant")

    async def fail(*args):
        raise RuntimeError("agent failed")

    monkeypatch.setattr(runner, "_execute_active_run", fail)
    monkeypatch.setattr(
        runner,
        "_fail_run",
        lambda run, task, code, message: {
            "status": "FAILED",
            "error_code": code,
            "error_message": message,
        },
    )
    result = await runner.execute_task(_base_task())
    assert result["error_code"] == "AUTOMATION_RUN_FAILED"
    assert result["error_message"] == "agent failed"


def test_repeated_scheduled_failures_pause_task_and_stale_writes_are_discarded(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    runner = runner_module.AgentAutomationRunner()
    captured = {}
    task = {
        **_base_task(),
        "consecutive_failures": 4,
        "schedule_config": {
            "mode": "RECURRING",
            "rule_type": "INTERVAL",
            "timezone": "UTC",
            "start_at": "2020-01-01T00:00:00+00:00",
            "interval_seconds": 60,
        },
    }
    monkeypatch.setattr(
        automation_execution,
        "update_run",
        lambda run_id, values, user_id=None, expected_statuses=None, *, tenant_id=None, db_session=None: {"run_id": run_id, **values},
    )
    monkeypatch.setattr(automation_execution, "get_task", lambda *args: None)
    monkeypatch.setattr(
        automation_execution,
        "update_task",
        lambda task_id, tenant_id, user_id, values, **kwargs: captured.update(values) or values,
    )

    runner._finish_run(
        {"run_id": 23, "started_at": datetime.now(timezone.utc), "trigger_type": "SCHEDULED"},
        task,
        "FAILED",
        {"error_message": "fifth failure"},
    )
    assert captured["consecutive_failures"] == 5
    assert captured["status"] == "PAUSED_BY_SYSTEM"

    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "update_task_if_lock_owner",
        lambda *args: None,
    )
    assert runner._update_task_state(task, {}, "SCHEDULED", "stale-owner") is None



@pytest.mark.asyncio
async def test_runtime_unavailable_during_inspection_fails_without_starting_agent(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    task = _base_task()
    monkeypatch.setattr(runner_module.agent_automation_db, "has_active_run_for_conversation", lambda *_: False)
    inspect = AsyncMock(side_effect=runner_module.RuntimeServiceUnavailableError("Runtime service is unavailable"))
    monkeypatch.setattr(runner_module, "forward_active_run", inspect)
    background = AsyncMock()
    monkeypatch.setattr(runner_module, "forward_tracked_background", background)
    monkeypatch.setattr(
        runner_module.agent_automation_db, "create_run",
        lambda values, _user: {"run_id": 3, **values},
    )
    runner = runner_module.AgentAutomationRunner()
    failed = {"run_id": 3, "status": "FAILED", "error_code": "AUTOMATION_RUN_FAILED"}
    finish = MagicMock(return_value=failed)
    monkeypatch.setattr(runner, "_fail_run", finish)

    assert await runner.execute_task(task) == failed
    run, failed_task, code, message = finish.call_args.args
    assert run["run_id"] == 3
    assert failed_task == task
    assert (code, message) == ("AUTOMATION_RUN_FAILED", "Runtime service is unavailable")
    inspect.assert_awaited_once_with(task["conversation_id"], task["user_id"], task["tenant_id"])


def _stub_run_writes(monkeypatch, runner_module, updates):
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "has_active_run_for_conversation",
        lambda *_scope: False,
    )
    monkeypatch.setattr(
        runner_module.agent_automation_db,
        "create_run",
        lambda run_data, user_id: {
            **run_data,
            "run_id": 12,
            "started_at": datetime.now(timezone.utc),
        },
    )

    def fake_update_run(run_id, values, user_id=None, expected_statuses=None, *, tenant_id=None, db_session=None):
        updates["run"] = {"run_id": run_id, **values}
        return updates["run"]

    def fake_update_task(task_id, tenant_id, user_id, values, **kwargs):
        updates["task"] = {"task_id": task_id, **values}
        return updates["task"]

    monkeypatch.setattr(automation_execution, "update_run", fake_update_run)
    monkeypatch.setattr(automation_execution, "update_task", fake_update_task)


@pytest.mark.asyncio
async def test_runner_reports_deleted_agent_before_capability_validation(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    updates = {}
    _stub_run_writes(monkeypatch, runner_module, updates)
    monkeypatch.setattr(runner_module, "_bound_agent_deleted", lambda agent_id, tenant_id: True)

    async def fail_validate(*args, **kwargs):
        raise AssertionError("Deleted Agent must fail before capability validation")

    monkeypatch.setattr(runner_module, "validate_bindings_available", fail_validate)

    run = await runner_module.AgentAutomationRunner().execute_task(_base_task())

    assert run["status"] == "FAILED"
    assert run["error_code"] == "AUTOMATION_AGENT_DELETED"
    assert run["error_message"] == "The agent bound to this task has been deleted."
    assert updates["task"]["last_run_status"] == "FAILED"


@pytest.mark.asyncio
async def test_runner_detects_agent_deleted_while_snapshot_is_prepared(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    updates = {}
    _stub_run_writes(monkeypatch, runner_module, updates)
    # The Agent survives the entry check but is deleted before the snapshot read.
    checks = iter([False, True])
    monkeypatch.setattr(runner_module, "_bound_agent_deleted", lambda agent_id, tenant_id: next(checks))

    async def fake_validate_bindings_available(*args, **kwargs):
        return {"available": True, "unavailable_bindings": []}

    monkeypatch.setattr(runner_module, "validate_bindings_available", fake_validate_bindings_available)

    run = await runner_module.AgentAutomationRunner().execute_task(_base_task())

    assert run["status"] == "FAILED"
    assert run["error_code"] == "AUTOMATION_AGENT_DELETED"


@pytest.mark.asyncio
async def test_runner_keeps_workbench_error_when_agent_is_not_deleted(monkeypatch):
    runner_module = _load_runner_with_stubs(monkeypatch)
    updates = {}
    _stub_run_writes(monkeypatch, runner_module, updates)
    monkeypatch.setattr(runner_module, "_bound_agent_deleted", lambda agent_id, tenant_id: False)

    async def fake_validate_bindings_available(*args, **kwargs):
        return {"available": True, "unavailable_bindings": []}

    monkeypatch.setattr(runner_module, "validate_bindings_available", fake_validate_bindings_available)
    monkeypatch.setattr(
        runner_module, "get_conversation",
        lambda *args, **kwargs: {
            "selected_model_id": 102,
            "workbench_config": {"mode": "generic_chat"},
            "workbench_config_version": 3,
        },
    )
    task = {
        **_base_task(),
        "runtime_snapshot": {
            workbench_mounts.WORKBENCH_EXECUTION_KEY: {
                "config": {"mode": "generic_chat"}, "version": 0,
            },
        },
    }

    run = await runner_module.AgentAutomationRunner().execute_task(task)

    assert run["status"] == "FAILED"
    assert run["error_code"] == "WORKBENCH_CONFIG_UNAVAILABLE"


def test_bound_agent_deleted_query_targets_owned_draft_rows(monkeypatch):
    from infrastructure.rdb import automation_agent_identity

    captured = {}

    class FakeScalars:
        def all(self):
            return ["Y"]

    class FakeResult:
        def scalars(self):
            return FakeScalars()

    class FakeSession:
        def execute(self, statement):
            captured["statement"] = statement
            return FakeResult()

    @contextmanager
    def fake_get_db_session():
        yield FakeSession()

    monkeypatch.setattr(automation_agent_identity, "get_db_session", fake_get_db_session)

    assert automation_agent_identity.bound_agent_deleted(2, "tenant") is True
    sql = str(captured["statement"].compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    ))
    assert "agent_id = 2" in sql and "version_no = 0" in sql
    assert "tenant_id IN ('tenant'" in sql
    assert "delete_flag" in sql
