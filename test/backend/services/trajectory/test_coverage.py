# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Separate conversation source completeness from the currently returned page."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from ops.services.trajectory.access import Actor
from ops.services.trajectory.archive import Archive
from ops.services.trajectory.pg_collection import records
from ops.services.trajectory.primitives import QueryError, ReferenceStore
from ops.services.trajectory.inspection import TrajectoryService


@pytest.fixture
def service():
    now = datetime.now(UTC)
    catalog = Mock()
    catalog.builtin_agent_ids.return_value = set()
    catalog.tenants.return_value = ["t"]
    catalog.actor_active.return_value = True
    catalog.resolve.return_value = {
        "tenant_id": "t",
        "user_id": "u",
        "conversation_id": "1",
        "conversation_title": "Title",
    }
    catalog.message_upper.return_value = 3
    catalog.messages.return_value = []
    runs = [
        {
            "trajectory_id": str(uuid4()),
            "turn_no": i,
            "publication_no": i,
            "root_agent_id": "7",
            "core_type": "smolagents",
            "business_status": "completed",
            "capture_state": "ready",
            "started_at": now.isoformat(),
            "finished_at": now.isoformat(),
            "expires_at": (now + timedelta(days=30)).isoformat(),
        }
        for i in (1, 2)
    ]
    meta = {
        "runs": runs,
        "publication_no": 2,
        "cleanup_version": 0,
        "captured_from_start": True,
    }
    result = TrajectoryService(Mock(), catalog, ReferenceStore())
    result.archive = SimpleNamespace(
        manifest=Mock(return_value=meta),
        available=lambda run: Archive.available(result.archive, run),
        store=SimpleNamespace(retention_days=30, clock=lambda: now),
    )
    return result


def view(service, **kwargs):
    return service.conversation(Actor("admin", "t", "OPS"), "1", **kwargs)


def messages():
    return [
        {
            "message_id": str(i),
            "preview": "你好",
            "char_count": 2,
            "byte_count": 6,
            "hash": str(i),
        }
        for i in (1, 2)
    ]


@pytest.mark.parametrize("state", ["partial", "corrupt", "unarchived", "expired"])
def test_hidden_execution_state_changes_source_coverage(service, state):
    meta = service.archive.manifest.return_value
    hidden = meta["runs"][1]
    if state == "partial":
        hidden["capture_state"] = "incomplete"
    elif state == "unarchived":
        hidden["capture_state"] = "writing"
        hidden["publication_no"] = None
    elif state == "expired":
        hidden.update(capture_state="expired", cleanup_reason="retention")
    else:
        hidden["capture_state"] = "corrupt"

    result = view(service, limit=1)
    assert len(result["executions"]) == 1
    assert result["executions"][0]["availability"] == "available"
    coverage = result["coverage"]
    assert coverage["complete"] is False
    assert state in coverage["reasons"]
    assert coverage["conversation"]["complete"] is False
    assert state in coverage["conversation"]["reasons"]
    window = coverage["retention_window"]
    assert window["complete"] is (state == "expired")
    if state == "expired":
        assert window["execution_count"] == 1
        assert "expired" not in window["reasons"]
    else:
        assert state in window["reasons"]


def test_manual_cleanup_in_manifest_invalidates_retained_scope(service):
    meta = service.archive.manifest.return_value
    meta["runs"][1].update(cleanup_reason="manual", capture_state="expired")
    coverage = view(service, limit=1)["coverage"]
    assert coverage["retention_window"]["complete"] is False
    assert "had_manual_cleanup" in coverage["retention_window"]["reasons"]
    assert coverage["retention_window"]["execution_count"] == 1
    assert "expired" in coverage["conversation"]["reasons"]


