# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""CHAT-TRAJECTORY-ARCHIVE-D2-001: actual HTTP archive contracts."""

import hashlib
import io
import json
import zipfile
from dataclasses import replace
from uuid import uuid4

import pytest
from ops.api.trajectory import routes as api
from ops.services.trajectory.exchange import ExchangeLimits
from trajectory_exchange import BODY, change_meta, exported, http_app, imported, rewrite, seed

pytestmark = [
    pytest.mark.case_id("CHAT-TRAJECTORY-ARCHIVE-D2-001"),
    pytest.mark.stage("D2"),
]


def test_archive_http_contract(tmp_path, monkeypatch):
    source = seed(tmp_path)
    with http_app(monkeypatch, source) as http:
        first = http.client.get(
            "/trajectory/conversations/123",
            params={"limit": 1},
            headers={"Authorization": "admin"},
        )
        assert len(first.json()["data"]["executions"]) == 1
        response = exported(http)
        assert response.headers["content-type"] == "application/zip"
        assert response.headers["content-length"] == str(len(response.content))
        assert (
            response.headers["content-disposition"]
            == 'attachment; filename="trajectory-123.zip"'
        )
        assert response.headers["cache-control"] == "private,no-store"
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            assert set(archive.namelist()) == {
                "source/owner/7/123/meta.json",
                *(f"source/owner/7/123/{run}.otlp.jsonl" for run in source.runs),
            }
        for actor, status in ((None, 401), ("user", 403), ("other", 404)):
            denied = http.client.post(
                "/trajectory/conversations/123/export",
                headers={"Authorization": actor} if actor else {},
            )
            assert (
                denied.status_code == status
                and denied.headers["cache-control"] == "private,no-store"
            )
            assert "Archive" not in denied.text
        assert imported(http, response.content, actor="user").status_code == 403
        assert imported(http, response.content, actor=None).status_code == 401
        assert (
            http.client.post(
                "/trajectory/conversations/invalid/export",
                headers={"Authorization": "admin"},
            ).status_code
            == 422
        )
        limits = ExchangeLimits()
        monkeypatch.setattr(
            api, "configured_limits", lambda: replace(limits, compressed_bytes=100)
        )
        assert exported_too_large(http) == 413
        assert imported(http, response.content).status_code == 413


def exported_too_large(http):
    return http.client.post(
        "/trajectory/conversations/123/export", headers={"Authorization": "admin"}
    ).status_code


