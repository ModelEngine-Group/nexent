# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from datetime import datetime
from types import SimpleNamespace as Row

import pytest

from management.services.evolution import views
from management.services.evolution.views import attempt_view, presentation


def test_release_only_applies_to_selected_presentation():
    published = Row(candidate_id=3, status="PUBLISHED", release={"agent_version_no": 8}, validation={})
    task = Row(status="COMPLETED", kind="offline", selected_candidate_id=9)
    row = presentation(task, [published, Row(candidate_id=9, status="VALIDATED")], True, False)
    assert row["display_status"] == "published"
    assert row["candidate_actions"] == []
    assert row["approved_candidate_id"] == 3


def test_failed_attempt_has_no_foreign_report_or_raw_evidence():
    a = Row(
        attempt_no=1,
        attempt_id=8,
        parent_id=1,
        phase="TARGET_EVAL",
        result="REJECTED",
        run_count=3,
        report_refs={},
        target_ids=[11],
        decision={"reason": "invalid_score", "comparison_ref": "private"},
    )
    result = attempt_view(a, None, False)
    assert result["reason"] == "invalid_score"
    assert result["run_count"] == 3
    assert "comparison_ref" not in result and not result.get("report_evaluation_id")


def test_failed_online_validation_retries_the_draft_instead_of_restarting_diagnosis():
    task = Row(status="FAILED", kind="online", selected_candidate_id=None, stop_reason=None)
    assert presentation(task, [], True, False)["actions"] == ["retry"]
    draft = Row(candidate_id=1, status="DRAFT", release=None, validation={"reason": "execution_failed"})
    row = presentation(task, [draft], True, False)
    assert row["actions"] == []
    assert "validate" in row["candidate_actions"]
    assert presentation(task, [draft], False, False)["candidate_actions"] == []
    task.kind = "offline"
    assert presentation(task, [draft], True, False)["actions"] == ["retry"]


def test_latest_draft_is_actionable_but_recommendation_is_unchanged():
    from management.services.evolution.access import candidate_actions

    task = Row(status="COMPLETED", kind="offline", selected_candidate_id=1)
    picked = Row(candidate_id=1, status="VALIDATED", validation={"total": 3}, release=None)
    draft = Row(candidate_id=2, status="DRAFT", validation=None, release=None)
    result = presentation(task, [picked, draft], True, False)
    assert result["display_status"] == "draft" and "validate" in result["candidate_actions"]
    assert task.selected_candidate_id == 1
    assert "validate" not in candidate_actions(task, draft, None, True, False, latest=False)
    picked.status = "APPROVED"
    assert presentation(task, [picked, draft], True, False)["candidate_actions"] == ["publish", "reject"]


@pytest.fixture
def running_task(monkeypatch):
    task = Row(
        task_id=1,
        title="ledger",
        kind="offline",
        trigger=None,
        status="RUNNING",
        stop_reason=None,
        agent_id=7,
        base_version=3,
        tenant_id="tenant",
        snapshot={},
        suggestion=None,
        selected_candidate_id=None,
        create_time=datetime(2026, 1, 1),
        max_rounds=2,
        max_agent_runs=None,
        consumed_runs=4,
        objective=None,
    )
    rows = [
        (
            Row(
                attempt_id=i + 1,
                attempt_no=i,
                phase=phase,
                run_count=count,
                report_refs={},
                decision=None,
                target_ids=[],
                result=None,
                parent_id=None,
            ),
            None,
        )
        for i, (phase, count) in enumerate([("BASELINE", 4), ("DIAGNOSING", 0)])
    ]
    monkeypatch.setattr(views, "authorized", lambda *_: True)
    monkeypatch.setattr(views.db, "history", lambda *_: rows)
    monkeypatch.setattr(views, "batch_query_current_version_nos", lambda *_: {7: 3})
    return task


def test_task_detail_distinguishes_unlimited_budget_and_zero_attempts(running_task):
    task = running_task
    detail = views.task_view(None, task, "owner", detail=True)
    assert detail["max_agent_runs"] is None and detail["consumed_runs"] == 4
    assert [attempt["run_count"] for attempt in detail["attempts"]] == [4, 0]
    task.max_agent_runs = 9
    assert views.task_view(None, task, "owner", detail=True)["max_agent_runs"] == 9


def test_offline_detail_counts_only_scored_cases_from_frozen_scope(running_task):
    running_task.snapshot = {
        "case_ids": [2, 3],
        "focus_case_ids": [2],
        "source_case_count": 5,
        "available_case_count": 7,
    }
    assert "evaluation_scope" not in views.task_view(None, running_task, "owner")
    detail = views.task_view(None, running_task, "owner", detail=True)
    assert detail["evaluation_scope"] == {"case_count": 2, "available_case_count": 7, "focus_case_count": 1}


def test_old_offline_task_does_not_substitute_original_report_size(running_task):
    running_task.snapshot = {"case_ids": [2], "source_case_count": 5}
    detail = views.task_view(None, running_task, "owner", detail=True)
    assert detail["evaluation_scope"] == {
        "case_count": 1,
        "available_case_count": None,
        "focus_case_count": 0,
    }


@pytest.mark.parametrize(
    "kind, snapshot", [("online", {"case_ids": [1]}), ("offline", {}), ("offline", {"case_ids": []})]
)
def test_detail_omits_scope_without_offline_selection(running_task, kind, snapshot):
    running_task.kind = kind
    running_task.snapshot = snapshot
    assert "evaluation_scope" not in views.task_view(None, running_task, "owner", detail=True)


def test_only_editable_unfrozen_trace_detail_exposes_source_references(running_task, monkeypatch):
    ref = {"conversation_id": 41, "trajectory_id": "run"}
    running_task.snapshot = {"origin": "trace", "trace_sources": [ref], "asset_ref": "asset"}
    monkeypatch.setattr(views.material, "read", lambda *_: {"validation_input": {}})
    assert views.task_view(None, running_task, "owner", detail=True)["trace_sources"] == [ref]
    assert "trace_sources" not in views.task_view(None, running_task, "owner")
    monkeypatch.setattr(views, "authorized", lambda *_: False)
    assert "trace_sources" not in views.task_view(None, running_task, "viewer", detail=True)
