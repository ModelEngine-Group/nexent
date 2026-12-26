# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Snapshot pages preserve ancestors, source bodies and publication bindings."""

import copy
from unittest.mock import Mock
from uuid import uuid4

import pytest

from nexent.monitor.trajectory.reader import (
    PREVIEW_BYTES,
    TrajectoryReadBudgetExceeded,
    read_text,
)
from nexent.monitor.trajectory.store import (
    CaptureIdentity,
    TrajectoryFileStore,
)
from ops.services.trajectory.access import Actor
from ops.services.trajectory.nodes import build_nodes
from ops.services.trajectory.primitives import QueryError, ReferenceStore
from ops.services.trajectory.inspection import TrajectoryService

ACTOR = Actor("admin", "t", "OPS")
BODY = '中文😀\n"\\' * 2048


@pytest.fixture
def captured(tmp_path):
    return capture(
        tmp_path,
        [
            ("root", "AGENT", {"input.value": "query", "output.value": "answer"}),
            ("first", "LLM", {"input.value": "query", "output.value": BODY}),
            ("second", "LLM", {"input.value": "query", "output.value": "answer"}),
        ],
    )


def capture(tmp_path, records, *, core_type="smolagents", root_end_ns=None):
    store = TrajectoryFileStore(tmp_path / "traces", authorize=lambda _: None)
    owner = CaptureIdentity("t", "u", "1", "7")
    run_id = str(uuid4())
    spans = []
    for index, (name, kind, bodies) in enumerate(records):
        attrs = {
            "tenant.id": "t",
            "nexent.owner_user_id": "u",
            "conversation.id": "1",
            "session.id": "1",
            "nexent.trace_id": "1",
            "nexent.trajectory_id": run_id,
            "openinference.span.kind": kind,
            "nexent.record_id": name,
            **bodies,
        }
        if index:
            attrs.setdefault("nexent.parent_record_id", "root")
        spans.append(
            {
                "traceId": "a" * 32,
                "spanId": f"{index + 1:016x}",
                "name": name,
                "startTimeUnixNano": str(1_001_000_000 + index * 1_000_000),
                "endTimeUnixNano": str(1_101_000_000 + index * 1_000_000),
                "attributes": [
                    {"key": k, "value": {"stringValue": v}} for k, v in attrs.items()
                ],
            }
        )
    if root_end_ns is not None:
        spans[0]["endTimeUnixNano"] = str(root_end_ns)
    with store.start(owner, run_id, str(uuid4()), core_type=core_type) as writer:
        writer.append(
            [{"resourceSpans": [{"scopeSpans": [{"spans": [span]}]}]} for span in spans],
            batch_id=str(uuid4()),
            expected_offset=0,
        )
        writer.finish("completed")
    catalog = Mock()
    catalog.tenants.return_value = ["t"]
    catalog.actor_active.return_value = True
    catalog.builtin_agent_ids.return_value = set()
    catalog.resolve.return_value = {
        "tenant_id": "t",
        "user_id": "u",
        "user_name": "Owner",
        "conversation_id": "1",
        "conversation_title": "Title",
        "agent_id": "7",
    }
    return TrajectoryService(store, catalog, ReferenceStore()), run_id


def test_pages_return_ancestors_once_and_reuse_parsed_archive(captured, mocker):
    service, run_id = captured
    build = mocker.patch(
        "ops.services.trajectory.inspection.build_nodes",
        wraps=build_nodes,
    )
    first = service.snapshot(ACTOR, "1", run_id, limit=1)
    assert [n["id"] for n in first["nodes"]] == ["root"]
    assert first["context_nodes"] == [] and not first["scope"]["complete"]
    second = service.snapshot(ACTOR, "1", run_id, cursor=first["next_cursor"], limit=1)
    assert [n["id"] for n in second["nodes"]] == ["first"]
    assert [n["id"] for n in second["context_nodes"]] == ["root"]
    last = service.snapshot(ACTOR, "1", run_id, cursor=second["next_cursor"], limit=1)
    assert [n["id"] for n in last["nodes"]] == ["second"] and last[
        "next_cursor"
    ] is None
    assert build.call_count == 1
    assert first["nodes"][0]["user"] == "Owner"
    assert all(not k.startswith("_") for k in first["nodes"][0])


def test_selected_node_uses_frozen_snapshot_and_content_has_original_bytes(captured):
    service, run_id = captured
    snapshot = service.snapshot(ACTOR, "1", run_id)
    assert snapshot["scope"]["complete"]
    selected = service.snapshot(
        ACTOR,
        "1",
        run_id,
        snapshot_id=snapshot["snapshot_id"],
        node_id="first",
        limit=1,
    )
    body = selected["nodes"][0]["output"]
    assert body["availability"] == "available" and not body["complete"]
    first = service.content(ACTOR, "1", body["content_id"], limit=17)
    second = service.content(
        ACTOR, "1", body["content_id"], offset=first["next_offset"], limit=1024 * 1024
    )
    assert first["text"] + second["text"] == BODY
    assert second["complete"] and second["next_offset"] == len(BODY.encode())
    assert second["offset_unit"] == "utf8_bytes" and second["char_count"] == len(BODY)