def test_cleanup_during_final_authorization_updates_states_and_coverage(service):
    row = service.catalog.resolve.return_value
    runs = service.archive.manifest.return_value["runs"]

    def resolve(*args, **kwargs):
        if service.catalog.resolve.call_count == 2:
            for run in runs:
                run.update(capture_state="expired", cleanup_reason="retention")
        return row

    service.catalog.resolve.side_effect = resolve
    result = view(service, include="messages", limit=1)
    assert result["availability"] == "expired"
    assert result["executions"][0]["availability"] == "expired"
    assert result["coverage"]["chat"]["complete"] is True
    assert "expired" in result["coverage"]["conversation"]["reasons"]
    assert result["coverage"]["retention_window"]["complete"] is True
    assert result["coverage"]["retention_window"]["execution_count"] == 0


def test_manifest_disappearance_invalidates_conversation_snapshot(service):
    initial = service.archive.manifest.return_value
    service.archive.manifest.side_effect = [initial, None]
    with pytest.raises(QueryError, match="snapshot_reset") as error:
        view(service)
    assert error.value.status == 409


@pytest.mark.parametrize(
    "flag", ["has_uncaptured_history", "had_capture_gap", "had_manual_cleanup"]
)
def test_unlocalized_history_gaps_are_not_claimed_complete(service, flag):
    service.archive.manifest.return_value[flag] = True
    coverage = view(service)["coverage"]
    assert coverage["retention_window"]["complete"] is False
    assert flag in coverage["retention_window"]["reasons"]
    assert coverage["conversation"]["complete"] is False


def test_unknown_capture_start_is_reported_in_both_trajectory_scopes(service):
    service.archive.manifest.return_value["captured_from_start"] = False
    coverage = view(service)["coverage"]
    for scope in ("retention_window", "conversation"):
        assert coverage[scope]["complete"] is False
        assert "capture_start_unknown" in coverage[scope]["reasons"]


def test_uncaptured_trajectory_does_not_hide_readable_chat(service):
    service.archive.manifest.return_value = None
    service.catalog.messages.return_value = messages()[:1]
    result = view(service, include="messages")
    coverage = result["coverage"]
    assert coverage["chat"]["complete"] is True
    assert coverage["chat"]["has_more"] is False
    assert result["messages"][0]["preview"] == "你好"
    for scope in ("retention_window", "conversation"):
        assert coverage[scope]["complete"] is False
        assert "not_captured" in coverage[scope]["reasons"]
    assert coverage["retention_window"]["execution_count"] == 0


def test_new_publication_does_not_change_old_snapshot_coverage(service):
    initial = view(service)
    meta = service.archive.manifest.return_value
    meta["runs"].append(
        {
            **meta["runs"][0],
            "trajectory_id": str(uuid4()),
            "turn_no": 3,
            "publication_no": 3,
            "capture_state": "incomplete",
        }
    )
    meta["publication_no"] = 3
    old = view(service, snapshot_id=initial["snapshot_id"])
    assert old["coverage"] == initial["coverage"]
    assert old["coverage"]["retention_window"]["execution_count"] == 2
    refreshed = view(service)
    assert refreshed["coverage"]["retention_window"]["execution_count"] == 3
    assert "partial" in refreshed["coverage"]["conversation"]["reasons"]


def test_legacy_list_bound_cursor_resets_and_fresh_detail_reads_latest_run(service):
    actor = Actor("admin", "t", "OPS")
    row = service.catalog.resolve.return_value
    meta = service.archive.manifest.return_value
    legacy_state = {
        **service.binding(actor, row, meta),
        "message_upper": 3,
        "run_after": 1,
        "run_ids": [run["trajectory_id"] for run in meta["runs"]],
    }
    legacy_cursor = service.references.issue("runs", legacy_state)
    latest = {
        **meta["runs"][-1],
        "trajectory_id": str(uuid4()),
        "turn_no": 3,
        "publication_no": 3,
    }
    meta["runs"].append(latest)
    meta["publication_no"] = 3

    with pytest.raises(QueryError, match="snapshot_reset") as error:
        view(service, cursor=legacy_cursor)
    assert error.value.status == 409

    first = view(service, limit=1)
    assert first["availability"] == "available"
    assert [item["round_no"] for item in first["executions"]] == [1]
    remaining = view(service, cursor=first["next_cursor"])
    assert [item["round_no"] for item in remaining["executions"]] == [2, 3]
    assert remaining["executions"][-1]["trajectory_id"] == latest["trajectory_id"]
    assert remaining["next_cursor"] is None


