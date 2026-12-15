# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""SI-005/009/011: scope, atomic execution, deadlines and unknown writes."""

from time import monotonic
from unittest.mock import MagicMock

import pytest
from nexent.storage.errors import (
    CapabilityUnsupported,
    DeadlineExceeded,
    InvalidInput,
    OutcomeUnknown,
    ScopeDenied,
    Unavailable,
)
from nexent.storage.models import (
    TTL,
    Missing,
    OperationContext,
    Revision,
    StorageScope,
    TTLMode,
)
from redis.exceptions import ConnectionError, TimeoutError

from infrastructure.redis.kv import RedisKeyValueConfig, RedisKeyValueStore
from infrastructure.storage.bootstrap import KVBinding, bind_key_value


@pytest.fixture
def client_factory():
    factory = MagicMock()
    factory.return_value.__enter__.return_value = MagicMock()
    return factory


def context():
    return OperationContext("operation-1", monotonic() + 5)


def scope(tenant="t1", prefix=""):
    return StorageScope(
        "runtime", tenant, "actor", frozenset({"cache"}), resource_prefix=prefix
    )


def store(factory, tenant="t1", prefix=""):
    return RedisKeyValueStore(
        RedisKeyValueConfig("redis://fixture/0", "test"),
        scope(tenant, prefix),
        namespace="cache",
        client_factory=factory,
    )


def test_cas_and_ttl_are_one_server_side_operation(client_factory):
    client = client_factory.return_value.__enter__.return_value
    client.eval.return_value = [1, b"new-revision"]
    receipt = store(client_factory).compare_exchange(
        "key", Missing.VALUE, b"value", ttl=TTL(TTLMode.DURATION, 1), context=context()
    )
    assert receipt.matched and receipt.operation_id == "operation-1"
    assert receipt.revision == Revision("new-revision")
    client.eval.assert_called_once()
    client.hmget.assert_not_called()
    assert client.eval.call_args.args[-2:] == ("duration", 1000)


@pytest.mark.parametrize(
    "error", [TimeoutError("secret connection"), ConnectionError("private endpoint")]
)
def test_write_failure_is_unknown_and_never_replayed(client_factory, error):
    client = client_factory.return_value.__enter__.return_value
    client.eval.side_effect = error
    with pytest.raises(OutcomeUnknown) as caught:
        store(client_factory).put(
            "key", b"value", ttl=TTL(TTLMode.NO_EXPIRY), context=context()
        )
    assert caught.value.operation_id == "operation-1"
    assert "secret" not in str(caught.value) and "endpoint" not in str(caught.value)
    client.eval.assert_called_once()
    client_factory.return_value.__exit__.assert_called_once()


def test_expired_or_unauthorized_operations_have_zero_io(client_factory):
    kv = store(client_factory, prefix="allowed/")
    with pytest.raises(ScopeDenied):
        kv.get("other/key", context=context())
    with pytest.raises(DeadlineExceeded):
        kv.get("allowed/key", context=OperationContext("expired", monotonic() - 1))
    client_factory.assert_not_called()


def test_binding_rejects_missing_capability_and_service_role_before_connecting(
    client_factory,
):
    binding = KVBinding(
        "cache",
        RedisKeyValueConfig("redis://fixture/0", "test"),
        frozenset({"management"}),
    )
    with pytest.raises(ScopeDenied):
        bind_key_value(binding, scope())
    with pytest.raises(CapabilityUnsupported):
        bind_key_value(
            binding,
            StorageScope("management", "t1", "actor", {"cache"}),
            required=frozenset({"events.append"}),
        )
    client_factory.assert_not_called()


@pytest.mark.parametrize(
    "url",
    [
        "redis://fixture/0?socket_timeout=0",
        "redis://fixture/0?retry_on_timeout=true",
        "https://fixture/0",
        "redis://fixture/not-a-database",
    ],
)
def test_configuration_rejects_driver_overrides_and_invalid_targets(url):
    with pytest.raises(InvalidInput):
        RedisKeyValueConfig(url, "test")


def test_config_repr_hides_credentials():
    config = RedisKeyValueConfig("redis://user:private-password@fixture/0", "test")
    assert "private-password" not in repr(config)
