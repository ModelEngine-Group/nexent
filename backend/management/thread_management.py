# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from nexent.core.concurrency import LanePolicy, ThreadManager

from contracts.constants.constants import (
    DATA_PROCESS_CONCURRENCY,
    MAX_CONCURRENT_CONVERSIONS,
    MAX_CONCURRENT_UPLOADS,
)
from contracts.constants.environment import (
    AIDP_GRAPH_OVERVIEW_CONCURRENCY,
    RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
)
from contracts.system.settings_catalog import DEFAULT_CATALOG


# Size the dreaming lanes for the catalog maximum; the scheduler applies the
# hot DREAMING_SCHEDULER_MAX_CONCURRENCY value to claimed jobs.
_DREAMING_MAX_CONCURRENCY = int(
    DEFAULT_CATALOG.definition("DREAMING_SCHEDULER_MAX_CONCURRENCY").maximum
)

config_thread_manager = ThreadManager(
    service_name="config",
    lane_policies={
        "aidp-graph-overview": LanePolicy(
            name="aidp-graph-overview",
            max_workers=AIDP_GRAPH_OVERVIEW_CONCURRENCY,
            max_queue_size=16,
            queue_timeout_seconds=3600,
            cancel_grace_seconds=5,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "file-stream": LanePolicy(
            name="file-stream",
            max_workers=5,
            max_queue_size=5,
            queue_timeout_seconds=30,
            cancel_grace_seconds=5,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "file-upload": LanePolicy(
            name="file-upload",
            max_workers=MAX_CONCURRENT_UPLOADS,
            max_queue_size=MAX_CONCURRENT_UPLOADS,
            queue_timeout_seconds=30,
            cancel_grace_seconds=5,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "office-conversion": LanePolicy(
            name="office-conversion",
            max_workers=MAX_CONCURRENT_CONVERSIONS,
            max_queue_size=MAX_CONCURRENT_CONVERSIONS,
            queue_timeout_seconds=30,
            cancel_grace_seconds=2,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "data-process": LanePolicy(
            name="data-process",
            max_workers=DATA_PROCESS_CONCURRENCY,
            max_queue_size=16,
            queue_timeout_seconds=5,
            cancel_grace_seconds=2,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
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
            name="dreaming", max_workers=_DREAMING_MAX_CONCURRENCY,
            max_queue_size=0, queue_timeout_seconds=0, cancel_grace_seconds=2,
            shutdown_grace_seconds=RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS,
        ),
        "dreaming-model-io": LanePolicy(
            name="dreaming-model-io", max_workers=3,
            max_queue_size=3 * _DREAMING_MAX_CONCURRENCY,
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
        # One update_time heartbeat per concurrent evaluation run (the
        # "evaluation" lane caps runs at 6), plus slack for slots still
        # winding down.  Keeping heartbeats off "background-service" means
        # log-stream/maintenance work and evaluation heartbeats cannot
        # starve each other.
        "evaluation-heartbeat": LanePolicy(
            name="evaluation-heartbeat",
            max_workers=8,
            max_queue_size=0,
            queue_timeout_seconds=0,
            cancel_grace_seconds=2,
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
