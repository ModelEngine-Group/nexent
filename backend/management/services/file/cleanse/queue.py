# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bind the Management cleanse worker to its Redis queue."""

from contextlib import contextmanager

from contracts.constants import environment
from infrastructure.rdb.composition import close_owned
from nexent.storage.models import StorageScope
from contracts.knowledge.cleanse import CLEANSE_HANDLER, CLEANSE_QUEUE_NAMESPACE
from infrastructure.redis.kv import RedisKeyValueConfig, RedisKeyValueStore
from infrastructure.redis.work_queue import KombuWorkQueue, QueueBinding


@contextmanager
def knowledge_cleanse_queue(tenant_id, owner_id, *, context):
    context.remaining()
    scope = StorageScope("management", tenant_id, owner_id, {CLEANSE_QUEUE_NAMESPACE})
    config = RedisKeyValueConfig(environment.REDIS_BACKEND_URL, CLEANSE_QUEUE_NAMESPACE)
    binding = QueueBinding(
        CLEANSE_QUEUE_NAMESPACE,
        environment.REDIS_URL,
        {"management"},
        {CLEANSE_HANDLER},
        visibility_timeout=7200,
    )
    kv = RedisKeyValueStore(config, scope, namespace=CLEANSE_QUEUE_NAMESPACE)
    queue = None
    try:
        queue = KombuWorkQueue(scope, binding, kv)
        yield queue
    finally:
        callbacks = [kv.close]
        if queue is not None:
            callbacks.insert(0, queue.close)
        close_owned(context, callbacks)
