# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Archive exchange preserves native files and rejects invalid input atomically."""

import hashlib
import io
import json
import zipfile
from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from infrastructure.trace.trajectory_store import (
    CaptureIdentity,
    TrajectoryFileStore,
)
from ops.services.trajectory.access import Actor
from ops.services.trajectory.exchange import (
    ExchangeLimits,
    export_conversation,
    import_archive,
)
from ops.services.trajectory.primitives import QueryError, ReferenceStore
from ops.services.trajectory.service import TrajectoryService

BODY = '中文😀\\\n"' * 12000
ACTOR = Actor("admin", "t", "OPS")


@pytest.fixture
def source(tmp_path):
    store = TrajectoryFileStore(tmp_path / "traces", authorize=lambda _: None)
    owner = CaptureIdentity("t", "u", "1", "7")
    for index in range(3):
        run_id = str(uuid4())
        attrs = {
            "tenant.id": "t",
            "nexent.owner_user_id": "u",
            "conversation.id": "1",
            "nexent.trajectory_id": run_id,
            "openinference.span.kind": "AGENT",
            "nexent.record_id": "root",
            "nexent.core_type": "smolagents",
            "output.value": BODY,
            "session.id": "1",
            "nexent.trace_id": "1",
        }
        span = {
            "traceId": "a" * 32,
            "spanId": "1" * 16,
            "name": f"Agent {index}",
            "startTimeUnixNano": "1000000000",
            "endTimeUnixNano": "2000000000",
            "attributes": [
                {"key": key, "value": {"stringValue": value}}
                for key, value in attrs.items()
            ],
        }
        core = "jiuwen" if index == 1 else "smolagents"
        with store.start(owner, run_id, str(uuid4()), core_type=core) as writer:
            writer.append(
                [{"resourceSpans": [{"scopeSpans": [{"spans": [span]}]}]}],
                batch_id=str(uuid4()),
                expected_offset=0,
            )
            writer.finish("completed")
    catalog = Mock()
    catalog.tenants.return_value = ["t"]
    catalog.builtin_agent_ids.return_value = set()
    catalog.actor_active.return_value = True
    catalog.resolve.return_value = {
        "tenant_id": "t",
        "user_id": "u",
        "user_name": "Owner",
        "conversation_id": "1",
        "conversation_title": "Title",
        "agent_id": "7",
    }
    return TrajectoryService(store, catalog, ReferenceStore()), owner


def repack(raw, transform):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = {item.filename: archive.read(item) for item in archive.infolist()}
    transform(entries)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in entries.items():
            archive.writestr(name, body)
    return output.getvalue()


def test_online_and_imported_snapshots_use_each_runs_core(source):
    service, _ = source
    result = import_archive(io.BytesIO(export_conversation(service, ACTOR, "1")))
    for page, expected in zip(result["pages"], ("smolagents", "jiuwen", "smolagents"), strict=True):
        assert page["run"]["core_type"] == expected
        live = service.snapshot(ACTOR, "1", page["run"]["trajectory_id"])
        for snapshot in (live, page["snapshot"]):
            assert snapshot["nodes"][0]["attributes"]["nexent.core_type"] == expected


def test_export_preserves_every_native_run_and_full_unicode(source):
    service, owner = source
    raw = export_conversation(service, ACTOR, "1")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert len(archive.namelist()) == 4
        meta = json.loads(archive.read("t/u/7/1/meta.json"))
        for run in meta["runs"]:
            name = f"t/u/7/1/{run['trajectory_id']}.otlp.jsonl"
            body = archive.read(name)
            assert body == (service.archive.store.root / name).read_bytes()
            assert hashlib.sha256(body).hexdigest() == run["confirmed_sha256"]
    result = import_archive(io.BytesIO(raw))
    assert len(result["pages"]) == 3
    for page in result["pages"]:
        body = page["snapshot"]["nodes"][0]["output"]
        assert body["text"] == BODY and body["complete"] and body["content_id"] is None
    assert result["row"]["conversation_id"] == owner.conversation_id


