# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Refresh exact snapshots through real archive decoding and bounded sample reuse."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, call
from uuid import UUID, uuid4

import pytest
from contracts.errors.trajectory import QueryError
from nexent.monitor.trajectory.reader import TrajectoryReadBudgetExceeded
from nexent.monitor.trajectory.store import CaptureIdentity
from ops.db.trajectory import statistics as database
from ops.services.trajectory.statistics import (
    StatisticsRefresher,
    StatisticsWorker,
    SummaryWorker,
)


@pytest.fixture
def refresh(tmp_path, mocker):
    @contextmanager
    def locked(*_):
        yield True

    mocker.patch.object(database, "scope_lock", locked)
    scope = mocker.patch.object(
        database,
        "read_scope",
        return_value={
            "complete": False,
            "source_revision": 7,
            "computed_revision": 6,
            "next_refresh_at": None,
        },
    )
    mocker.patch.object(
        database, "duration_statistics", return_value={"duration_sample_count": 4}
    )
    rows = mocker.patch.object(
        database,
        "archive_rows",
        return_value=[
            {
                "tenant_id": "t",
                "user_id": "u",
                "conversation_id": 1,
                "agent_id": None,
                "trajectory_id": "run",
            }
        ],
    )
    publish = mocker.patch.object(database, "publish", return_value=True)
    spans = []
    for index, (kind, ttft) in enumerate(
        (("LLM", 0), ("LLM", 10), ("TOOL", 5), ("LLM", None))
    ):
        attrs = {"openinference.span.kind": kind}
        if ttft is not None:
            attrs["llm.ttft_ms"] = str(ttft)
        spans.append(
            {
                "traceId": "a" * 32,
                "spanId": f"{index + 1:016x}",
                "startTimeUnixNano": "1000000000",
                "endTimeUnixNano": "1100000000",
                "attributes": [
                    {"key": k, "value": {"stringValue": v}} for k, v in attrs.items()
                ],
            }
        )
    path = tmp_path / "archive.jsonl"
    path.write_text(json.dumps({"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}))
    run = {
        "publication_no": 1,
        "confirmed_sha256": "v1",
        "confirmed_bytes": path.stat().st_size,
        "capture_state": "ready",
    }
    store = Mock()
    refresher = StatisticsRefresher(store, Mock())

    @contextmanager
    def opened(*_):
        with path.open("rb") as file:
            yield file.fileno(), {}, run

    refresher.projector.archive = Mock()
    refresher.projector.archive.manifest.return_value = {"cleanup_version": 0}
    refresher.projector.archive.run.return_value = run
    refresher.projector.archive.opened.side_effect = opened
    return refresher, scope, rows, publish, run


def test_refresh_publishes_exact_model_quantiles_and_reuses_unchanged_archive(refresh):
    refresher, _, rows, publish, run = refresh
    assert refresher.refresh(["t"], "tenant", "t")
    values = publish.call_args.args[-1]
    assert values == {
        "duration_sample_count": 4,
        "ttft_sample_count": 2,
        "ttft_p50_ms": 5,
        "ttft_p90_ms": 9,
        "ttft_p99_ms": 9.9,
    }
    assert publish.call_args.args[:3] == ("tenant", "t", ["t"])
    assert publish.call_args.args[-2] == 7
    assert refresher.refresh(["t"], "tenant", "t")
    assert refresher.projector.archive.opened.call_count == 1
    rows.return_value[0]["agent_id"] = 7
    run["confirmed_sha256"] = "v2"
    refresher._cache_bytes = 64 * 1024 * 1024
    assert refresher.refresh(["t"], "tenant", "t")
    assert refresher.projector.archive.opened.call_count == 2
    assert list(refresher._cache) == [("run", "v2", 0)]
    assert refresher._cache_bytes == 320


@pytest.mark.parametrize("kind,identity", [("tenant", "t"), ("global", "global")])
def test_fresh_scope_skips_archive_scan_but_expired_scope_refreshes(refresh, kind, identity):
    refresher, scope, rows, publish, _ = refresh
    scope.return_value.update(
        complete=True,
        computed_revision=7,
        next_refresh_at=datetime.now(UTC) + timedelta(days=1),
    )
    assert refresher.refresh(["t"], kind, identity)
    rows.assert_not_called()
    publish.assert_not_called()
    scope.return_value["next_refresh_at"] = datetime.now(UTC) - timedelta(days=1)
    assert refresher.refresh(["t"], kind, identity)
    publish.assert_called_once()


def test_contended_scope_does_not_read_or_publish(refresh, mocker):
    refresher, scope, _, publish, _ = refresh

    @contextmanager
    def busy(*_):
        yield False

    mocker.patch.object(database, "scope_lock", busy)
    assert refresher.refresh(["t"], "tenant", "t") is False
    scope.assert_not_called()
    publish.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        QueryError("content_expired", 410),
        QueryError("trajectory_corrupt", 503),
        QueryError("trajectory_not_found", 404),
        QueryError("trajectory_unarchived", 409),
        QueryError("query_budget_exceeded", 503),
        TrajectoryReadBudgetExceeded("preview budget"),
        ValueError("private archive contents"),
    ],
    ids=["expired", "corrupt", "missing", "unarchived", "budget", "preview", "malformed"],
)
def test_unreadable_run_does_not_freeze_counts_and_is_retried(refresh, error, caplog):
    refresher, _, rows, publish, _ = refresh
    database.duration_statistics.return_value = {"conversation_count": 12001, "duration_sample_count": 4}
    rows.return_value.insert(0, {**rows.return_value[0], "trajectory_id": "bad-run"})
    archive = refresher.projector.archive
    opened = archive.opened.side_effect
    archive.opened.side_effect = [error, opened()]

    assert refresher.refresh(["t"], "tenant", "t")
    values = publish.call_args.args[-1]
    assert values["conversation_count"] == 12001 and values["duration_sample_count"] == 4
    assert values["ttft_sample_count"] == 2 and values["ttft_p50_ms"] == 5
    assert "trajectory_id=bad-run" in caplog.text and "skipped=1" in caplog.text
    assert "private archive contents" not in caplog.text
    archive.opened.side_effect = opened
    assert refresher.refresh(["t"], "tenant", "t")
    assert publish.call_args.args[-1]["ttft_sample_count"] == 4
    assert archive.opened.call_count == 3


def test_unavailable_manifest_does_not_invent_ttft_samples(refresh):
    refresher, _, _, publish, _ = refresh
    refresher.projector.archive.run.side_effect = QueryError("trajectory_not_found", 404)
    assert refresher.refresh(["t"], "tenant", "t")
    values = publish.call_args.args[-1]
    assert values["ttft_sample_count"] == 0 and values["ttft_p50_ms"] is None
    assert values["duration_sample_count"] == 4
    refresher.projector.archive.opened.assert_not_called()


def test_repeated_missing_archives_bound_diagnostics_and_keep_sample_count(refresh, caplog):
    refresher, _, rows, publish, _ = refresh
    rows.return_value = [{**rows.return_value[0], "trajectory_id": str(i)} for i in range(12)]
    refresher.projector.archive.run.side_effect = QueryError("trajectory_not_found", 404)
    assert refresher.refresh(["t"], "tenant", "t")
    assert caplog.text.count("trajectory.statistics_archive_skipped") == 3
    assert "skipped=12 ttft_samples=0" in caplog.text
    assert publish.call_args.args[-1]["ttft_sample_count"] == 0


@pytest.mark.parametrize("failure", ["cancelled", "storage", "database", "snapshot", "unknown"])
def test_scope_failures_never_publish_incomplete_statistics(refresh, failure):
    refresher, _, rows, publish, _ = refresh
    check = Mock()
    if failure == "cancelled":
        check.side_effect = InterruptedError("stopping")
    elif failure == "storage":
        refresher.projector.archive.opened.side_effect = QueryError("storage_unavailable", 503)
    elif failure == "snapshot":
        refresher.projector.archive.opened.side_effect = QueryError("snapshot_reset", 409)
    elif failure == "database":
        rows.side_effect = RuntimeError("database unavailable")
    else:
        refresher.projector.archive.opened.side_effect = RuntimeError("unexpected failure")
    with pytest.raises((QueryError, InterruptedError, RuntimeError)):
        refresher.refresh(["t"], "tenant", "t", check)
    publish.assert_not_called()


def test_statistics_reads_real_archives_without_writer_lock_and_retries_bad_checksum(
    refresh, tmp_path, mocker, caplog,
):
    from test.backend.services.trajectory.test_snapshot_pages import capture

    _, _, rows, publish, _ = refresh
    service, run_id = capture(tmp_path, [
        ("root", "AGENT", {}),
        ("model", "LLM", {"llm.ttft_ms": "0"}),
    ])
    store = service.archive.store
    refresher = StatisticsRefresher(store, Mock())
    rows.return_value[0].update(trajectory_id=run_id, agent_id=7)
    identity = CaptureIdentity("t", "u", "1", "7")
    path = store.root / "t" / "u" / "7" / "1" / f"{run_id}.otlp.jsonl"
    original = path.read_bytes()
    path.write_bytes(b"x" * len(original))
    mocker.patch.object(store, "manifest", side_effect=AssertionError("writer lock used"))
    with store._session(identity):
        assert refresher.refresh(["t"], "tenant", "t")
    assert publish.call_args.args[-1]["ttft_sample_count"] == 0
    assert "trajectory_corrupt" in caplog.text
    path.write_bytes(original)
    mocker.patch("contracts.constants.environment.TRAJECTORY_SUMMARY_MAX_BYTES", 1)
    assert refresher.refresh(["t"], "tenant", "t")
    assert publish.call_args.args[-1]["ttft_sample_count"] == 0
    assert "query_budget_exceeded" in caplog.text
    mocker.patch("contracts.constants.environment.TRAJECTORY_SUMMARY_MAX_BYTES", 1024**2)
    assert refresher.refresh(["t"], "tenant", "t")
    values = publish.call_args.args[-1]
    assert values["ttft_sample_count"] == 1 and values["ttft_p50_ms"] == 0


def test_no_archives_publishes_empty_ttft_without_discarding_database_durations(
    refresh,
):
    refresher, _, rows, publish, _ = refresh
    rows.return_value = []
    assert refresher.refresh([], "global", "global")
    values = publish.call_args.args[-1]
    assert values["duration_sample_count"] == 4
    assert values["ttft_sample_count"] == 0 and values["ttft_p99_ms"] is None


def test_summary_queue_limit_coalesces_by_run(caplog):
    worker = SummaryWorker(Mock(), Mock())
    owner = CaptureIdentity("t", "u", "1", "7")
    for index in range(1001):
        worker.notify(owner, str(UUID(int=index)))
    assert len(worker._pending) == 1000
    worker.notify(owner, str(UUID(int=0)))
    assert (owner, str(UUID(int=0))) in worker._pending
    assert (owner, str(UUID(int=1000))) not in worker._pending
    assert caplog.text.count("trajectory.summary_queue_full") == 1


def test_summary_prioritizes_notifications_and_scans_after_targeted_failure(caplog):
    owner = CaptureIdentity("t", "u", "1", "7")
    run, other = str(uuid4()), str(uuid4())
    subscriber = Mock()
    subscriber.poll.side_effect = [[(owner, run), (owner, run), (owner, other)], []]
    worker = SummaryWorker(Mock(), Mock(), subscriber=subscriber)
    worker.store.identities.return_value = iter([owner])
    worker.projector.sync = Mock(side_effect=[ValueError("archive exceeds budget"), None, None])
    worker.tick()
    worker.tick()
    assert worker.projector.sync.call_args_list == [
        call(owner, worker.check, trajectory_id=run),
        call(owner, worker.check),
        call(owner, worker.check, trajectory_id=other),
    ]
    assert "trajectory.summary_sync_deferred exception_type=ValueError" in caplog.text


@pytest.mark.parametrize("error", [PermissionError("revoked"), ValueError("corrupt")])
def test_summary_scan_continues_after_bad_owner_and_waits_before_rescan(mocker, error):
    worker = SummaryWorker(Mock(), Mock())
    worker.store.identities.return_value = iter(["bad", "good"])
    worker.projector.sync = Mock(side_effect=[error, None])
    mocker.patch("ops.services.trajectory.statistics.time.monotonic", return_value=100)
    for _ in range(4):
        worker.tick()
    assert [c.args[0] for c in worker.projector.sync.call_args_list] == ["bad", "good"]
    worker.repository.placeholders.assert_called_once()
    worker.repository.compact.assert_called_once()
    assert worker._iterator is None and worker._next_scan == 160


@pytest.mark.parametrize("active", [False, True], ids=["idle", "subscribed-with-scan"])
def test_summary_shutdown_closes_scan_and_checks_stop(caplog, active):
    subscriber = Mock() if active else None
    worker = SummaryWorker(Mock(), Mock(), subscriber=subscriber)
    iterator = worker._iterator = Mock() if active else None
    worker.tick = Mock(side_effect=RuntimeError("retry"))
    event = Mock()
    event.is_set.side_effect = [False, True]
    worker.run(event)
    if active:
        iterator.close.assert_called_once()
        subscriber.close.assert_called_once()
    event.wait.assert_called_once_with(0.2)
    assert "trajectory.summary_refresh_deferred" in caplog.text
    worker.request_stop()
    with pytest.raises(InterruptedError):
        worker.check()


def test_statistics_loop_retries_after_failure_without_busy_spin(caplog):
    worker = StatisticsWorker(Mock(), Mock())
    worker.tick = Mock(side_effect=RuntimeError("database offline"))
    event = Mock()
    event.is_set.side_effect = [False, True]
    worker.run(event)
    event.wait.assert_called_once_with(60)
    assert "trajectory.statistics_check_deferred" in caplog.text
