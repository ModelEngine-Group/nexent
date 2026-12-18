# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Cover the Ops read and exchange boundaries for compacted trajectory bodies."""

import hashlib
import io
import json
import zipfile
from datetime import timedelta

import pytest

from infrastructure.trace.trajectory_reader import PREVIEW_BYTES, TrajectoryReadBudgetExceeded
from infrastructure.trace.trajectory_store import CaptureIdentity
from ops.services.trajectory.exchange import export_conversation, import_archive
from ops.services.trajectory.primitives import QueryError
from test.backend.services.trajectory.test_exchange import repack
from test.backend.services.trajectory.test_snapshot_pages import ACTOR, capture

OWNER = CaptureIdentity("t", "u", "1", "7")
PREFIX = "t/u/7/1"
MODEL_NODE = "model.attempt"


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@pytest.fixture
def compacted(tmp_path):
    content = '中文😀\\\n"'
    message = {"role": "user", "content": content * (PREVIEW_BYTES // len(content.encode()) + 1)}
    request = {"messages": [message], "model": "fixture-model"}
    expected = {
        "input": _encoded(request),
        "raw": _encoded({"request": request, "response": {"body": "answer"}}),
    }
    service, run_id = capture(
        tmp_path,
        [
            ("root", "AGENT", {"input.value": "root input"}),
            (MODEL_NODE, "LLM", {"input.value": expected["input"], "nexent.raw.value": expected["raw"]}),
        ],
    )
    store = service.archive.store
    digest = hashlib.sha256(_encoded(message).encode()).hexdigest()
    run = store.manifest(OWNER)["runs"][0]
    assert digest in run["body_blocks"]
    return service, run_id, expected, store.root / PREFIX / ".bodies" / f"{digest}.json"


def _model_body(service, run_id, slot):
    snapshot = service.snapshot(ACTOR, OWNER.conversation_id, run_id)
    node = next(node for node in snapshot["nodes"] if node["id"] == MODEL_NODE)
    return node[slot]


@pytest.mark.parametrize("slot", ["input", "raw"])
def test_preview_and_content_restore_compacted_bytes(compacted, slot):
    service, run_id, bodies, _ = compacted
    original = bodies[slot]
    body = _model_body(service, run_id, slot)
    assert body["availability"] == "available" and not body["complete"]
    assert body["preview"] and original.startswith(body["preview"])
    assert body["byte_count"] == len(original.encode())
    assert body["char_count"] == len(original)

    first = service.content(ACTOR, OWNER.conversation_id, body["content_id"], limit=173)
    assert first["offset_unit"] == "utf8_bytes"
    assert first["offset"] == 0 and not first["complete"]
    assert first["next_offset"] == len(first["text"].encode()) <= 173
    last = service.content(
        ACTOR, OWNER.conversation_id, body["content_id"], offset=first["next_offset"]
    )
    assert last["offset"] == first["next_offset"]
    assert last["complete"] and last["next_offset"] == body["byte_count"]
    assert first["text"] + last["text"] == original


@pytest.mark.parametrize(
    ("change", "code", "status"),
    [
        ("missing_block", "trajectory_corrupt", 503),
        ("cleaned", "snapshot_reset", 409),
        ("removed_directory", "snapshot_reset", 409),
    ],
)
def test_missing_compacted_body_rechecks_capture_state(compacted, mocker, change, code, status):
    from infrastructure.trace.trajectory_bodies import body_strings

    service, run_id, _, block = compacted
    body = _model_body(service, run_id, "input")
    store = service.archive.store

    def read_after_storage_change(*args, **kwargs):
        if change == "cleaned":
            assert store.cleanup(OWNER, before_days=1, now=store.clock() + timedelta(days=2))["deleted_runs"] == 1
        else:
            block.unlink()
            if change == "removed_directory":
                (store.root / PREFIX).rename(store.root.parent / "removed-conversation")
        return body_strings(*args, **kwargs)

    mocker.patch("ops.services.trajectory.inspection.body_strings", side_effect=read_after_storage_change)
    with pytest.raises(QueryError) as error:
        service.content(ACTOR, OWNER.conversation_id, body["content_id"])
    assert (error.value.code, error.value.status) == (code, status)


def test_compacted_export_expands_bodies_and_preserves_source(compacted):
    service, run_id, expected, _ = compacted
    folder = service.archive.store.root / PREFIX
    name = f"{run_id}.otlp.jsonl"
    original_meta = (folder / "meta.json").read_bytes()
    original_file = (folder / name).read_bytes()

    data = export_conversation(service, ACTOR, OWNER.conversation_id)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert set(archive.namelist()) == {f"{PREFIX}/meta.json", f"{PREFIX}/{name}"}
        restored = archive.read(f"{PREFIX}/{name}")
        (exported,) = json.loads(archive.read(f"{PREFIX}/meta.json"))["runs"]
        assert "body_blocks" not in exported
        assert exported["confirmed_bytes"] == exported["file_bytes"] == len(restored)
        assert len(restored) > len(original_file)
        restored_hash = hashlib.sha256(restored).hexdigest()
        assert exported["confirmed_sha256"] == exported["file_sha256"] == restored_hash

    (page,) = import_archive(io.BytesIO(data))["pages"]
    model = next(node for node in page["snapshot"]["nodes"] if node["id"] == MODEL_NODE)
    for slot, original in expected.items():
        assert model[slot]["text"] == original and model[slot]["complete"]
    assert (folder / "meta.json").read_bytes() == original_meta
    assert (folder / name).read_bytes() == original_file


@pytest.mark.parametrize("local_reference", ["manifest", "otlp"])
def test_portable_import_rejects_local_body_references(compacted, local_reference):
    service, run_id, _, _ = compacted
    data = export_conversation(service, ACTOR, OWNER.conversation_id)
    folder = service.archive.store.root / PREFIX

    def insert_reference(entries):
        meta_path = f"{PREFIX}/meta.json"
        meta = json.loads(entries[meta_path])
        (run,) = meta["runs"]
        if local_reference == "manifest":
            run["body_blocks"] = []
        else:
            name = f"{run_id}.otlp.jsonl"
            content = (folder / name).read_bytes()
            run["confirmed_bytes"] = run["file_bytes"] = len(content)
            run["confirmed_sha256"] = run["file_sha256"] = hashlib.sha256(content).hexdigest()
            entries[f"{PREFIX}/{name}"] = content
        entries[meta_path] = _encoded(meta).encode()

    with pytest.raises(QueryError) as error:
        import_archive(io.BytesIO(repack(data, insert_reference)))
    assert (error.value.code, error.value.status) == ("invalid_archive", 422)
    expected = (
        "Duplicate or invalid execution"
        if local_reference == "manifest"
        else "Portable archive contains a local body reference"
    )
    assert str(error.value.__cause__) == expected


def test_compacted_export_maps_decoder_budget_failure(compacted, mocker):
    service, _, _, _ = compacted
    mocker.patch(
        "ops.services.trajectory.exchange.inline_chunks",
        side_effect=TrajectoryReadBudgetExceeded("controlled decoder budget"),
    )
    with pytest.raises(QueryError) as error:
        export_conversation(service, ACTOR, OWNER.conversation_id)
    assert (error.value.code, error.value.status) == ("archive_too_large", 413)
