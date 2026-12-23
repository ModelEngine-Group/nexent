# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit contracts for the shared system configuration refresh component."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.exc import OperationalError

from test.backend.configuration.test_catalog import EXPECTED_DEFAULTS


def _runtime(**overrides):
    from infrastructure.system_configuration.runtime import SystemConfigurationRuntime

    return SystemConfigurationRuntime(**overrides)


async def test_refresh_rejects_invalid_snapshot_and_retains_last_valid_value():
    loads = [dict(EXPECTED_DEFAULTS), {"MAX_TENANT_COUNT": 1}]
    loader = AsyncMock(side_effect=loads)
    runtime = _runtime(loader=loader)

    assert await runtime.refresh() is True
    assert await runtime.refresh() is False
    assert runtime.get_snapshot().to_dict() == EXPECTED_DEFAULTS


async def test_refresh_database_timeout_retains_snapshot_and_retries():
    loader = AsyncMock(
        side_effect=[
            dict(EXPECTED_DEFAULTS),
            OperationalError("SELECT", {}, RuntimeError("statement timeout")),
            {**EXPECTED_DEFAULTS, "MAX_TENANT_COUNT": 7},
        ]
    )
    runtime = _runtime(loader=loader)

    assert await runtime.refresh() is True
    assert await runtime.refresh() is False
    assert runtime.get_snapshot().to_dict() == EXPECTED_DEFAULTS
    assert await runtime.refresh() is True
    assert runtime.get_snapshot().get("MAX_TENANT_COUNT") == 7
    assert loader.await_count == 3


async def test_getter_is_local_and_does_not_call_loader_or_redis():
    loader = AsyncMock(return_value=dict(EXPECTED_DEFAULTS))
    redis_factory = AsyncMock()
    runtime = _runtime(loader=loader, redis_factory=redis_factory)
    await runtime.refresh()
    loader.reset_mock()
    redis_factory.reset_mock()

    snapshot = runtime.get_snapshot()

    assert snapshot.get("MAX_TENANT_COUNT") == 100
    loader.assert_not_called()
    redis_factory.assert_not_called()


def test_getter_fails_when_no_valid_snapshot_exists():
    from infrastructure.system_configuration.runtime import ConfigurationNotReadyError

    runtime = _runtime(loader=AsyncMock())

    with pytest.raises(ConfigurationNotReadyError):
        runtime.get_snapshot()


async def test_concurrent_refreshes_are_serialized_and_latest_database_value_wins():
    active = 0
    maximum_active = 0
    calls = 0

    async def loader():
        nonlocal active, maximum_active, calls
        active += 1
        maximum_active = max(maximum_active, active)
        calls += 1
        await asyncio.sleep(0.01)
        active -= 1
        return {**EXPECTED_DEFAULTS, "MAX_TENANT_COUNT": calls}

    runtime = _runtime(loader=loader)

    await asyncio.gather(*(runtime.refresh() for _ in range(5)))

    assert maximum_active == 1
    assert runtime.get_snapshot().get("MAX_TENANT_COUNT") == 5


async def test_poll_coalesces_notifications_and_ignores_message_values():
    from infrastructure.system_configuration.runtime import CONFIGURATION_CHANNEL

    loader = AsyncMock(return_value={**EXPECTED_DEFAULTS, "MAX_TENANT_COUNT": 7})
    runtime = _runtime(loader=loader)
    messages = [
        {"channel": CONFIGURATION_CHANNEL, "data": "stale-values-and-revision"},
        {"channel": CONFIGURATION_CHANNEL, "data": "duplicate"},
    ]
    pubsub = Mock(spec=["subscribe", "get_message", "close"])
    pubsub.get_message = AsyncMock(side_effect=[messages[0], messages[1], None])

    await runtime.poll_once(pubsub)

    assert loader.await_count == 1
    assert runtime.get_snapshot().get("MAX_TENANT_COUNT") == 7


