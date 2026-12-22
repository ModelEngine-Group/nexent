# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise prepared event batching across execution facts, metrics and failure."""

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from redis.exceptions import TimeoutError as RedisTimeoutError

from runtime.agentos.prepared import run as prepared_run
from test.backend.app.test_agentos_prepared_run import ACTOR, payload, runtime  # noqa: F401


@pytest.mark.asyncio
async def test_ready_frames_flush_before_facts_and_terminal(runtime, payload, monkeypatch):
    journal = runtime.journal.return_value
    order = []
    frame = '{"type":"thought","content":"step"}'
    started = datetime(2026, 12, 18, 8, tzinfo=timezone.utc)

    async def append(index, data):
        order.append((index, [data]))

    async def append_batch(index, frames):
        order.append((index, frames))

    journal.append.side_effect = append
    journal.append_batch.side_effect = append_batch
    journal.repair_terminal.side_effect = lambda status: order.append(status)

    async def source(info, *, thread_manager, batch_size):
        assert batch_size == 32
        info.run_timing = SimpleNamespace(execution_started_at=started)
        history = info.observer.execution_history
        key = history.register("agent-owner", {"OUTPUT": "result"})
        record = history.get(key)
        fact = json.dumps({
            "type": "execution_result", "content": {"execution_key": key},
            "invocation_id": "invoke-1", "tool_call_id": "tool-1", "step_id": "step-1",
        })
        yield [frame, frame, fact, frame, frame]
        assert record.reference.endswith("/execution:3")
        assert [index for index, _ in order] == [1, 3, 4]
        record.summary = "summary"
        record.model_view = {"text": "updated"}
        # Replaying an already bound fact must not consume another cursor.
        yield [fact, '{"type":"final_answer","content":"done"}']

    monkeypatch.setattr(prepared_run, "agent_run", source)
    await prepared_run.start_prepared_run(payload, ACTOR)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)
    assert order[-1] == "completed"
    assert [(i, len(frames)) for i, frames in order[:-1]] == [(1, 2), (3, 1), (4, 2), (6, 1), (7, 1), (8, 1)]
    assert "agentos_execution_fact" in order[1][1][0]
    fact_data = json.loads(order[1][1][0].split("data: ", 1)[1])
    assert (fact_data["invocation_id"], fact_data["tool_call_id"], fact_data["step_id"]) == (
        "invoke-1", "tool-1", "step-1",
    )
    assert "final_answer" in order[3][1][0]
    pending = json.loads(order[4][1][0].split("data: ", 1)[1])
    assert pending["type"] == "turn_metrics_pending"
    assert pending["content"]["ops_compaction_scope"] == {
        "agent_id": payload.resource.agent_id,
        "execution_started_at": started.isoformat(),
    }
    assert json.loads(order[5][1][0].split("data: ", 1)[1]) == {
        "fact_sequence": 3, "summary": "summary", "model_view": {"text": "updated"},
    }


@pytest.mark.asyncio
async def test_unchanged_fact_has_no_synthetic_metadata_or_summary(runtime, payload, monkeypatch):
    journal = runtime.journal.return_value

    async def source(info, **options):
        key = info.observer.execution_history.register("agent-owner", {"OUTPUT": "result"})
        yield [json.dumps({"type": "execution_result", "content": {"execution_key": key}})]

    monkeypatch.setattr(prepared_run, "agent_run", source)
    await prepared_run.start_prepared_run(payload, ACTOR)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)
    fact, metrics = journal.append.await_args_list
    assert fact.args[0] == 1 and "agentos_execution_fact" in fact.args[1]
    assert json.loads(fact.args[1].split("data: ", 1)[1]) == {"content": "<OUTPUT>result</OUTPUT>"}
    assert metrics.args[0] == 2 and "turn_metrics_pending" in metrics.args[1]
    journal.append_batch.assert_not_awaited()
    journal.repair_terminal.assert_awaited_once_with("completed")


@pytest.mark.asyncio
async def test_unconfirmed_batch_stops_snapshot_without_guessing_next_cursor(runtime, payload, monkeypatch):
    journal = runtime.journal.return_value
    journal.append_batch.side_effect = RedisTimeoutError("timeout")
    consumed = Mock()

    async def source(info, **options):
        yield ['{"type":"thought"}', '{"type":"final_answer","content":"done"}']
        consumed()
        yield ['{"type":"thought"}']

    monkeypatch.setattr(prepared_run, "agent_run", source)
    await prepared_run.start_prepared_run(payload, ACTOR)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)
    consumed.assert_not_called()
    journal.append_batch.assert_awaited_once()
    journal.append.assert_not_awaited()
    journal.repair_terminal.assert_awaited_once_with("failed")
    runtime.finish.assert_called_once_with(runtime.begin.call_args.args[0], "failed")


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["not JSON", "[]", '{"type":"skill_artifact","content":"/local/file"}'])
async def test_invalid_event_preserves_only_the_valid_prefix(runtime, payload, monkeypatch, invalid):
    journal = runtime.journal.return_value

    async def source(info, **options):
        yield ['{"type":"thought","content":"first"}', invalid, '{"type":"thought","content":"last"}']

    monkeypatch.setattr(prepared_run, "agent_run", source)
    await prepared_run.start_prepared_run(payload, ACTOR)
    await asyncio.wait_for(asyncio.gather(*runtime.tasks), timeout=2)
    first, metrics = journal.append.await_args_list
    assert first.args == (1, 'event: agentos_observer\ndata: {"type":"thought","content":"first"}\n\n')
    assert metrics.args[0] == 2 and "turn_metrics_pending" in metrics.args[1]
    journal.append_batch.assert_not_awaited()
    journal.repair_terminal.assert_awaited_once_with("failed")