def test_detail_reads_published_archive_while_list_projection_lags(service, mocker):
    execution_catalog = service.execution_catalog = Mock()
    earlier, latest = service.archive.manifest.return_value["runs"]
    source = {"conversation_id": 1, "assistant_message_id": 2, "reply_revision": 1, "feedback_revision": 0}
    lookup = mocker.patch(
        "ops.db.trajectory.replies.execution_sources", return_value={earlier["trajectory_id"]: source},
    )
    execution_catalog.list_records.return_value = [
        {
            **service.catalog.resolve.return_value,
            "status": None,
            "availability": "unarchived",
            "_runs": [{"id": latest["trajectory_id"], "status": "unarchived"}],
        },
    ], 1
    service.catalog.names.return_value = {}
    service.catalog.agent_names.return_value = {}
    execution_catalog.statistics.return_value = {}

    summary = records(service, Actor("admin", "t", "OPS"), {}, view="conversation")
    assert summary["items"][0]["availability"] == "unarchived"
    result = view(service)
    assert result["availability"] == "available"
    assert [item["trajectory_id"] for item in result["executions"]] == [
        earlier["trajectory_id"],
        latest["trajectory_id"],
    ]
    assert result["coverage"]["retention_window"]["execution_count"] == 2
    lookup.assert_called_once_with("1", "u", [earlier["trajectory_id"], latest["trajectory_id"]])
    assert result["executions"][0]["source"] == source
    assert "source" not in result["executions"][1]
    execution_catalog.list_records.assert_called_once()
    execution_catalog.validate.assert_called_once()


def test_message_page_keeps_snapshot_upper_bound(service):
    service.catalog.messages.return_value = messages()
    initial = view(service, include="messages", limit=1)
    service.catalog.message_upper.return_value = 99
    service.catalog.messages.return_value = messages()[1:]
    result = view(
        service, include="messages", message_cursor=initial["message_cursor"], limit=1
    )
    assert result["coverage"]["chat"]["message_id_upper"] == "3"
    assert result["coverage"]["chat"]["complete"] is True
    assert result["coverage"]["chat"]["has_more"] is False
    service.catalog.messages.assert_called_with("1", 3, "1", 1)


@pytest.mark.parametrize(
    "character, count", [("x", 2 * 1024 * 1024), ("中", 700_000), ("😀", 600_000)]
)
def test_conversation_response_enforces_combined_byte_budget(service, character, count):
    service.archive.manifest.return_value["runs"][0]["safe_error"] = character * count
    with pytest.raises(QueryError, match="conversation_page_budget_exceeded") as error:
        view(service)
    assert error.value.status == 503 and error.value.retry_after == 2


def test_conversation_byte_boundary_advances_from_last_returned_execution(service):
    meta = service.archive.manifest.return_value
    for run in meta["runs"]:
        run["safe_error"] = "中" * 360_000

    first = view(service)
    assert [r["turn_no"] for r in first["executions"]] == [1]
    assert first["coverage"]["conversation"]["has_more"] is True
    assert first["coverage"]["retention_window"]["execution_count"] == 2
    assert "messages" not in first and "message_cursor" not in first
    assert first["coverage"]["chat"]["has_more"] is None
    meta["runs"].append(
        {**meta["runs"][0], "turn_no": 3, "publication_no": 3, "trajectory_id": str(uuid4())}
    )
    meta["publication_no"] = 3
    last = view(service, cursor=first["next_cursor"])
    assert [r["turn_no"] for r in last["executions"]] == [2]
    assert last["coverage"]["conversation"]["has_more"] is False
    assert last["next_cursor"] is None
    service.catalog.messages.assert_not_called()