async def test_start_loads_before_and_after_subscription_and_stop_closes_resources():
    loader = AsyncMock(return_value=dict(EXPECTED_DEFAULTS))
    pubsub = Mock(spec=["subscribe", "get_message", "close"])
    pubsub.subscribe = AsyncMock()

    async def pending_message(**_kwargs):
        await asyncio.Future()

    pubsub.get_message = AsyncMock(side_effect=pending_message)
    pubsub.close = AsyncMock()
    redis = Mock(spec=["pubsub", "aclose"])
    redis.pubsub = Mock(return_value=pubsub)
    redis.aclose = AsyncMock()
    runtime = _runtime(loader=loader, redis_factory=lambda: redis, normal_interval=0.01)

    await runtime.start()
    await asyncio.sleep(0)
    await runtime.stop()

    assert loader.await_count == 2
    pubsub.subscribe.assert_awaited_once()
    pubsub.close.assert_awaited_once()
    redis.aclose.assert_awaited_once()


async def test_reconnect_subscribes_again_and_refreshes_database():
    loader = AsyncMock(return_value=dict(EXPECTED_DEFAULTS))
    pubsub = Mock(spec=["subscribe", "get_message", "close"])
    pubsub.subscribe = AsyncMock()

    async def pending_message(**_kwargs):
        await asyncio.Future()

    pubsub.get_message = AsyncMock(side_effect=pending_message)
    pubsub.close = AsyncMock()
    redis = Mock(spec=["pubsub", "aclose"])
    redis.pubsub = Mock(return_value=pubsub)
    redis.aclose = AsyncMock()
    redis_factory = Mock(side_effect=[RuntimeError("redis unavailable"), redis])
    runtime = _runtime(
        loader=loader,
        redis_factory=redis_factory,
        disconnected_interval=0.001,
    )
    await runtime.start()
    for _ in range(20):
        if redis_factory.call_count >= 2 and pubsub.subscribe.await_count:
            break
        await asyncio.sleep(0.001)
    await runtime.stop()

    assert redis_factory.call_count >= 2
    assert loader.await_count >= 3
    pubsub.subscribe.assert_awaited_once()


async def test_pubsub_close_failure_still_closes_redis_client():
    runtime = _runtime(loader=AsyncMock())
    pubsub = Mock()
    pubsub.aclose = AsyncMock(side_effect=ConnectionError("close failed")
    )
    redis = Mock()
    redis.aclose = AsyncMock()
    runtime._pubsub = pubsub
    runtime._redis = redis

    await runtime._close_connection()

    pubsub.aclose.assert_awaited_once_with()
    redis.aclose.assert_awaited_once_with()


async def test_reconnect_continues_after_pubsub_close_failure():
    loader = AsyncMock(return_value=dict(EXPECTED_DEFAULTS))
    pubsub = Mock(spec=["subscribe", "get_message", "aclose"])
    pubsub.subscribe = AsyncMock()
    pubsub.get_message = AsyncMock(side_effect=ConnectionError("lost connection"))
    pubsub.aclose = AsyncMock(side_effect=ConnectionError("close failed"))
    redis = Mock(spec=["pubsub", "aclose"])
    redis.pubsub = Mock(return_value=pubsub)
    redis.aclose = AsyncMock()
    redis_factory = Mock(side_effect=[redis, redis])
    runtime = _runtime(
        loader=loader,
        redis_factory=redis_factory,
        disconnected_interval=0.001,
    )

    task = asyncio.create_task(runtime._run())
    for _ in range(30):
        if redis_factory.call_count >= 2:
            break
        await asyncio.sleep(0.001)

    assert redis_factory.call_count >= 2
    assert not task.done()
    await runtime.stop()
    assert pubsub.aclose.await_count >= 1
    assert redis.aclose.await_count >= 1


async def test_stop_suppresses_task_failure_and_closes_resources():
    runtime = _runtime(loader=AsyncMock())
    pubsub = Mock()
    pubsub.aclose = AsyncMock(side_effect=ConnectionError("close failed")
    )
    redis = Mock()
    redis.aclose = AsyncMock()
    runtime._pubsub = pubsub
    runtime._redis = redis

    async def fail():
        raise ConnectionError("task failed")

    runtime._task = asyncio.create_task(fail())
    await asyncio.sleep(0)

    await runtime.stop()

    assert runtime._task is None
    assert runtime._pubsub is None
    assert runtime._redis is None
    pubsub.aclose.assert_awaited_once_with()
    redis.aclose.assert_awaited_once_with()


