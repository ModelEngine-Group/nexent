# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Preserve event order when cancelling a persistent AgentOS producer."""

import asyncio
from unittest.mock import Mock

import pytest

from runtime.agentos import prepared_run


@pytest.mark.parametrize("cancel_count", [1, 3])
@pytest.mark.asyncio
async def test_event_write_settles_before_cancelled_producer_appends_metrics(monkeypatch, cancel_count):
    started = asyncio.Event()
    release = asyncio.Event()
    journal = Mock()

    async def controlled_io(_name, callback, *args):
        started.set()
        await release.wait()
        callback(*args)

    monkeypatch.setattr(prepared_run, "_control_io", controlled_io)

    async def producer():
        try:
            await prepared_run._append_event(journal, 1, "agentos_observer", {"type": "plan"})
        finally:
            journal.append(2, "metrics")

    writer = asyncio.create_task(producer())
    try:
        await started.wait()
        for _ in range(cancel_count):
            writer.cancel()
            await asyncio.sleep(0)
        # Final metrics must not overtake an accepted but unfinished event write.
        assert not writer.done()
        assert journal.append.call_count == 0
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await writer
    assert [call.args[0] for call in journal.append.call_args_list] == [1, 2]


@pytest.mark.asyncio
async def test_event_write_failure_is_propagated_without_retry(monkeypatch):
    async def failing_io(*_args):
        raise RuntimeError("journal unavailable")

    monkeypatch.setattr(prepared_run, "_control_io", failing_io)
    journal = Mock()
    with pytest.raises(RuntimeError, match="journal unavailable"):
        await prepared_run._append_event(journal, 1, "agentos_observer", {"type": "plan"})
    journal.append.assert_not_called()
