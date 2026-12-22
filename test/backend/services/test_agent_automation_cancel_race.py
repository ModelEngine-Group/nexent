# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""A losing cancellation must neither stop the conversation nor rewrite task state."""

from infrastructure.rdb import automation_execution
from unittest.mock import Mock, AsyncMock

import pytest

from management.services.automation import service


@pytest.mark.parametrize("winner", ["SUCCEEDED", "FAILED", "TIMEOUT", "CANCELED"])
async def test_losing_cancel_returns_current_terminal_without_side_effects(monkeypatch, winner):
    active = dict(run_id=1, task_id=2, conversation_id=3, status="RUNNING", runtime_run_id="a" * 32)
    terminal = {**active, "status": winner}
    monkeypatch.setattr(automation_execution, "get_run", Mock(side_effect=[active, terminal]))
    from management.services.automation import runner
    monkeypatch.setattr(runner.agent_automation_runner, "cancel_run_by_user", Mock(return_value=(terminal, False)))
    update = Mock()
    monkeypatch.setattr(automation_execution, "update_task", update)
    facade = service.AgentAutomationFacade()
    monkeypatch.setattr(facade, "get_task", Mock(return_value={"task_id": 2}))
    stop = AsyncMock()
    monkeypatch.setattr(runner.agent_automation_runner, "cancel_runtime_run", stop)
    assert await facade.cancel_run(1, "tenant", "owner") == terminal
    stop.assert_not_called()
    update.assert_not_called()


async def test_winning_cancel_persists_before_stopping(monkeypatch):
    active = dict(run_id=1, task_id=2, conversation_id=3, status="RUNNING", runtime_run_id="a" * 32)
    monkeypatch.setattr(automation_execution, "get_run", lambda *a: active)
    events = []

    from management.services.automation import runner

    def cancel(*args):
        events.extend(["persist", "summary"])
        return {**active, "status": "CANCELED"}, True

    monkeypatch.setattr(runner.agent_automation_runner, "cancel_run_by_user", cancel)
    facade = service.AgentAutomationFacade()
    monkeypatch.setattr(facade, "get_task", Mock(return_value={"task_id": 2}))
    stop = AsyncMock(side_effect=lambda *a: events.append("stop"))
    monkeypatch.setattr(runner.agent_automation_runner, "cancel_runtime_run", stop)
    assert (await facade.cancel_run(1, "tenant", "owner"))["status"] == "CANCELED"
    assert events == ["persist", "summary", "stop"]
