# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from nexent.core.concurrency import LanePolicy, ThreadManager

from contracts.constants.environment import DREAMING_SCHEDULER_MAX_CONCURRENCY, RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS


config_thread_manager = ThreadManager(
    service_name="config",
    lane_policies={
        "control-io": LanePolicy(
            name="control-io",
            max_workers=16,
            max_queue_size=32,
            queue_timeout_seconds=0,
            cancel_grace_seconds=2,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "background-service": LanePolicy(
            name="background-service",
            max_workers=12,
            max_queue_size=8,
            queue_timeout_seconds=0,
            cancel_grace_seconds=5,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "dreaming": LanePolicy(
            name="dreaming", max_workers=max(1, DREAMING_SCHEDULER_MAX_CONCURRENCY),
            max_queue_size=0, queue_timeout_seconds=0, cancel_grace_seconds=2,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "dreaming-model-io": LanePolicy(
            name="dreaming-model-io", max_workers=3,
            max_queue_size=3 * max(1, DREAMING_SCHEDULER_MAX_CONCURRENCY),
            queue_timeout_seconds=None, cancel_grace_seconds=2,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "evaluation": LanePolicy(
            name="evaluation",
            max_workers=6,
            max_queue_size=12,
            queue_timeout_seconds=0,
            cancel_grace_seconds=5,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "memory-read": LanePolicy(
            name="memory-read", max_workers=16, max_queue_size=0, queue_timeout_seconds=0,
            cancel_grace_seconds=2, shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "memory-write": LanePolicy(
            name="memory-write", max_workers=8, max_queue_size=0, queue_timeout_seconds=0,
            cancel_grace_seconds=2, shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "model-tool-io": LanePolicy(
            name="model-tool-io",
            max_workers=6,
            max_queue_size=16,
            queue_timeout_seconds=0,
            cancel_grace_seconds=5,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
    },
)
