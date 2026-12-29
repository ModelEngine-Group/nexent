# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bound the shared synchronous Redis client used by request-path probes."""

import pytest

from infrastructure.redis import client as redis_client


@pytest.fixture(autouse=True)
def reset_client():
    previous = (
        redis_client._initialized,
        redis_client._redis_pool,
        redis_client._redis_client,
    )
    redis_client._initialized = False
    redis_client._redis_pool = None
    redis_client._redis_client = None
    yield
    redis_client._initialized, redis_client._redis_pool, redis_client._redis_client = previous


def test_shared_client_uses_bounded_socket_timeouts(mocker, monkeypatch):
    pool = object()
    factory = mocker.patch.object(redis_client.redis.ConnectionPool, "from_url", return_value=pool)
    fake = mocker.Mock()
    redis_cls = mocker.patch.object(redis_client.redis, "Redis", return_value=fake)
    monkeypatch.setattr(redis_client, "REDIS_BACKEND_URL", "redis://example.test:6379/1")

    assert redis_client.get_redis_client() is fake

    kwargs = factory.call_args.kwargs
    assert kwargs["socket_connect_timeout"] == 2.0
    assert kwargs["socket_timeout"] == 2.0
    assert kwargs["max_connections"] == 50
    redis_cls.assert_called_once_with(connection_pool=pool)
    fake.ping.assert_called_once_with()


def test_probe_client_is_unavailable_after_bounded_ping_failure(mocker, monkeypatch):
    mocker.patch.object(redis_client.redis.ConnectionPool, "from_url", return_value=object())
    fake = mocker.Mock()
    fake.ping.side_effect = TimeoutError("stalled")
    mocker.patch.object(redis_client.redis, "Redis", return_value=fake)
    monkeypatch.setattr(redis_client, "REDIS_BACKEND_URL", "redis://example.test:6379/1")

    assert redis_client.get_redis_client() is None
    assert redis_client._initialized is True
