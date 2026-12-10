# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Historical archives are reclaimed only by explicit cleanup tasks."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from infrastructure.trace.trajectory_processor import LocalTrajectoryProcessor
from infrastructure.trace.trajectory_store import CaptureIdentity, TrajectoryFileStore


def test_maintenance_preserves_past_due_archives_and_pending_files_until_scheduled_cleanup(tmp_path):
    clock = [datetime(2026, 10, 1, tzinfo=UTC)]
    store = TrajectoryFileStore(tmp_path, authorize=lambda _: None, clock=lambda: clock[0])
    identity = CaptureIdentity("tenant", "owner", "1", "42")
    paths = []
    for _ in range(2):
        with store.start(identity, str(uuid4()), str(uuid4()), core_type="smolagents") as writer:
            writer.finish("completed")
        paths.append(tmp_path / "tenant/owner/42/1" / f"{writer.trajectory_id}.otlp.jsonl")

    # A previous release could mark a deleted conversation before unlinking its file.
    with store._session(identity) as directory:
        meta = directory.read_json("meta.json")
        meta["runs"][1].update(cleanup_reason="conversation_deleted", capture_state="expired")
        store._save_manifest(directory, meta)
    saved = [path.read_bytes() for path in paths]
    clock[0] += timedelta(days=40)
    enabled = False

    def policy():
        return {"tenant": {"enabled": enabled, "retention_days": 7}}

    def startup():
        worker = LocalTrajectoryProcessor(
            store, lambda: None, maintenance_store=store, cleanup_policy_provider=policy,
        )
        worker._maintain()
        return worker

    disabled_worker = startup()
    clock[0] = disabled_worker._next_cleanup_at
    disabled_worker._maintain()
    assert [path.read_bytes() for path in paths] == saved
    assert store.manifest(identity)["runs"][0]["cleanup_reason"] is None

    enabled = True
    enabled_worker = startup()
    assert [path.read_bytes() for path in paths] == saved
    clock[0] = enabled_worker._next_cleanup_at
    enabled_worker._maintain()
    assert all(not path.exists() for path in paths)
    runs = store.manifest(identity)["runs"]
    assert runs[0]["cleanup_reason"] == "retention"
    assert all(run["file_deleted_at"] for run in runs)


def test_unpublished_legacy_cleanup_marker_respects_task_cutoff_and_writer_lock(tmp_path):
    marked = datetime(2026, 10, 1, tzinfo=UTC)
    store = TrajectoryFileStore(tmp_path, authorize=lambda _: None, clock=lambda: marked)
    identity = CaptureIdentity("tenant", "owner", "1", "42")
    with store.start(identity, str(uuid4()), str(uuid4()), core_type="smolagents") as writer:
        path = tmp_path / "tenant/owner/42/1" / f"{writer.trajectory_id}.otlp.jsonl"
        with store._session(identity) as directory:
            meta = directory.read_json("meta.json")
            run = meta["runs"][0]
            assert run["publication_no"] is None and run["finished_at"] is None
            run.update(
                capture_state="expired", cleanup_reason="conversation_deleted",
                cleanup_marked_at=marked.isoformat(),
            )
            store._save_manifest(directory, meta)
        eligible_at = marked + timedelta(days=7)
        before = store.cleanup(identity, before_days=7, now=eligible_at - timedelta(microseconds=1))
        assert before["deleted_runs"] == before["pending_runs"] == 0
        due = store.cleanup(identity, before_days=7, now=eligible_at)
        assert due["deleted_runs"] == 0 and due["pending_runs"] == 1
        assert due["next_turn"] == 0 and path.exists()
    retry = store.cleanup(identity, before_days=7, now=eligible_at, after_turn=due["next_turn"])
    assert retry["deleted_runs"] == 1 and retry["pending_runs"] == 0
    assert not path.exists()
