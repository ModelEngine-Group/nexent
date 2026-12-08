# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from infrastructure.trace.trajectory_io import TrajectoryCorrupt
from infrastructure.trace.trajectory_reader import JSONReader
from infrastructure.trace.trajectory_store import CaptureIdentity, TrajectoryFileStore


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def add_model_run(store, identity, body, now):
    run_id = str(uuid4())
    raw = {"request": body, "response": {"status_code": 200, "body": "answer"}}
    attributes = {
        "tenant.id": identity.tenant_id,
        "nexent.owner_user_id": identity.owner_user_id,
        "conversation.id": identity.conversation_id,
        "session.id": identity.conversation_id,
        "nexent.trace_id": identity.conversation_id,
        "nexent.trajectory_id": run_id,
        "input.value": encoded(body),
        "nexent.raw.value": encoded(raw),
    }
    span = {
        "traceId": uuid4().hex,
        "spanId": uuid4().hex[:16],
        "name": "model.attempt",
        "attributes": [{"key": key, "value": {"stringValue": value}} for key, value in attributes.items()],
    }
    with store.start(identity, run_id, str(uuid4()), core_type="jiuwen", started_at=now) as writer:
        writer.append([{"resourceSpans": [{"scopeSpans": [{"spans": [span]}]}]}],
                      batch_id=str(uuid4()), expected_offset=0)
        writer.finish("completed", finished_at=now)
    return run_id, encoded(raw)


@pytest.mark.parametrize("legacy_history", [False, True], ids=["json-file", "legacy-block"])
def test_request_blocks_reuse_and_cleanup(tmp_path, legacy_history):
    from infrastructure.trace.trajectory_bodies import body_locations, body_strings

    store = TrajectoryFileStore(tmp_path, authorize=lambda _: None)
    identity = CaptureIdentity("t", "u", "1", "7")
    now = datetime.now(UTC)
    history = {"role": "user", "content": '中文😀\\\n"' * 4000}
    tool = {"name": "lookup", "description": "definition " * 200}
    first = {"messages": [history], "tools": [tool], "temperature": 0}
    next_message = {"role": "user", "content": "next"}
    second = {**first, "messages": [history, next_message], "temperature": 1}
    folder = tmp_path / "t/u/7/1"
    storage = folder / ".bodies"
    history_bytes = encoded(history).encode()
    history_hash = hashlib.sha256(history_bytes).hexdigest()
    history_file = storage / f"{history_hash}.json"
    first_id, _ = add_model_run(store, identity, first, now - timedelta(days=2))
    assert history_file.read_bytes() == history_bytes
    if legacy_history:
        history_file = history_file.rename(history_file.with_suffix(".block"))
    second_id, raw = add_model_run(store, identity, second, now)
    old, new = store.manifest(identity)["runs"]
    blocks = list(storage.glob("*.json")) + list(storage.glob("*.block"))
    next_hash = hashlib.sha256(encoded(next_message).encode()).hexdigest()
    assert set(new["body_blocks"]) - set(old["body_blocks"]) == {next_hash}
    assert len(blocks) == len(new["body_blocks"]) == 4
    assert history_file.read_bytes() == history_bytes
    assert (storage / f"{next_hash}.json").read_text() == encoded(next_message)
    assert new["confirmed_bytes"] < len(encoded(second).encode()) // 2
    other_identity = CaptureIdentity("t", "u", "2", "7")
    add_model_run(store, other_identity, second, now)
    other_folder = tmp_path / "t/u/7/2/.bodies"
    assert {path.stem for path in other_folder.glob("*.json")} == {path.stem for path in blocks}

    result = store.cleanup(identity, before_days=1, now=now)
    assert result["deleted_runs"] == 1
    assert not (folder / f"{first_id}.otlp.jsonl").exists()
    assert all(block.exists() for block in blocks)
    with store._session(identity, read_only=True) as directory:
        fd = directory.open(f"{second_id}.otlp.jsonl", os.O_RDONLY)
        try:
            request = next(JSONReader(fd, new["confirmed_bytes"]).requests())
            locations = body_locations(request["resourceSpans"][0]["scopeSpans"][0]["spans"][0])
            for key, expected in (("input.value", encoded(second)), ("nexent.raw.value", raw)):
                assert "".join(body_strings(directory, fd, locations[key], lambda **_: None)) == expected
            history_file.write_bytes(bytes([history_bytes[0] ^ 1]) + history_bytes[1:])
            with pytest.raises(TrajectoryCorrupt):
                list(body_strings(directory, fd, locations["input.value"], lambda **_: None))
        finally:
            os.close(fd)

    assert store.cleanup(identity, before_days=1, now=store.clock() + timedelta(days=2))["deleted_runs"] == 1
    assert not any(block.exists() for block in blocks)
    assert all((other_folder / f"{block.stem}.json").is_file() for block in blocks)


