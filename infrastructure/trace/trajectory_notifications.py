# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Best-effort wakeups for durable trajectory publications."""

import json
import logging
import time
from dataclasses import asdict

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

from infrastructure.trace.trajectory_store import CaptureIdentity, uuid_string

logger = logging.getLogger(__name__)

CHANNEL = "nexent:trajectory:published:v1"
_MAX_MESSAGE_BYTES = 2048
_MESSAGES_PER_POLL = 32
_RECONNECT_SECONDS = 5


def _client(url):
    return Redis.from_url(
        url,
        socket_connect_timeout=0.25,
        socket_timeout=0.25,
        retry=Retry(NoBackoff(), 0),
    )


def publish(url, identity, trajectory_id):
    payload = json.dumps(
        {"identity": asdict(identity), "trajectory_id": uuid_string(trajectory_id)},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    with _client(url) as client:
        client.publish(CHANNEL, payload)


def _decode(payload):
    if not isinstance(payload, bytes) or len(payload) > _MAX_MESSAGE_BYTES:
        return None
    try:
        message = json.loads(payload.decode())
        if not isinstance(message, dict) or message.keys() != {"identity", "trajectory_id"}:
            return None
        return CaptureIdentity(**message["identity"]), uuid_string(message["trajectory_id"])
    except (TypeError, ValueError, RecursionError):
        return None


class PublicationSubscriber:
    """Poll the Redis subscription from the managed Ops summary worker."""

    def __init__(self, url):
        self._url = url
        self._client = None
        self._subscription = None
        self._retry_at = 0

    def poll(self):
        messages = []
        try:
            if self._subscription is None:
                if time.monotonic() < self._retry_at:
                    return messages
                self._client = _client(self._url)
                self._subscription = self._client.pubsub()
                self._subscription.subscribe(CHANNEL)
            for _ in range(_MESSAGES_PER_POLL):
                message = self._subscription.get_message(timeout=0)
                if message is None:
                    break
                if message["type"] == "message":
                    publication = _decode(message["data"])
                    if publication is not None:
                        messages.append(publication)
        except (RedisError, ValueError) as error:
            self.close()
            self._retry_at = time.monotonic() + _RECONNECT_SECONDS
            logger.warning(
                "trajectory.summary_subscription_deferred exception_type=%s", type(error).__name__
            )
        return messages

    def close(self):
        subscription, self._subscription = self._subscription, None
        client, self._client = self._client, None
        try:
            if subscription is not None:
                subscription.close()
        finally:
            if client is not None:
                client.close()
