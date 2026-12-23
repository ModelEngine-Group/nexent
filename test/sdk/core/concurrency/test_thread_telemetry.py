# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import json
import sys
import threading
import types
from pathlib import Path

import pytest
from fastapi.encoders import jsonable_encoder

_SDK_PACKAGE = Path(__file__).resolve().parents[4] / "sdk" / "nexent"
if "nexent" not in sys.modules:
    nexent_package = types.ModuleType("nexent")
    nexent_package.__path__ = [str(_SDK_PACKAGE)]
    sys.modules["nexent"] = nexent_package
if "nexent.core" not in sys.modules:
    core_package = types.ModuleType("nexent.core")
    core_package.__path__ = [str(_SDK_PACKAGE / "core")]
    sys.modules["nexent.core"] = core_package

from nexent.core.concurrency import telemetry as telemetry_module

from nexent.core.concurrency import (
    LanePolicy,
    ManagedTaskSpec,
    ManagedThreadSpec,
    ThreadCapacityExceeded,
    ThreadManager,
)


class RecordingTelemetry:
    def __init__(self):
        self.snapshots = []

    def record_snapshot(
        self,
        service_name,
        event,
        execution,
        counts,
        *,
        dedicated,
        **fields,
    ):
        self.snapshots.append(
            (service_name, event, execution, counts, dedicated, fields)
        )


def _manager(telemetry=None):
    manager = ThreadManager(
        service_name="test-runtime",
        lane_policies={
            "agent-run": LanePolicy(
                name="agent-run",
                max_workers=1,
                max_queue_size=1,
                cancel_grace_seconds=0.1,
                shutdown_grace_seconds=0.2,
            ),
            "background-service": LanePolicy(
                name="background-service",
                max_workers=1,
                max_queue_size=0,
                cancel_grace_seconds=0.1,
                shutdown_grace_seconds=0.2,
            ),
        },
        telemetry=telemetry,
    )
    manager.start()
    return manager


def test_ut_sdk_tlm_041_default_telemetry_has_no_phoenix_side_effects():
    """UT-SDK-TLM-041: thread state changes must not create Phoenix spans."""
    telemetry = telemetry_module.get_thread_telemetry()
    execution = types.SimpleNamespace(
        execution_id="execution-1",
        lane="agent-run",
        state=types.SimpleNamespace(value="queued"),
        spec=types.SimpleNamespace(
            task_name="agent-run",
            owner="sdk-agent",
            run_id="run-1",
            attempt_id="attempt-1",
        ),
        created_at_monotonic=10.0,
        started_at_monotonic=11.0,
        finished_at_monotonic=13.0,
    )

    telemetry.record_snapshot(
        "runtime", "thread.started", execution, (3, 0, 3, 0), dedicated=False,
    )

    source = Path(telemetry_module.__file__).read_text(encoding="utf-8")
    assert type(telemetry).__name__ == "NoOpThreadTelemetry"
    assert "thread.manager.snapshot" not in source
    assert "nexent.thread_manager" not in source
    assert "opentelemetry" not in source
@pytest.fixture(scope="module")
def snapshot_tracing():
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(trace, "_TRACER_PROVIDER", provider)
        try:
            yield provider.get_tracer(__name__), exporter
        finally:
            provider.shutdown()


@pytest.mark.parametrize("dedicated", [False, True])
@pytest.mark.parametrize("fail", [False, True])
def test_ut_sdk_trace_008_default_manager_does_not_export_snapshot_spans(
    snapshot_tracing, dedicated, fail,
):
    tracer, exporter = snapshot_tracing
    exporter.clear()
    manager = _manager()

    def work(*_args):
        with tracer.start_as_current_span("tool.work"):
            if fail:
                raise ValueError("task failed")
            return "done"

    try:
        with tracer.start_as_current_span("agent.run") as parent:
            if dedicated:
                execution = manager.register_service(
                    ManagedThreadSpec(task_name="work", owner="test"), work,
                )
                manager.start_service(execution.execution_id)
            else:
                execution = manager.submit(
                    "agent-run", ManagedTaskSpec(task_name="work", owner="test"), work,
                )
            if fail:
                with pytest.raises(ValueError, match="task failed"):
                    execution.future.result(timeout=2)
            else:
                assert execution.future.result(timeout=2) == "done"
        asyncio.run(manager.shutdown(timeout=2))

        spans = exporter.get_finished_spans()
        assert sorted(span.name for span in spans) == ["agent.run", "tool.work"]
        child = next(span for span in spans if span.name == "tool.work")
        assert child.parent.span_id == parent.get_span_context().span_id
        assert child.context.trace_id == parent.get_span_context().trace_id
        metrics, = manager.metrics_snapshot()
        assert metrics.completed_count == 1
        assert metrics.failed_count == int(fail)
    finally:
        asyncio.run(manager.shutdown(timeout=2))


