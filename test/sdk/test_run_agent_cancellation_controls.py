# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Stopping a consumer must not wait for an unresponsive provider worker."""

import asyncio
import importlib
import threading
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from nexent.core.agents.contracts.config import AgentConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.concurrency import LanePolicy, ThreadManager
from nexent.core.utils.observer import MessageObserver


@pytest.mark.asyncio
async def test_stop_signal_closes_consumer_before_blocked_worker_finishes(monkeypatch):
    module = importlib.import_module("nexent.core.agents.orchestration.entry")
    entered, release = threading.Event(), threading.Event()

    def provider_worker(_run_info):
        entered.set()
        release.wait(5)

    monkeypatch.setattr(module, "agent_run_thread", provider_worker)
    manager = ThreadManager("cancel-controls-ut", {"agent-run": LanePolicy(
        name="agent-run", max_workers=1, max_queue_size=1, cancel_grace_seconds=0.1,
        shutdown_grace_seconds=1)})
    manager.start()
    info = AgentRunInfo(query="fixture", model_config_list=[],
                        agent_config=AgentConfig(name="fixture", description="", tools=[], model_name="fixture"),
                        observer=MessageObserver(lang="en"), history=[], stop_event=threading.Event())

    async def consume():
        return [event async for event in module.agent_run(info, thread_manager=manager)]

    task = asyncio.create_task(consume())
    try:
        async with asyncio.timeout(1):
            while not entered.is_set():
                await asyncio.sleep(0.01)
        info.stop_event.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1)
        assert not release.is_set()
        assert info.cancellation_scope.cancelled
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await manager.shutdown(timeout=2)


@pytest.mark.asyncio
async def test_batches_flush_available_messages_and_drain_last_snapshot_without_pacing(monkeypatch):
    module = importlib.import_module("nexent.core.agents.orchestration.entry")
    future = Future()
    execution = SimpleNamespace(future=future, execution_id="test")
    observer = Mock()
    observer.get_cached_message.side_effect = [["first"], [str(i) for i in range(33)]]
    info = SimpleNamespace(observer=observer, stop_event=threading.Event(), cancellation_scope=Mock())
    sleeps = []

    async def sleep(delay):
        sleeps.append(delay)
        future.set_result(None)

    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    stream = module.agent_run(info, thread_manager=Mock(), execution=execution, deferred_run=Mock(), batch_size=32)
    assert await anext(stream) == ["first"]
    assert not sleeps
    assert [batch async for batch in stream] == [[str(i) for i in range(32)], ["32"]]
    assert sleeps == [0]


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [0, -1, 1.5, True])
async def test_invalid_batch_size_fails_before_worker_admission(size):
    module = importlib.import_module("nexent.core.agents.orchestration.entry")
    manager = Mock()
    with pytest.raises(ValueError, match="batch_size"):
        await anext(module.agent_run(Mock(), thread_manager=manager, batch_size=size))
    manager.submit.assert_not_called()