def test_combined_page_accepts_exact_budget_and_keeps_overflow_item(service):
    service.catalog.messages.return_value = messages()
    runs = service.archive.manifest.return_value["runs"]
    runs[0]["safe_error"] = ""
    initial = view(service, include="messages")
    budget = 2 * 1024 * 1024 - 8192
    initial_size = len(json.dumps(initial, ensure_ascii=False).encode())
    runs[0]["safe_error"] = "x" * (budget - initial_size)
    exact = view(service, include="messages")
    assert len(json.dumps(exact, ensure_ascii=False).encode()) == budget
    assert exact["next_cursor"] is exact["message_cursor"] is None

    runs[0]["safe_error"] += "x"
    split = view(service, include="messages")
    assert [item["turn_no"] for item in split["executions"]] == [1, 2]
    assert [message["message_id"] for message in split["messages"]] == ["1"]
    assert split["message_cursor"] and split["next_cursor"] is None
    assert service.catalog.messages.call_count == 3


def test_message_pages_fit_escaped_utf8_and_issue_references_only_for_returned_rows(
    service, mocker
):
    # A 4 KiB preview can occupy much more space after JSON escaping.
    rows = [
        {"message_id": str(i), "preview": "\x01" * 4096, "char_count": 4100, "hash": str(i)}
        for i in range(1, 201)
    ]
    service.catalog.message_upper.return_value = len(rows)
    service.catalog.messages.side_effect = lambda _, upper, after, limit: rows[
        int(after) : upper
    ][: limit + 1]
    issue = mocker.patch.object(service.references, "issue", wraps=service.references.issue)
    received = []
    cursor = None
    for _ in range(5):
        page = view(service, include="messages", message_cursor=cursor, limit=200)
        assert len(json.dumps(page, ensure_ascii=False).encode()) <= 2 * 1024 * 1024 - 8192
        assert [r["turn_no"] for r in page["executions"]] == [1, 2]
        assert page["messages"] and page["next_cursor"] is None
        for msg in page["messages"]:
            assert "hash" not in msg and not msg["complete"]
            ref = service.references.resolve(msg["content_id"], "content")
            assert ref["message_id"] == ref["message_hash"] == msg["message_id"]
            received.append(msg["message_id"])
        cursor = page["message_cursor"]
        assert page["coverage"]["chat"]["has_more"] == bool(cursor)
        if cursor is None:
            break
    assert received == [row["message_id"] for row in rows]
    assert service.catalog.messages.call_count == 3
    assert sum(call.args[0] == "content" for call in issue.call_args_list) == len(rows)


def test_combined_page_always_advances_the_requested_stream(service):
    for run in service.archive.manifest.return_value["runs"]:
        run["safe_error"] = "x" * 1_100_000
    message = {**messages()[0], "preview": "y" * 1_100_000}
    service.catalog.messages.side_effect = (
        lambda _, upper, after, limit: [] if after else [message]
    )
    first = view(service, include="messages")
    assert [r["turn_no"] for r in first["executions"]] == [1]
    assert not first["messages"] and first["message_cursor"]
    assert first["coverage"]["chat"]["has_more"] is True
    second = view(service, include="messages", cursor=first["next_cursor"])
    assert [r["turn_no"] for r in second["executions"]] == [2]
    assert second["next_cursor"] is None
    chat = view(service, include="messages", message_cursor=first["message_cursor"])
    assert [m["message_id"] for m in chat["messages"]] == ["1"]
    assert chat["message_cursor"] is None
    assert chat["coverage"]["chat"]["has_more"] is False
    assert not chat["executions"] and chat["next_cursor"]
    last = view(service, include="messages", cursor=chat["next_cursor"])
    assert [r["turn_no"] for r in last["executions"]] == [2]
    assert last["messages"] == []
    assert last["next_cursor"] is last["message_cursor"] is None


def test_oversized_conversation_without_items_cannot_issue_a_continuation(service):
    service.archive.manifest.return_value = None
    service.catalog.resolve.return_value["conversation_title"] = "x" * (2 * 1024 * 1024)
    with pytest.raises(QueryError, match="conversation_page_budget_exceeded"):
        view(service, include="messages")