def test_large_cold_snapshot_reads_previews_only_for_selected_nodes(tmp_path, mocker):
    long_body = "x" * PREVIEW_BYTES + " tail"
    prefix = '中文😀\n"\\'
    preview = prefix + "x" * (PREVIEW_BYTES - len(prefix.encode()) - 1)
    late_output = preview + "😀尾部"
    large_bodies = {
        "input.value": "input " + long_body,
        "output.value": "output " + long_body,
        "nexent.reasoning.value": "reasoning " + long_body,
        "nexent.raw.value": "raw " + long_body,
    }
    service, run_id = capture(
        tmp_path,
        [
            ("root", "AGENT", {"input.value": "query", "output.value": "answer"}),
            *((f"model-{i}", "LLM", large_bodies) for i in range(169)),
            ("late", "LLM", {**large_bodies, "output.value": late_output}),
        ],
        core_type="jiuwen",
    )
    build = mocker.patch("ops.services.trajectory.inspection.build_nodes", wraps=build_nodes)
    read = mocker.patch("ops.services.trajectory.inspection.read_text", wraps=read_text)

    first = service.snapshot(ACTOR, "1", run_id, limit=1)

    assert [node["id"] for node in first["nodes"]] == ["root"]
    assert first["nodes"][0]["model_call_count"] == 170
    assert first["next_cursor"] and first["coverage"]["complete"]
    assert all(call.args[2] - call.args[1] < PREVIEW_BYTES for call in read.call_args_list)
    read.reset_mock()

    last = service.snapshot(
        ACTOR, "1", run_id, snapshot_id=first["snapshot_id"], node_id="late", limit=1
    )

    assert build.call_count == 1
    assert [node["id"] for node in last["nodes"]] == ["late"]
    assert [node["id"] for node in last["context_nodes"]] == ["root"]
    assert last["next_cursor"] is None
    hydrated = [
        call for call in read.call_args_list if call.args[2] - call.args[1] >= PREVIEW_BYTES
    ]
    assert len(hydrated) == 4
    assert all(call.kwargs["limit"] == PREVIEW_BYTES for call in hydrated)

    output = last["nodes"][0]["output"]
    assert output["text"] == output["preview"] == preview
    assert output["byte_count"] == len(late_output.encode())
    assert output["char_count"] == len(late_output) and not output["complete"]
    first_chunk = service.content(ACTOR, "1", output["content_id"], limit=7)
    last_chunk = service.content(
        ACTOR, "1", output["content_id"], offset=first_chunk["next_offset"], limit=32_768
    )
    assert first_chunk["text"] == "中文" and first_chunk["next_offset"] == 6
    assert first_chunk["text"] + last_chunk["text"] == late_output
    assert last_chunk["complete"] and last_chunk["next_offset"] == output["byte_count"]


@pytest.mark.parametrize("limit", [0, 501])
def test_snapshot_rejects_invalid_page_limit(captured, limit):
    service, run_id = captured
    with pytest.raises(QueryError, match="invalid_limit"):
        service.snapshot(ACTOR, "1", run_id, limit=limit)


def test_snapshot_reference_cannot_select_another_run_or_missing_node(captured):
    service, run_id = captured
    result = service.snapshot(ACTOR, "1", run_id)
    with pytest.raises(QueryError, match="invalid_reference"):
        service.snapshot(ACTOR, "1", str(uuid4()), snapshot_id=result["snapshot_id"])
    with pytest.raises(QueryError, match="trajectory_not_found"):
        service.snapshot(ACTOR, "1", run_id, node_id="missing")


def test_cleanup_invalidates_issued_snapshot(captured):
    service, run_id = captured
    result = service.snapshot(ACTOR, "1", run_id)
    original = service.archive.manifest
    service.archive.manifest = Mock(
        side_effect=lambda row: {**original(row), "cleanup_version": 1}
    )
    with pytest.raises(QueryError, match="snapshot_reset"):
        service.snapshot(ACTOR, "1", run_id, snapshot_id=result["snapshot_id"])


@pytest.mark.parametrize(
    "failure", [ValueError("bad node"), TrajectoryReadBudgetExceeded("budget")]
)
def test_load_converts_parser_failures_without_caching(captured, mocker, failure):
    service, run_id = captured
    mocker.patch("ops.services.trajectory.inspection.build_nodes", side_effect=failure)
    code = (
        "query_budget_exceeded"
        if isinstance(failure, TrajectoryReadBudgetExceeded)
        else "trajectory_corrupt"
    )
    with pytest.raises(QueryError, match=code):
        service.snapshot(ACTOR, "1", run_id)
    assert service.summaries.size == 0