def test_tc_tlm_021_snapshot_lists_task_composition_without_telemetry_side_effects():
    telemetry = RecordingTelemetry()
    manager = _manager(telemetry)
    release = threading.Event()
    started = threading.Event()
    service_started = threading.Event()

    task = manager.submit(
        "agent-run",
        ManagedTaskSpec(task_name="agent-run", owner="sdk-agent"),
        lambda: (started.set(), release.wait(1)),
    )
    assert started.wait(1)
    service = manager.register_service(
        ManagedThreadSpec(
            task_name="monitoring-buffer-flush",
            owner="nexent.monitor.monitoring",
        ),
        lambda cancel_event: (service_started.set(), cancel_event.wait(1)),
    )
    manager.start_service(service.execution_id)
    assert service_started.wait(1)

    telemetry_calls_before_snapshot = len(telemetry.snapshots)
    snapshot = manager.snapshot()
    assert telemetry_calls_before_snapshot == len(telemetry.snapshots)

    composition = {item.task_name: item for item in snapshot.executions}
    assert set(composition) == {"agent-run", "monitoring-buffer-flush"}
    assert composition["agent-run"].lane == "agent-run"
    assert composition["agent-run"].owner == "sdk-agent"
    assert composition["agent-run"].dedicated is False
    assert composition["agent-run"].thread_alive is True
    assert composition["monitoring-buffer-flush"].lane == "background-service"
    assert composition["monitoring-buffer-flush"].dedicated is True
    assert composition["monitoring-buffer-flush"].thread_name.startswith(
        "nexent-test-runtime-monitoring-buffer-flush"
    )
    assert composition["monitoring-buffer-flush"].thread_alive is True

    release.set()
    task.future.result(timeout=1)
    manager.cancel(service.execution_id, reason="test cleanup")
    asyncio.run(manager.shutdown(timeout=1))


def test_tc_tlm_021_snapshot_is_json_serializable_for_internal_endpoint():
    telemetry = RecordingTelemetry()
    manager = _manager(telemetry)
    service = manager.register_service(
        ManagedThreadSpec(
            task_name="monitoring-buffer-flush",
            owner="nexent.monitor.monitoring",
        ),
        lambda cancel_event: cancel_event.wait(1),
    )

    payload = jsonable_encoder(manager.snapshot())

    assert payload["state"] == "running"
    assert payload["python_active_thread_count"] >= 1
    assert payload["executions"] == [
        {
            "execution_id": service.execution_id,
            "lane": "background-service",
            "task_name": "monitoring-buffer-flush",
            "owner": "nexent.monitor.monitoring",
            "state": "registered",
            "run_id": None,
            "attempt_id": None,
            "dedicated": True,
            "thread_name": None,
            "thread_alive": False,
            "age_seconds": payload["executions"][0]["age_seconds"],
        }
    ]

    manager.cancel(service.execution_id, reason="test cleanup")
    asyncio.run(manager.shutdown(timeout=1))


