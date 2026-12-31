# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Pin Runtime ownership of the compaction outbox worker and its database."""

from unittest.mock import AsyncMock, call
from zoneinfo import ZoneInfo

import pytest

from runtime import compaction_monitoring as compaction


@pytest.fixture
def components(mocker):
    mocker.patch.object(compaction, "OPS_MONITORING_ENABLED", True)
    mocker.patch.object(compaction, "OPS_MONITORING_TIMEZONE", "Asia/Shanghai")
    engine = mocker.patch.object(compaction, "monitoring_engine")
    store = mocker.patch.object(compaction, "BatchStore")
    worker = mocker.patch.object(compaction, "start_worker")
    worker.return_value.shutdown = AsyncMock()
    return engine, store, worker


async def test_compaction_disabled_does_not_open_database(components, mocker):
    engine, store, worker = components
    mocker.patch.object(compaction, "OPS_MONITORING_ENABLED", False)
    async with compaction.compaction_outbox_lifespan():
        engine.assert_not_called()
    store.assert_not_called()
    worker.assert_not_called()


async def test_worker_startup_failure_disposes_database(components):
    engine, _, worker = components
    worker.side_effect = RuntimeError("worker unavailable")
    with pytest.raises(RuntimeError, match="worker unavailable"):
        async with compaction.compaction_outbox_lifespan():
            pytest.fail("Failed startup must not enter the serving context")
    engine.return_value.dispose.assert_called_once()
    worker.return_value.shutdown.assert_not_awaited()


async def test_dispatch_retries_after_error_and_stops_before_dispose(components, mocker, caplog):
    engine, store, worker = components
    dispatch = mocker.patch.object(
        compaction, "dispatch_compaction", side_effect=[RuntimeError("storage unavailable"), True, False],
    )
    cancelled = mocker.Mock()
    cancelled.wait.side_effect = [False, False, False, True]
    cancelled.is_set.side_effect = [False, False, False, True]
    lifecycle = mocker.Mock()
    lifecycle.attach_mock(worker.return_value.shutdown, "shutdown")
    lifecycle.attach_mock(engine.return_value.dispose, "dispose")

    async with compaction.compaction_outbox_lifespan():
        store.assert_called_once_with(engine.return_value)
        name, run = worker.call_args.args
        assert name == "monitoring-compaction-outbox"
        run(cancelled)
        assert dispatch.call_args_list == [call(store.return_value, ZoneInfo("Asia/Shanghai"))] * 3
        assert cancelled.wait.call_args_list == [call(1)] * 4
        assert "Compaction outbox handoff failed error=RuntimeError" in caplog.text
        assert lifecycle.mock_calls == []

    assert lifecycle.mock_calls == [call.shutdown(timeout=8), call.dispose()]