async def test_start_replaces_an_already_finished_refresh_task():
    loader = AsyncMock(return_value=dict(EXPECTED_DEFAULTS))
    runtime = _runtime(loader=loader, disconnected_interval=0.001)
    previous = asyncio.create_task(asyncio.sleep(0))
    await previous
    runtime._task = previous

    await runtime.start()

    assert runtime._task is not previous
    assert not runtime._task.done()
    await runtime.stop()


async def test_changed_snapshot_notifies_listeners_with_previous_and_current():
    loader = AsyncMock(
        side_effect=[
            dict(EXPECTED_DEFAULTS),
            {**EXPECTED_DEFAULTS, "MAX_TENANT_COUNT": 7},
        ]
    )
    runtime = _runtime(loader=loader)
    calls = []
    runtime.add_listener(
        lambda previous, current: calls.append(
            (previous.get("MAX_TENANT_COUNT") if previous else None,
             current.get("MAX_TENANT_COUNT"))
        )
    )

    assert await runtime.refresh() is True
    assert await runtime.refresh() is True

    assert calls == [(None, 100), (100, 7)]


async def test_unchanged_snapshot_does_not_notify_listeners():
    loader = AsyncMock(return_value=dict(EXPECTED_DEFAULTS))
    runtime = _runtime(loader=loader)
    listener = Mock()
    runtime.add_listener(listener)

    await runtime.refresh()
    await runtime.refresh()

    listener.assert_called_once()


async def test_listeners_run_serially_and_one_failure_does_not_skip_the_next(caplog):
    loader = AsyncMock(return_value=dict(EXPECTED_DEFAULTS))
    runtime = _runtime(loader=loader)
    calls = []

    async def slow_listener(_previous, _current):
        calls.append("slow-start")
        await asyncio.sleep(0)
        calls.append("slow-end")

    def failing_listener(_previous, _current):
        calls.append("failure")
        raise RuntimeError("listener failed")

    def final_listener(_previous, _current):
        calls.append("final")

    runtime.add_listener(slow_listener)
    runtime.add_listener(failing_listener)
    runtime.add_listener(final_listener)

    with caplog.at_level("ERROR"):
        assert await runtime.refresh() is True

    assert calls == ["slow-start", "slow-end", "failure", "final"]
    assert runtime.get_snapshot().to_dict() == EXPECTED_DEFAULTS
    assert "System configuration listener failed" in caplog.text


async def test_unsubscribe_removes_only_the_registered_listener():
    loader = AsyncMock(
        side_effect=[
            dict(EXPECTED_DEFAULTS),
            {**EXPECTED_DEFAULTS, "MAX_TENANT_COUNT": 7},
        ]
    )
    runtime = _runtime(loader=loader)
    removed = Mock()
    retained = Mock()
    unsubscribe = runtime.add_listener(removed)
    runtime.add_listener(retained)

    unsubscribe()
    await runtime.refresh()

    removed.assert_not_called()
    retained.assert_called_once()


async def test_failed_listener_is_retried_on_later_refreshes_and_recovers(caplog):
    loader = AsyncMock(return_value=dict(EXPECTED_DEFAULTS))
    runtime = _runtime(loader=loader)
    attempts = []

    def flaky_listener(previous, current):
        attempts.append(previous)
        if len(attempts) < 3:
            raise RuntimeError("listener failed")

    runtime.add_listener(flaky_listener)

    with caplog.at_level("ERROR"):
        assert await runtime.refresh() is True
        assert runtime.listener_failures == {flaky_listener.__qualname__: 1}
        assert await runtime.refresh() is True
        assert runtime.listener_failures == {flaky_listener.__qualname__: 2}
        assert await runtime.refresh() is True

    assert len(attempts) == 3
    assert attempts[0] is None
    assert runtime.listener_failures == {}