def test_failed_confirmation_reclaims_only_unconfirmed_blocks(tmp_path, monkeypatch):
    store = TrajectoryFileStore(tmp_path, authorize=lambda _: None)
    identity = CaptureIdentity("t", "u", "1", "7")
    now = datetime.now(UTC)
    history = {"role": "user", "content": "old " * 1000}
    add_model_run(store, identity, {"messages": [history]}, now)
    retained = set(store.manifest(identity)["runs"][0]["body_blocks"])
    save_manifest = store._save_manifest

    def fail_confirmation(directory, meta):
        if meta["runs"][-1].get("body_blocks"):
            raise OSError("unconfirmed metadata")
        return save_manifest(directory, meta)

    with monkeypatch.context() as patch:
        patch.setattr(store, "_save_manifest", fail_confirmation)
        with pytest.raises(OSError, match="unconfirmed metadata"):
            add_model_run(store, identity, {"messages": [history, {"content": "new " * 1000}]}, now)

    run = store.manifest(identity)["runs"][-1]
    assert run["confirmed_bytes"] == 0 and "body_blocks" not in run
    folder = tmp_path / "t/u/7/1/.bodies"
    assert {path.stem for path in folder.glob("*.json")} > retained
    store.recover(identity, run["trajectory_id"])
    store.reconcile(identity)
    assert {path.stem for path in folder.glob("*.json")} == retained


def test_context_and_logical_inputs_reuse_exactly_encoded_items():
    from infrastructure.trace.trajectory_bodies import PREFIX, compact_request

    system = {"role": "system", "content": "规则😀" * 2000}
    tool = {"type": "function", "function": {"name": "lookup"}}
    message = json.dumps(system, ensure_ascii=False).encode()
    digest = hashlib.sha256(message).hexdigest()
    before = {"system_messages": [system], "tail_messages": [{"role": "user", "content": "before"}], "tools": [tool]}
    after = [system, {"role": "assistant", "content": "summary"}]
    logical = {"model": "demo", "messages": after, "tools": [tool]}

    def span(name, **attrs):
        return {"name": name, "attributes": [{"key": key, "value": {"stringValue": value}} for key, value in attrs.items()]}

    contexts = span("context.assemble", **{
        "input.value": json.dumps(before, ensure_ascii=False),
        "output.value": json.dumps(after, ensure_ascii=False),
    })
    wrapper = span("provider.generate", **{
        "openinference.span.kind": "CHAIN", "model.request_id": "r1",
        "input.value": json.dumps(logical, ensure_ascii=False),
    })
    for record in (contexts, wrapper):
        blocks, changed = compact_request(record)
        assert changed and blocks[digest] == message
        for attr in record["attributes"]:
            if attr["key"] in {"input.value", "output.value"}:
                assert attr["value"]["stringValue"].startswith(PREFIX)
                assert system["content"] not in attr["value"]["stringValue"]

    unsupported = span("context.assemble", **{"input.value": "  {\"messages\":[\"custom\"]}\n"})
    unrelated = span("tool.run", **{"input.value": json.dumps(logical, ensure_ascii=False)})
    assert compact_request(unsupported) == compact_request(unrelated) == ({}, False)