def test_single_oversized_node_fails_instead_of_returning_empty_page(captured, mocker):
    service, run_id = captured
    original = service._dto
    mocker.patch.object(
        service,
        "_dto",
        side_effect=lambda *args: {**original(*args), "name": "x" * (8 * 1024 * 1024)},
    )
    with pytest.raises(QueryError, match="node_page_budget_exceeded"):
        service.snapshot(ACTOR, "1", run_id)


@pytest.mark.parametrize(
    "offset,limit", [(-1, 4), (True, 4), (0, True), (0, 3), (0, 1048577)]
)
def test_content_range_is_checked_before_reference_resolution(captured, offset, limit):
    service, _ = captured
    with pytest.raises(QueryError, match="invalid_content_range"):
        service.content(ACTOR, "1", "unknown", offset=offset, limit=limit)


@pytest.mark.parametrize(
    "change,code",
    [
        ({"conversation": "2"}, "trajectory_not_found"),
        ({"field": "secret"}, "invalid_content_source"),
        ({"bytes": 0}, "invalid_content_range"),
        ({"end": 10**12}, "invalid_content_range"),
    ],
)
def test_content_rejects_invalid_server_reference_coordinates(captured, change, code):
    service, run_id = captured
    result = service.snapshot(ACTOR, "1", run_id)
    body = result["nodes"][0]["input"]
    state = copy.deepcopy(service.references.resolve(body["content_id"], "content"))
    state.update(change)
    token = service.references.issue("content", state)
    with pytest.raises(QueryError, match=code):
        service.content(ACTOR, "1", token, offset=1)


def test_unsupported_body_encoding_is_explicit(captured):
    service, _ = captured
    assert service._body(None, None, None, None, {}, "input", {}, None, None) == {
        "availability": "unsupported_encoding",
        "text": None,
        "complete": False,
        "content_id": None,
    }


@pytest.mark.parametrize("root_end_ns", [None, 1_109_000_000])
def test_preparation_uses_the_full_execution_before_pagination(tmp_path, root_end_ns):
    service, run_id = capture(tmp_path, [
        ("root", "AGENT", {"nexent.trajectory.root": "true"}),
        ("model", "LLM", {"input.value": "question"}),
    ], root_end_ns=root_end_ns)
    page = service.snapshot(ACTOR, "1", run_id, limit=1)
    root, = page["nodes"]
    assert root["id"] == "root" and root["model_call_count"] == 1
    page = service.snapshot(ACTOR, "1", run_id, limit=1, cursor=page["next_cursor"])
    step, = page["nodes"]
    assert step["name"] == "agent.before_first_call" and step["duration_ms"] == 1
    assert page["context_nodes"] == [root]
    page = service.snapshot(ACTOR, "1", run_id, limit=1, cursor=page["next_cursor"])
    model, = page["nodes"]
    assert model["parent_id"] == root["id"] and step["finished_at"] == model["started_at"]
    if root_end_ns is not None:
        page = service.snapshot(ACTOR, "1", run_id, limit=1, cursor=page["next_cursor"])
        after, = page["nodes"]
        assert after["name"] == "agent.after_last_call" and after["duration_ms"] == 7
        assert after["started_at"] == model["finished_at"] and after["finished_at"] == root["finished_at"]
        assert page["context_nodes"] == [root] and root["direct_child_count"] == 3
    assert page["next_cursor"] is None


@pytest.mark.parametrize("progressive", [False, True])
def test_exact_lookup_recovers_folded_executor_without_changing_display(tmp_path, monkeypatch, progressive):
    from ops.services.trajectory import span_index

    monkeypatch.setattr(span_index, "MEMORY_SPANS", 1)
    service, run_id = capture(tmp_path, [
        ("root", "AGENT", {}),
        ("python_interpreter", "TOOL", {"output.value": "ok"}),
        ("code.execute", "CHAIN", {"input.value": "print(1)", "nexent.node.kind": "phase", "nexent.parent_record_id": "python_interpreter"}),
    ])
    # A single completed wrapper is folded only if it owns the code phase.
    regular = service.snapshot(ACTOR, "1", run_id, progressive=progressive)
    assert "python_interpreter" not in [n["id"] for n in regular["nodes"]]
    original = service.snapshot(ACTOR, "1", run_id, progressive=progressive, node_id="python_interpreter", limit=1)
    assert original["nodes"][0]["source"]["span_id"] == "0000000000000002"
    assert original["nodes"][0]["output"]["text"] == "ok"
    assert [n["id"] for n in original["context_nodes"]] == ["root"]
    following = service.snapshot(ACTOR, "1", run_id, progressive=progressive, cursor=original["next_cursor"])
    assert following["nodes"][0]["parent_id"] == "python_interpreter"
    assert [
        n["id"] for n in service.snapshot(ACTOR, "1", run_id, progressive=progressive)["nodes"]
    ] == [n["id"] for n in regular["nodes"]]
