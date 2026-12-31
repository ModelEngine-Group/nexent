# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Smoke tests for the evaluation heartbeat's managed-thread contract.

``_start_heartbeat`` builds a ``ManagedThreadSpec`` (dedicated
``evaluation-heartbeat`` lane, daemon) and relies on
``ThreadManager.register_service`` to inject the cancel event as the loop's
first argument.  These tests run that exact construction against the REAL
``nexent.core.concurrency`` classes — the sibling service tests stub the
concurrency package, so without this file a spec-field regression would
only surface in production (the ``pass_cancel_event`` TypeError).
"""

import asyncio
import threading

from nexent.core.concurrency import LanePolicy, ManagedThreadSpec, ThreadManager


class TestHeartbeatThreadManagerSmoke:
    """The heartbeat spec/loop contract works against the real ThreadManager."""

    def test_heartbeat_spec_starts_and_stops_a_service_thread(self):
        received = {}
        started = threading.Event()

        def fake_heartbeat_loop(stop_event, agent_evaluation_id, tenant_id):
            # Same signature as the real ``_heartbeat_loop``: the manager
            # injects its cancel event as the first argument.
            received["stop_event"] = stop_event
            received["args"] = (agent_evaluation_id, tenant_id)
            started.set()
            stop_event.wait(5)

        manager = ThreadManager(
            service_name="heartbeat-smoke",
            lane_policies={
                "evaluation-heartbeat": LanePolicy(
                    name="evaluation-heartbeat",
                    max_workers=2,
                    max_queue_size=0,
                ),
            },
        )
        manager.start()
        try:
            spec = ManagedThreadSpec(
                task_name="evaluation-heartbeat-9",
                owner="management.services.evaluation.execution",
                lane="evaluation-heartbeat",
                daemon=True,
            )
            execution = manager.register_service(spec, fake_heartbeat_loop, 9, "t1")
            manager.start_service(execution.execution_id)
            assert started.wait(5)

            assert isinstance(received["stop_event"], threading.Event)
            assert received["args"] == (9, "t1")

            # cancel() sets the injected event, which ends the loop.
            result = manager.cancel(
                execution.execution_id,
                reason="smoke complete",
                wait_timeout=5,
                mark_stuck_on_timeout=False,
            )
            assert result.cancelled is True
        finally:
            asyncio.run(manager.shutdown(5))