@pytest.mark.parametrize("interrupted", [True, False])
def test_empty_archive_round_trips_only_when_partially_captured(source, interrupted):
    service, owner = source
    store = service.archive.store
    run_id = str(uuid4())
    with store.start(owner, run_id, str(uuid4()), core_type="jiuwen") as writer:
        if not interrupted:
            writer.finish("completed")
    if interrupted:
        store.recover(owner, run_id)

    raw = export_conversation(service, ACTOR, "1")
    if not interrupted:
        with pytest.raises(QueryError) as error:
            import_archive(io.BytesIO(raw))
        assert error.value.status == 422
        return

    pages = import_archive(io.BytesIO(raw))["pages"]
    assert len(pages) == 4
    assert pages[0]["snapshot"]["nodes"][0]["output"]["text"] == BODY
    assert pages[-1]["run"]["trajectory_id"] == run_id
    assert pages[-1]["run"]["availability"] == "partial"
    assert pages[-1]["snapshot"]["nodes"] == []
    assert pages[-1]["snapshot"]["root_node_id"] is None
    assert not pages[-1]["snapshot"]["coverage"]["complete"]


@pytest.mark.parametrize(
    "kind",
    ["traversal", "extra", "missing", "hash", "version", "ownership", "duplicate"],
)
def test_invalid_packages_are_rejected_without_partial_results(source, kind):
    raw = export_conversation(source[0], ACTOR, "1")

    def change(entries):
        meta_name = "t/u/7/1/meta.json"
        meta = json.loads(entries[meta_name])
        run_name = next(name for name in entries if name.endswith("jsonl"))
        if kind == "traversal":
            entries["../meta.json"] = entries.pop(meta_name)
        elif kind == "extra":
            entries["t/u/7/1/unrelated.txt"] = b"no"
        elif kind == "missing":
            del entries[run_name]
        elif kind == "hash":
            entries[run_name] += b" "
        else:
            if kind == "version":
                meta["schema_version"] = 999
            elif kind == "ownership":
                meta["tenant_id"] = "other"
            elif kind == "duplicate":
                meta["runs"].append(meta["runs"][0])
            entries[meta_name] = json.dumps(meta).encode()

    with pytest.raises(QueryError) as error:
        import_archive(io.BytesIO(repack(raw, change)))
    assert error.value.status == 422


def test_offline_import_ignores_source_retention_date(source):
    raw = export_conversation(source[0], ACTOR, "1")

    def change(entries):
        meta = json.loads(entries["t/u/7/1/meta.json"])
        for run in meta["runs"]:
            run["expires_at"] = "2000-01-01T00:00:00Z"
        entries["t/u/7/1/meta.json"] = json.dumps(meta).encode()

    assert len(import_archive(io.BytesIO(repack(raw, change)))["pages"]) == 3


def test_size_limit_and_empty_archive_are_explicit(source):
    with pytest.raises(QueryError) as error:
        export_conversation(
            source[0], ACTOR, "1", limits=ExchangeLimits(unpacked_bytes=100)
        )
    assert error.value.status == 413
    with pytest.raises(QueryError) as error:
        import_archive(io.BytesIO(b"invalid"))
    assert error.value.status == 422


def test_export_rechecks_authorization_before_returning(source):
    service, _ = source
    service.catalog.resolve.side_effect = [
        service.catalog.resolve.return_value,
        QueryError("trajectory_not_found", 404),
    ]
    with pytest.raises(QueryError) as error:
        export_conversation(service, ACTOR, "1")
    assert error.value.status == 404


def test_export_includes_past_due_files_and_does_not_rewrite_source_metadata(source):
    service, owner = source
    with service.archive.store._session(owner) as directory:
        meta = directory.read_json("meta.json")
        for run in meta["runs"]:
            run["finished_at"] = "2000-01-01T00:00:00Z"
            run["expires_at"] = "2000-02-01T00:00:00Z"
        service.archive.store._save_manifest(directory, meta)
    path = service.archive.store.root / "t/u/7/1/meta.json"
    before = path.read_bytes()
    exported = export_conversation(service, ACTOR, "1")
    assert len(import_archive(io.BytesIO(exported))["pages"]) == len(meta["runs"])
    assert path.read_bytes() == before