def test_tc_tlm_017_capacity_rejection_emits_snapshot_and_logs_one_warning(caplog):
    telemetry = RecordingTelemetry()
    manager = _manager(telemetry)
    release = threading.Event()
    started = threading.Event()
    first = manager.submit(
        "agent-run",
        ManagedTaskSpec(task_name="first", owner="test"),
        lambda: (started.set(), release.wait(1)),
    )
    assert started.wait(1)
    second = manager.submit(
        "agent-run",
        ManagedTaskSpec(task_name="second", owner="test"),
        lambda: None,
    )

    with (
        caplog.at_level("INFO", logger="thread_manager"),
        pytest.raises(ThreadCapacityExceeded),
    ):
        manager.submit(
            "agent-run",
            ManagedTaskSpec(task_name="rejected", owner="test"),
            lambda: None,
        )

    rejected_snapshots = [
        item for item in telemetry.snapshots if item[1] == "thread.rejected"
    ]
    assert len(rejected_snapshots) == 1
    assert rejected_snapshots[0][5]["result"] == "rejected"
    records = [record for record in caplog.records if record.name == "thread_manager"]
    assert len(records) == 1
    payload = json.loads(records[0].getMessage())
    assert payload["event"] == "thread_task_rejected"
    assert payload["execution"]["task_name"] == "rejected"

    release.set()
    first.future.result(timeout=1)
    second.future.result(timeout=1)
    asyncio.run(manager.shutdown(timeout=1))


def test_tc_tlm_017_stuck_and_worker_exit_emit_separate_current_snapshots():
    telemetry = RecordingTelemetry()
    manager = _manager(telemetry)
    release = threading.Event()
    started = threading.Event()
    execution = manager.submit(
        "agent-run",
        ManagedTaskSpec(task_name="stuck", owner="test"),
        lambda: (started.set(), release.wait(1)),
    )
    assert started.wait(1)

    result = manager.cancel(execution.execution_id, reason="test", wait_timeout=0)
    assert result.stuck is True
    assert [item[1] for item in telemetry.snapshots][-2:] == [
        "thread.cancel_requested",
        "thread.stuck",
    ]

    release.set()
    execution.future.result(timeout=1)
    finishes = [
        item
        for item in telemetry.snapshots
        if item[1] == "thread.finished"
        and item[2].execution_id == execution.execution_id
    ]
    assert len(finishes) == 1
    assert finishes[0][5]["result"] == "cancelled"
    asyncio.run(manager.shutdown(timeout=1))


def test_default_manager_skips_lifecycle_scans(monkeypatch):
    manager = _manager()
    scans = []
    original = manager._lifecycle_counts_locked

    def count_scan():
        scans.append(True)
        return original()

    monkeypatch.setattr(manager, "_lifecycle_counts_locked", count_scan)
    try:
        spec = ManagedTaskSpec(task_name="sample", owner="test")
        assert manager.run_sync("agent-run", spec, lambda: 42) == 42
    finally:
        asyncio.run(manager.shutdown(timeout=2))
    assert not scans


def test_lifecycle_counts_preserved_for_observer():
    telemetry = RecordingTelemetry()
    manager = _manager(telemetry)
    try:
        spec = ManagedTaskSpec(task_name="sample", owner="test")
        manager.run_sync("agent-run", spec, lambda: None)
    finally:
        asyncio.run(manager.shutdown(timeout=2))
    assert [(item[1], item[3]) for item in telemetry.snapshots] == [
        ("thread.queued", (1, 1, 0, 0)),
        ("thread.started", (1, 0, 1, 0)),
        ("thread.finished", (0, 0, 0, 0)),
    ]


def test_default_manager_still_reports_rejection_counts(caplog):
    manager = _manager()
    release = threading.Event()
    started = threading.Event()
    spec = ManagedTaskSpec(task_name="busy", owner="test")
    try:
        manager.submit("agent-run", spec, lambda: (started.set(), release.wait(5)))
        assert started.wait(2)
        manager.submit("agent-run", spec, lambda: None)
        with pytest.raises(ThreadCapacityExceeded):
            manager.submit("agent-run", spec, lambda: None)
        record = next(r for r in caplog.records if "thread_task_rejected" in r.getMessage())
        counts = json.loads(record.getMessage())["counts"]
        assert counts.pop("python_active_threads") >= 1
        assert counts == {
            "managed_active": 2, "queued": 1, "running": 1, "stuck": 0,
        }
    finally:
        release.set()
        asyncio.run(manager.shutdown(timeout=2))
