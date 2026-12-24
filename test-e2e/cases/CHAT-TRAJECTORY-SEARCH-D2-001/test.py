# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Assert HTTP search boundaries against authorized, persisted step metadata."""

from datetime import timedelta

import pytest
from contracts.constants import environment
from nexent.monitor.trajectory.store import TrajectoryFileStore
from shared import trajectory_search
from shared.trajectory_search import CONTROL, FOREIGN, project

from infrastructure.rdb.conversation_record import ConversationMessage
from infrastructure.rdb.trajectory.models import TrajectoryExecution, TrajectoryStep

sandbox = trajectory_search.sandbox
search = trajectory_search.search

pytestmark = [pytest.mark.case_id("CHAT-TRAJECTORY-SEARCH-D2-001"), pytest.mark.stage("D2")]


def test_same_step_filters_and_no_archive_access(sandbox, search, monkeypatch):
    first = project(sandbox, linked=True, detailed=True)
    second = project(sandbox, version=8, tool="read", linked=True)
    other = project(sandbox, FOREIGN)
    monkeypatch.setattr(TrajectoryFileStore, "_session", lambda *_a, **_kw: pytest.fail("Archive read"))
    assert search(agent_version_no=7, tool_name="read")["items"] == []
    assert search(agent_version_no=8, tool_name="read")["items"][0]["trajectory_id"] == second.trajectory_id
    assert search(actor="ops2")["items"][0]["trajectory_id"] == other.trajectory_id
    result = search(agent_version_no=7)
    assert result["execution_count"] == result["reply_count"] == 1
    (row,) = result["items"]
    assert row["trajectory_id"] == first.trajectory_id and row["turn_no"] == 1
    assert row["reply_execution_count"] == 2 and row["reply_source"]["assistant_message_id"] == 2
    assert result["step_count"] == len(row["steps"]) == 5
    assert result["dispatch_count"] == sum(item["dispatched"] for item in row["steps"]) == 4
    for behavior, expected in (("rejected", [3]), ("failed", [4]), ("recovered", [3, 4]), ("repeated", [6])):
        hits = search(behavior=behavior)["items"][0]["steps"]
        assert [step["node_id"] for step in hits] == [f"node-{number}" for number in expected], behavior
        if behavior == "recovered":
            assert all(step["recovered_by"] == "node-5" for step in hits)
    boundary = (sandbox.now + timedelta(milliseconds=6)).isoformat()
    assert not search(behavior="repeated", started_to=boundary)["items"]
    assert search(behavior="repeated", started_from=boundary)["execution_count"] == 1


def test_open_exact_step_and_disable_only_search(sandbox, search, monkeypatch):
    run = project(sandbox, detailed=True)
    (hit,) = search(behavior="repeated")["items"]
    (step,) = hit["steps"]

    def snapshot():
        response = sandbox.client.get(
            "/trajectory/conversations/101/snapshot",
            headers={"Authorization": "ops"},
            params={"trajectory_id": run.trajectory_id, "node_id": step["node_id"]},
        )
        assert response.status_code == 200, response.text[:120]
        page = response.json()["data"]
        node = page["nodes"][0]
        assert (page["trajectory_id"], node["id"], node["source"]["trace_id"], node["source"]["span_id"]) == (
            hit["trajectory_id"],
            step["node_id"],
            step["trace_id"],
            step["span_id"],
        )
        return node

    assert snapshot()["search_target"] == {"agent_id": "42", "agent_version_no": 7, "tool_name": "lookup"}
    monkeypatch.setattr(environment, "TRAJECTORY_STEP_SEARCH_ENABLED", False)
    assert search(expected=503) == "query_unavailable"
    assert "search_target" not in snapshot()


def test_unknown_step_time_or_version_cannot_claim_complete_coverage(sandbox, search):
    key = project(sandbox).trajectory_id
    with sandbox.sessions.begin() as session:
        row = session.query(TrajectoryStep).filter_by(trajectory_id=key, dispatched=True).one()
        row.agent_version_no = None
    assert search()["items"][0]["steps"][0]["agent_version_no"] is None
    page = search(agent_version_no=7)
    assert page["items"] == [] and page["coverage"] == "partial"
    with sandbox.sessions.begin() as session:
        row = session.query(TrajectoryStep).filter_by(trajectory_id=key, dispatched=True).one()
        row.started_at = None
    assert search()["coverage"] == "partial" and not search()["items"]


def test_unique_pages_and_incomplete_coverage(sandbox, search):
    keys = {project(sandbox, linked=True, version=v).trajectory_id for v in (7, 8)}
    independent = project(sandbox, CONTROL).trajectory_id
    first = search(page_size=2)
    second = search(page_size=2, cursor=first["next_cursor"])
    assert first["snapshot_id"] == second["snapshot_id"] and second["next_cursor"] is None
    for page in (first, second):
        assert (page["execution_count"], page["reply_count"], page["unlinked_execution_count"]) == (3, 1, 1)
        assert page["coverage"] == "complete"
        assert page["step_count"] == page["dispatch_count"] == 3
        for hit in page["items"]:
            assert hit["opinion_flag"] == ("N" if hit["trajectory_id"] in keys else None)
    assert [r["trajectory_id"] for r in first["items"] + second["items"]] == sorted(keys | {independent}, reverse=True)
    with sandbox.sessions.begin() as session:
        session.get(ConversationMessage, 2).feedback_revision += 1
    assert search(page_size=2, cursor=first["next_cursor"], expected=409) == "snapshot_reset"
    with sandbox.sessions.begin() as session:
        session.get(TrajectoryExecution, independent).step_index_state = "pending"
    partial = search(tool_name="other")
    assert partial["coverage"] == "partial" and partial["items"] == []
    assert search()["unlinked_execution_count"] == 0


def test_identity_cursor_and_error_contract(sandbox, search, monkeypatch):
    project(sandbox)
    project(sandbox, CONTROL)
    cursor = search(page_size=1)["next_cursor"]
    assert cursor and search(actor=None, expected=401) == "unauthenticated"
    assert search(actor="owner", expected=403) == "administrator_required"
    assert search(tenant_id="beta", expected=404) == "trajectory_not_found"
    assert search(page_size=1, actor="viewer", cursor=cursor, expected=409) == "snapshot_reset"
    assert search(page_size=1, tool_name="read", cursor=cursor, expected=409) == "snapshot_reset"
    assert search(started_to="2024-01-01", expected=422) == "invalid_parameters"
    monkeypatch.setattr(sandbox.service, "max_candidates", 1)
    assert search(expected=503) == "candidate_budget_exceeded"