@pytest.mark.parametrize("change", ["missing", "cleanup", "expired_during_read"])
def test_export_does_not_return_a_missing_or_changed_snapshot(source, mocker, change):
    service, _ = source
    row = service.catalog.resolve.return_value
    manifest = service.archive.manifest(row)
    expected = ("snapshot_reset", 409)
    if change == "missing":
        mocker.patch.object(service.archive, "manifest", return_value=None)
        expected = ("nothing_to_export", 409)
    elif change == "cleanup":
        mocker.patch.object(
            service.archive,
            "manifest",
            side_effect=[
                manifest,
                {**manifest, "cleanup_version": manifest["cleanup_version"] + 1},
            ],
        )
    else:
        mocker.patch.object(
            service.archive, "opened", side_effect=QueryError("content_expired", 410)
        )
    with pytest.raises(QueryError) as error:
        export_conversation(service, ACTOR, "1")
    assert (error.value.code, error.value.status) == expected


@pytest.mark.parametrize(
    "limit", ["compressed_bytes", "unpacked_bytes", "meta_bytes", "response_bytes", "files"]
)
def test_import_rejects_each_size_budget(source, limit):
    raw = export_conversation(source[0], ACTOR, "1")
    with pytest.raises(QueryError) as error:
        import_archive(io.BytesIO(raw), limits=replace(ExchangeLimits(), **{limit: 1}))
    assert (error.value.code, error.value.status) == ("archive_too_large", 413)


@pytest.mark.parametrize(
    "change", ["duplicate_key", "nested_metadata", "schema_type", "bad_publication", "multi_conversation"]
)
def test_import_rejects_inconsistent_archive_metadata(source, change):
    raw = export_conversation(source[0], ACTOR, "1")

    def inconsistent(entries):
        path = "t/u/7/1/meta.json"
        if change == "duplicate_key":
            entries[path] = b'{"schema_version":1,' + entries[path][1:]
            return
        if change == "multi_conversation":
            entries["t/u/7/2/meta.json"] = entries[path]
            return
        meta = json.loads(entries[path])
        if change == "nested_metadata":
            value = []
            for _ in range(65):
                value = [value]
            meta["extra"] = value
        elif change == "schema_type":
            meta["schema_version"] = True
        else:
            meta["runs"][0]["publication_no"] = meta["publication_no"] + 1
        entries[path] = json.dumps(meta).encode()

    with pytest.raises(QueryError) as error:
        import_archive(io.BytesIO(repack(raw, inconsistent)))
    assert (error.value.code, error.value.status) == ("invalid_archive", 422)


@pytest.mark.parametrize("state,availability", [
    ("expired", "expired"), ("corrupt", "corrupt"), ("writing", "unarchived"),
    ("incomplete", "partial"), ("writing", None),
])
def test_import_respects_capture_state_and_only_reads_published_data(source, state, availability):
    raw = export_conversation(source[0], ACTOR, "1")

    def change(entries):
        path = "t/u/7/1/meta.json"
        meta = json.loads(entries[path])
        run = meta["runs"][0]
        run["capture_state"] = state
        if availability == "unarchived":
            run["publication_no"] = None
        if availability in {"expired", "corrupt", "unarchived"}:
            del entries[f"t/u/7/1/{run['trajectory_id']}.otlp.jsonl"]
        entries[path] = json.dumps(meta).encode()

    package = io.BytesIO(repack(raw, change))
    if availability is None:
        with pytest.raises(QueryError) as error:
            import_archive(package)
        assert (error.value.code, error.value.status) == ("invalid_archive", 422)
    else:
        first, *rest = import_archive(package)["pages"]
        assert first["run"]["availability"] == availability
        assert (first["snapshot"] is not None) == (availability == "partial")
        assert all(page["snapshot"] for page in rest)


def test_import_translates_spool_io_errors(source, mocker):
    raw = export_conversation(source[0], ACTOR, "1")
    mocker.patch(
        "ops.services.trajectory.exchange.tempfile.TemporaryFile",
        side_effect=OSError("disk unavailable"),
    )
    with pytest.raises(QueryError) as error:
        import_archive(io.BytesIO(raw))
    assert (error.value.code, error.value.status, error.value.retry_after) == (
        "storage_unavailable", 503, 2
    )