def test_archive_http_round_trips_shared_request_bodies(tmp_path, monkeypatch):
    history = {"role": "user", "content": '之前的消息😀\\\n"' * 7000}
    tool = {"type": "function", "function": {"name": "lookup", "description": "search " * 200}}
    bodies = [
        {"messages": [history, {"role": "user", "content": f"next-{turn}"}], "tools": [tool]}
        for turn in range(2)
    ]
    source = seed(tmp_path, count=2, model_inputs=bodies)
    runs = source.store.manifest(source.owner)["runs"]
    hashes = [set(run["body_blocks"]) for run in runs]
    assert len(hashes[0]) == len(hashes[1]) == 3
    expected = [json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for body in bodies]
    directory = tmp_path / "source/owner/7/123"
    blocks = directory / ".bodies"
    assert len(list(blocks.glob("*.json"))) == 4
    shared = set()
    for item in (history, tool):
        original = json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        digest = hashlib.sha256(original).hexdigest()
        assert (blocks / f"{digest}.json").read_bytes() == original
        shared.add(digest)
    assert hashes[0] & hashes[1] == shared
    assert max(file.stat().st_size for file in blocks.glob("*.json")) > 64 * 1024

    with http_app(monkeypatch, source) as http:
        for run_id, text in zip(source.runs, expected, strict=True):
            url = "/trajectory/conversations/123"
            headers = {"Authorization": "admin"}
            snapshot = http.client.get(f"{url}/snapshot", params={"trajectory_id": run_id}, headers=headers)
            assert snapshot.status_code == 200
            node = next(node for node in snapshot.json()["data"]["nodes"] if node["kind"] == "model")
            for slot, original in (("input", text), ("raw", '{"request":' + text + '}')):
                content = node[slot]
                assert not content["complete"] and original.startswith(content["preview"])
                parts, offset = [], 0
                while offset < content["byte_count"]:
                    response = http.client.get(
                        f"{url}/contents/{content['content_id']}",
                        params={"offset": offset, "limit": 32001}, headers=headers,
                    )
                    assert response.status_code == 200
                    chunk = response.json()["data"]
                    assert offset < chunk["next_offset"] <= offset + 32001
                    parts.append(chunk["text"])
                    offset = chunk["next_offset"]
                assert "".join(parts) == original
        raw = exported(http).content

    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        base = "source/owner/7/123"
        meta = json.loads(archive.read(f"{base}/meta.json"))
        assert set(archive.namelist()) == {f"{base}/meta.json", *(f"{base}/{run}.otlp.jsonl" for run in source.runs)}
        for run in meta["runs"]:
            data = archive.read(f"{base}/{run['trajectory_id']}.otlp.jsonl")
            assert run["confirmed_bytes"] == len(data)
            assert run["confirmed_sha256"] == hashlib.sha256(data).hexdigest()
            assert "body_blocks" not in run and b"nexent.body.v1" not in data

    with http_app(monkeypatch) as target:
        response = imported(target, raw)
        assert response.status_code == 200
        pages = response.json()["data"]["pages"]
        for page, expected_input in zip(pages, expected, strict=True):
            nodes = page["snapshot"]["nodes"]
            node = next(node for node in nodes if node["kind"] == "model")
            assert node["input"]["text"] == expected_input
            assert node["raw"]["text"] == '{"request":' + expected_input + '}'
            assert next(node for node in nodes if node["kind"] == "tool")["output"]["text"] == BODY


def test_archive_http_round_trips_context_bodies(tmp_path, monkeypatch):
    system = {"role": "system", "content": "仅供验证的完整系统提示词😀" * 2500}
    history = {"role": "user", "content": "compression history"}
    summary = {"role": "assistant", "content": "compressed summary"}
    before = json.dumps({"system_messages": [system], "tail_messages": [history], "tools": []}, ensure_ascii=False)
    after = json.dumps([system, summary], ensure_ascii=False)
    request = json.dumps({"model": "fixture", "messages": [system, summary]}, ensure_ascii=False)
    bodies = {
        ("context.assemble", "input"): before,
        ("context.assemble", "output"): after,
        ("provider.generate", "input"): request,
    }
    source = seed(tmp_path, count=1, extra_spans=(
        ("context.assemble", {"openinference.span.kind": "CHAIN", "input.value": before, "output.value": after}),
        ("provider.generate", {
            "openinference.span.kind": "CHAIN", "model.request_id": "r1", "input.value": request,
            "input.preview": system["content"][:80],
        }),
    ))
    physical = tmp_path / "source/owner/7/123" / f"{source.runs[0]}.otlp.jsonl"
    assert system["content"] not in physical.read_text()
    message = json.dumps(system, ensure_ascii=False).encode()
    digest = hashlib.sha256(message).hexdigest()
    assert (physical.parent / ".bodies" / f"{digest}.json").read_bytes() == message

    with http_app(monkeypatch, source) as http:
        response = http.client.get(
            "/trajectory/conversations/123/snapshot",
            params={"trajectory_id": source.runs[0]}, headers={"Authorization": "admin"},
        )
        assert response.status_code == 200
        assert {node["id"] for node in response.json()["data"]["nodes"]} == {"node-1", "node-2", "node-3"}
        portable = exported(http).content

    with zipfile.ZipFile(io.BytesIO(portable)) as archive:
        data = archive.read(f"source/owner/7/123/{source.runs[0]}.otlp.jsonl")
        restored = {}
        for line in data.splitlines():
            for resource in json.loads(line)["resourceSpans"]:
                for scope in resource["scopeSpans"]:
                    for span in scope["spans"]:
                        restored[span["name"]] = {item["key"]: item["value"] for item in span["attributes"]}
        for (name, field), original in bodies.items():
            assert restored[name][f"{field}.value"]["stringValue"] == original
        assert restored["provider.generate"]["input.preview"]["stringValue"] == system["content"][:80]

    with http_app(monkeypatch) as target:
        response = imported(target, portable)
        assert response.status_code == 200
        nodes = response.json()["data"]["pages"][0]["snapshot"]["nodes"]
        assert {node["id"] for node in nodes} == {"node-1", "node-2", "node-3"}


