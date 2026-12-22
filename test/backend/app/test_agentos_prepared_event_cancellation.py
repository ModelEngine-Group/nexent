# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Preserve event order when cancelling a persistent AgentOS producer."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest

from infrastructure.redis.agent_events import JOURNAL_BATCH_SIZE, AsyncRunJournal
from runtime.agentos.prepared import run as prepared_run


@pytest.mark.parametrize("cancel_count", [1, 3])
@pytest.mark.parametrize("count", [1, 2, JOURNAL_BATCH_SIZE + 1], ids=["single", "batch", "split"])
@pytest.mark.asyncio
async def test_event_write_settles_before_cancelled_producer_appends_metrics(monkeypatch, cancel_count, count):
    started = asyncio.Event()
    release = asyncio.Event()
    committed = []
    journal = AsyncRunJournal("tenant", "user", 1, "a" * 32)
    events = prepared_run._RunEventWriter(journal, journal.run_id)
    metrics = Mock()
    metrics.finish.return_value = {"tokens": 5}

    async def controlled_commit(self, first_index, chunks):
        started.set()
        await release.wait()
        committed.extend((first_index + i, json.loads(frame.split("data: ", 1)[1])) for i, frame in enumerate(chunks))

    monkeypatch.setattr(AsyncRunJournal, "_execute_batch", controlled_commit)

    async def producer():
        try:
            await events.write_snapshot(['{"type":"plan"}'] * count, history=None)
        finally:
            await events.finish(metrics)

    writer = asyncio.create_task(producer())
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        for _ in range(cancel_count):
            writer.cancel()
            await asyncio.sleep(0)
        assert not writer.done()
        assert not committed
        metrics.finish.assert_not_called()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(writer, timeout=2)

    # Cancellation stops before the next batch. Metrics follow the confirmed prefix.
    accepted = min(count, JOURNAL_BATCH_SIZE)
    assert committed[:-1] == [(i, {"type": "plan"}) for i in range(1, accepted + 1)]
    assert committed[-1] == (accepted + 1, {"type": "turn_metrics_pending", "content": {"tokens": 5}})
    metrics.finish.assert_called_once_with()


@pytest.mark.asyncio
async def test_event_write_failure_is_propagated_without_retry(monkeypatch):
    commit = AsyncMock(side_effect=RuntimeError("journal unavailable"))
    monkeypatch.setattr(AsyncRunJournal, "_execute_batch", commit)
    journal = AsyncRunJournal("tenant", "user", 1, "a" * 32)
    events = prepared_run._RunEventWriter(journal, journal.run_id)
    metrics = Mock()
    with pytest.raises(RuntimeError, match="journal unavailable"):
        await events.append("agentos_observer", {"type": "plan"})
    await events.finish(metrics)
    commit.assert_awaited_once()
    metrics.finish.assert_not_called()
