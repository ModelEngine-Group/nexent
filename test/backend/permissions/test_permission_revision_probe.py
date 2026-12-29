# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Regression tests for permission revision probe failure handling."""

from types import SimpleNamespace

import pytest

from permission.authorization import store


@pytest.fixture(autouse=True)
def reset_probe_backoff(monkeypatch):
    monkeypatch.setattr(store, "_revision_retry_at", 0.0)


def _clock(monkeypatch, now):
    clock = {"now": now}
    monkeypatch.setattr(store, "time", SimpleNamespace(monotonic=lambda: clock["now"]))
    return clock


def test_failed_revision_probe_is_suppressed_until_cooldown_ends(mocker, monkeypatch):
    clock = _clock(monkeypatch, 100.0)
    client = mocker.Mock()
    client.get.side_effect = [TimeoutError("stalled redis"), "7"]
    mocker.patch("infrastructure.redis.client.get_redis_client", return_value=client)

    assert store._permission_revision() is None
    assert client.get.call_count == 1

    clock["now"] = 129.0
    assert store._permission_revision() is None
    assert client.get.call_count == 1

    clock["now"] = 130.0
    assert store._permission_revision() == 7
    assert client.get.call_count == 2


def test_successful_revision_probe_clears_failure_backoff(mocker, monkeypatch):
    clock = _clock(monkeypatch, 100.0)
    client = mocker.Mock()
    client.get.side_effect = [TimeoutError("stalled redis"), "7", "8"]
    mocker.patch("infrastructure.redis.client.get_redis_client", return_value=client)

    assert store._permission_revision() is None
    clock["now"] = 130.0
    assert store._permission_revision() == 7
    clock["now"] = 131.0
    assert store._permission_revision() == 8
    assert client.get.call_count == 3


def test_missing_revision_reads_zero_without_backoff(mocker, monkeypatch):
    clock = _clock(monkeypatch, 100.0)
    client = mocker.Mock()
    client.get.return_value = None
    mocker.patch("infrastructure.redis.client.get_redis_client", return_value=client)

    assert store._permission_revision() == 0
    clock["now"] = 101.0
    assert store._permission_revision() == 0
    assert client.get.call_count == 2