def test_archive_http_import_validation(tmp_path, monkeypatch):
    source = seed(tmp_path)
    with http_app(monkeypatch, source) as http:
        raw = exported(http).content
    with http_app(monkeypatch) as target:
        response = imported(target, raw)
        assert (
            response.status_code == 200
            and response.headers["cache-control"] == "private,no-store"
        )
        assert len(response.json()["data"]["pages"]) == 3
        for edit in (
            lambda entries: change_meta(
                entries, lambda meta: meta.update(schema_version=2)
            ),
            lambda entries: entries.pop(
                next(name for name in entries if name.endswith("jsonl"))
            ),
            lambda entries: entries.update(
                {next(name for name in entries if name.endswith("jsonl")): b"invalid"}
            ),
            lambda entries: change_meta(
                entries, lambda meta: meta.update(owner_user_id="someone")
            ),
        ):
            invalid = imported(target, rewrite(raw, edit))
            assert invalid.status_code == 422
            assert "data" not in invalid.json()
        assert imported(target, b"broken").status_code == 422


def test_archive_http_round_trips_empty_interrupted_execution(tmp_path, monkeypatch):
    source = seed(tmp_path, count=1)
    run_id = str(uuid4())
    with source.store.start(source.owner, run_id, str(uuid4()), core_type="jiuwen"):
        pass
    source.store.recover(source.owner, run_id)

    with http_app(monkeypatch, source) as http:
        raw = exported(http).content
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert archive.read(f"source/owner/7/123/{run_id}.otlp.jsonl") == b""

    with http_app(monkeypatch) as target:
        response = imported(target, raw)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private,no-store"
        completed, interrupted = response.json()["data"]["pages"]
        assert completed["run"]["trajectory_id"] == source.runs[0]
        assert completed["snapshot"]["nodes"][0]["output"]["text"] == "answer"
        assert interrupted["run"]["trajectory_id"] == run_id
        assert interrupted["run"]["availability"] == "partial"
        assert interrupted["snapshot"]["nodes"] == []
        assert interrupted["snapshot"]["root_node_id"] is None
        assert not interrupted["snapshot"]["coverage"]["complete"]


def test_archive_http_missing_states_and_snapshot_recheck(tmp_path, monkeypatch):
    source = seed(tmp_path)
    with source.store._session(source.owner) as directory:
        meta = directory.read_json("meta.json")
        meta["runs"][0].update(capture_state="incomplete")
        meta["runs"][1].update(capture_state="expired", cleanup_reason="retention")
        meta["runs"][2].update(capture_state="writing", publication_no=None)
        source.store._save_manifest(directory, meta)
    with http_app(monkeypatch, source) as http:
        raw = exported(http).content
        response = imported(http, raw)
        assert [
            page["run"]["availability"] for page in response.json()["data"]["pages"]
        ] == ["partial", "expired", "unarchived"]
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            assert len(archive.namelist()) == 2
        original = source.service.recheck

        def changed(actor, row):
            with source.store._session(source.owner) as directory:
                current = directory.read_json("meta.json")
                current["cleanup_version"] += 1
                source.store._save_manifest(directory, current)
            return original(actor, row)

        monkeypatch.setattr(source.service, "recheck", changed)
        assert (
            http.client.post(
                "/trajectory/conversations/123/export",
                headers={"Authorization": "admin"},
            ).status_code
            == 409
        )
        with source.store._session(source.owner) as directory:
            current = directory.read_json("meta.json")
            current["runs"][0].update(capture_state="expired", cleanup_reason="manual")
            source.store._save_manifest(directory, current)
        assert (
            http.client.post(
                "/trajectory/conversations/123/export",
                headers={"Authorization": "admin"},
            ).status_code
            == 409
        )
