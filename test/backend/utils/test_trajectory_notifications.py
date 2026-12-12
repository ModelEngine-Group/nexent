# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Runtime publication and Ops subscription use bounded Redis I/O."""

import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from redis.exceptions import ConnectionError

from infrastructure.trace import trajectory_notifications as notifications
from infrastructure.trace.trajectory_store import CaptureIdentity


@pytest.mark.parametrize("identity_text", ["主体", "\x01" * 80])
def test_publish_and_decode_only_carry_archive_identity(mocker, identity_text):
    identity, run = CaptureIdentity(identity_text, identity_text, "123", None), str(uuid4())
    factory = mocker.patch.object(notifications.Redis, "from_url")
    client = factory.return_value.__enter__.return_value
    notifications.publish("redis://test", identity, run)
    client.publish.assert_called_once()
    channel, raw = client.publish.call_args.args
    assert channel == notifications.CHANNEL
    assert json.loads(raw) == {
        "identity": {
            "tenant_id": identity_text, "owner_user_id": identity_text,
            "conversation_id": "123", "root_agent_id": None,
        },
        "trajectory_id": run,
    }
    assert notifications._decode(raw.encode()) == (identity, run)
    assert notifications._decode(raw.encode().ljust(2048, b" ")) == (identity, run)
    assert notifications._decode(raw.encode().ljust(2049, b" ")) is None
    assert factory.call_args.kwargs["socket_timeout"] == 0.25
    assert factory.call_args.kwargs["socket_connect_timeout"] == 0.25
    assert factory.call_args.kwargs["retry"].get_retries() == 0
    factory.return_value.__exit__.assert_called_once()


@pytest.mark.parametrize(
    "payload",
    [
        None,
        b"\xff",
        b"{}",
        b"[]",
        b"[" * 1024,
        b'{"identity": null, "trajectory_id": "bad"}',
        b'{"identity": {"tenant_id":"../escape","owner_user_id":"u","conversation_id":"1","root_agent_id":null},'
        b' "trajectory_id":"68c9f98f-02ca-4053-9da5-9e1b4ed0d2be"}',
        b'{"identity": {"tenant_id":"t","owner_user_id":"u","conversation_id":"1","root_agent_id":null},'
        b' "trajectory_id":"68C9F98F-02CA-4053-9DA5-9E1B4ED0D2BE"}',
    ],
)
def test_invalid_notifications_are_discarded(payload):
    assert notifications._decode(payload) is None


def test_subscription_bounds_polling_and_closes_on_disconnect(mocker, caplog):
    unreachable, healthy = Mock(), Mock()
    factory = mocker.patch.object(notifications, "_client", side_effect=[unreachable, healthy])
    clock = mocker.patch.object(notifications.time, "monotonic", return_value=10)
    first = unreachable.pubsub.return_value
    first.get_message.side_effect = ConnectionError("unavailable")
    second = healthy.pubsub.return_value
    second.get_message.return_value = {"type": "message", "data": b"bad payload"}
    receiver = notifications.PublicationSubscriber("redis://test")

    assert receiver.poll() == []
    first.close.assert_called_once()
    unreachable.close.assert_called_once()
    clock.return_value = 14
    assert receiver.poll() == []
    factory.assert_called_once()
    clock.return_value = 15
    assert receiver.poll() == []
    assert factory.call_count == 2
    second.subscribe.assert_called_once_with(notifications.CHANNEL)
    assert second.get_message.call_count == 32
    assert all(call.kwargs == {"timeout": 0} for call in second.get_message.call_args_list)
    assert "trajectory.summary_subscription_deferred exception_type=ConnectionError" in caplog.text
    receiver.close()
    receiver.close()
    second.close.assert_called_once()
    healthy.close.assert_called_once()
