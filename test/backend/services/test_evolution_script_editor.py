# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Limits apply inside the model loop, not only between editor invocations."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from management.services.evolution import runner, script_editor


def context():
    return SimpleNamespace(inputs=SimpleNamespace(tools=["read"], tool_args={"offset": 8}, tool_name="read_file"),
                           context=SimpleNamespace(add_messages=AsyncMock()), extra={})


@pytest.mark.asyncio
async def test_partial_write_repeated_reads_and_total_ceiling(tmp_path):
    target = tmp_path / "fee.py"
    target.write_text("print(1)")
    budget = script_editor.ScriptBudget(target)
    ctx = context()
    target.write_text("print(")
    await budget.after_tool_call(ctx)
    for _ in range(2):
        await budget.after_tool_call(ctx)
    await budget.before_model_call(ctx)
    assert ctx.inputs.tools and not budget.stalled
    await budget.after_tool_call(ctx)
    await budget.before_model_call(ctx)
    assert not ctx.inputs.tools and budget.stalled
    for _ in range(10):
        await budget.before_model_call(ctx)
    with pytest.raises(ValueError, match="script_edit_limit"):
        await budget.before_model_call(ctx)
    assert budget.turns == 12


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["repair", "bad_json", "invalid", "timeout", "stalled", "failure"])
async def test_native_repair_is_bounded_and_cleanup_always_runs(tmp_path, monkeypatch, mode):
    from management.services.evolution.jiuwen import edit_script

    script = dict(component="skill_script", binding_id=4, skill_id=3,
                  field_path="scripts/fee.py", name="billing", value="print(1)")
    calls = []
    cleanup = AsyncMock()

    def factory(*, extra_rails, workspace, declared_write_paths, **kwargs):
        budget, = extra_rails
        path = workspace / declared_write_paths[0]

        async def invoke(inputs, **kwargs):
            ctx = context()
            await budget.before_model_call(ctx)
            calls.append(inputs["_host_max_iterations"])
            if mode == "timeout":
                await asyncio.sleep(5)
            if len(calls) == 1:
                path.write_text("import os" if mode == "invalid" else "print(2)")
                await budget.after_tool_call(ctx)
                if mode == "stalled":
                    path.write_text("print(1)")
                    await budget.after_tool_call(ctx)
                if mode == "failure":
                    return '{"status":"failed"}'
                return "not JSON"
            assert ctx.inputs.tools is None
            return "invalid" if mode == "bad_json" else '{"status":"succeeded"}'

        return SimpleNamespace(card=None, invoke=invoke, cleanup_task_resources=cleanup)

    monkeypatch.setattr(script_editor.native, "create_action_execution_agent", factory)
    if mode == "timeout":
        monkeypatch.setattr(script_editor, "TIMEOUT", 0.01)
    run = edit_script(tmp_path, script, [], {"diagnosis_fields": [script]}, "ref", "fix", "behavior", lambda: None)
    if mode == "repair":
        assert await run == (script, "print(2)", "fix")
    else:
        reason = {"timeout": "script_edit_timeout", "stalled": "script_edit_stalled"}.get(mode, "script_edit_failed")
        with pytest.raises(ValueError, match=reason):
            await run
    assert calls == ([12] if mode in {"timeout", "stalled", "failure"} else [12, 11])
    cleanup.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancel_waits_for_editor_cleanup(monkeypatch):
    from nexent.core import concurrency

    completed = []

    async def edit():
        try:
            await asyncio.sleep(20)
            completed.append("late")
        finally:
            await asyncio.sleep(0)
            completed.append("closed")

    poll = AsyncMock(return_value=True)
    monkeypatch.setattr(concurrency, "run_blocking", poll)
    with pytest.raises(ValueError, match="cancelled"):
        await runner._until_cancelled(edit(), 1, "tenant")
    assert completed == ["closed"]
    assert poll.await_args.args[2:] == ("tenant", 1)