async def test_failed_listener_retries_are_bounded_until_the_next_change(monkeypatch):
    from infrastructure.system_configuration import runtime as runtime_module

    loader = AsyncMock(
        side_effect=[dict(EXPECTED_DEFAULTS)] * 6
        + [{**EXPECTED_DEFAULTS, "MAX_TENANT_COUNT": 7}]
    )
    runtime = _runtime(loader=loader, max_listener_retries=2)
    monkeypatch.setattr(runtime_module, "_process_runtime", runtime)
    attempts = []

    def always_failing(previous, current):
        attempts.append(current.get("MAX_TENANT_COUNT"))
        raise RuntimeError("listener failed")

    runtime.add_listener(always_failing)

    for _ in range(6):
        assert await runtime.refresh() is True

    assert attempts == [100, 100, 100]
    assert runtime.listener_failures == {always_failing.__qualname__: 3}
    assert runtime_module.get_configuration_listener_failures() == {
        always_failing.__qualname__: 3
    }

    assert await runtime.refresh() is True
    assert attempts[-1] == 7
    assert runtime.listener_failures == {always_failing.__qualname__: 1}


async def test_registration_before_first_snapshot_receives_it_when_ready(monkeypatch):
    from infrastructure.system_configuration import runtime as runtime_module

    loader = AsyncMock(return_value=dict(EXPECTED_DEFAULTS))
    runtime = _runtime(loader=loader)
    monkeypatch.setattr(runtime_module, "_process_runtime", runtime)
    calls = []
    unsubscribe = runtime_module.add_configuration_listener(
        lambda previous, current: calls.append(
            (previous, current.get("MAX_TENANT_COUNT"))
        )
    )
    try:
        assert runtime.is_ready is False
        assert await runtime.refresh() is True
        assert calls == [(None, 100)]
        assert runtime_module.get_configuration_listener_failures() == {}
    finally:
        unsubscribe()


def test_add_configuration_listener_requires_a_started_runtime(monkeypatch):
    from infrastructure.system_configuration import runtime as runtime_module

    monkeypatch.setattr(runtime_module, "_process_runtime", None)

    with pytest.raises(runtime_module.ConfigurationNotReadyError):
        runtime_module.add_configuration_listener(lambda previous, current: None)


async def test_listener_subscription_keeps_registration_until_first_snapshot(monkeypatch):
    from infrastructure.system_configuration import runtime as runtime_module
    from infrastructure.system_configuration.runtime import (
        ConfigurationListenerSubscription,
    )

    loader = AsyncMock(return_value=dict(EXPECTED_DEFAULTS))
    runtime = _runtime(loader=loader)
    monkeypatch.setattr(runtime_module, "_process_runtime", runtime)
    calls = []
    subscription = ConfigurationListenerSubscription(
        lambda previous, current: calls.append(current.get("MAX_TENANT_COUNT"))
    )

    assert subscription.subscribe() is False
    assert subscription.is_subscribed is True
    assert subscription.subscribe() is True
    assert calls == []

    assert await runtime.refresh() is True
    assert calls == [100]

    subscription.unsubscribe()
    subscription.unsubscribe()
    assert subscription.is_subscribed is False


async def test_listener_subscription_releases_registration_on_initial_apply_failure(
    monkeypatch,
):
    from infrastructure.system_configuration import runtime as runtime_module
    from infrastructure.system_configuration.runtime import (
        ConfigurationListenerSubscription,
    )

    loader = AsyncMock(return_value=dict(EXPECTED_DEFAULTS))
    runtime = _runtime(loader=loader)
    monkeypatch.setattr(runtime_module, "_process_runtime", runtime)
    assert await runtime.refresh() is True

    def broken_listener(previous, current):
        raise RuntimeError("cannot apply")

    subscription = ConfigurationListenerSubscription(broken_listener)

    with pytest.raises(RuntimeError, match="cannot apply"):
        subscription.subscribe()

    assert subscription.is_subscribed is False
    assert runtime.listener_failures == {}
