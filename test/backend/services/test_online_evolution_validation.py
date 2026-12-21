# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validation at the final skill binding, including negative and control examples."""

from contextlib import contextmanager
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest


def _body():
    return {
        "content_digest": "sha256:draft", "target": {"kind": "agent_version", "agent_id": 7, "base_version": 2},
        "evaluation_set_id": 8, "primary_evaluator_id": 6,
        "case_groups": {"positive": [1, 1], "varied_input": [2], "negative": [3], "regression": [4]},
    }


def _data():
    return [{"evaluation_set_case_id": i, "inputs": {"query": str(i)}, "label": {"answer": str(i)}}
            for i in range(1, 6)]


def _report(ids, ref, passed=True):
    return {"status": "VALID", "report_ref": ref, "agent_runs": len(ids),
            "cases": [{"case_id": i, "quality_score": float(passed), "passed": passed, "required_passed": passed,
                       "status": "VALID"} for i in ids]}


def _online(monkeypatch):
    from management.services.evolution import online_validation as validation

    monkeypatch.setattr(validation.guards, "review_rules", AsyncMock(return_value=(None, None)))
    task = NS(kind="online", created_by="u", task_id=8, agent_id=7, base_version=2, status="QUEUED",
              consumed_runs=0, selected_candidate_id=None, snapshot={})
    attempt = NS(attempt_id=9, decision=None, run_count=0)
    candidate = NS(candidate_id=5, content_digest="sha256:draft", cumulative_diff_ref="key", validation={})
    delta = dict(component="new_skill", field_path="SKILL.md",
                 after={"name": "refund", "description": "Process refund", "content": "Deduplicate by ID."})

    @contextmanager
    def locked(task_id, tenant):
        yield None, task

    monkeypatch.setattr(validation, "locked", locked)
    monkeypatch.setattr(validation, "history", lambda session, job: [(attempt, candidate)])
    monkeypatch.setattr(validation, "is_cancelled", lambda *args: False)
    monkeypatch.setattr(validation, "require_edit", lambda *args: True)
    monkeypatch.setattr(validation, "search_version_by_version_no", lambda *args: {"status": "PUBLISHED"})
    monkeypatch.setattr(validation.material, "read", lambda *args: [delta])
    monkeypatch.setattr(validation.material, "put", lambda *args: "saved")
    monkeypatch.setattr(validation, "load_evaluation", lambda request, tenant: (_data(), {"evaluators": []}, []))
    monkeypatch.setattr(validation, "freeze_execution", AsyncMock(return_value={
        "agent_id": 7, "agent_version_no": 2, "core": "jiuwen", "runtime_build": "1",
        "asset_digest": "sha256:assets", "prepared": {"resource": {}}, "attachments": {},
    }))
    return validation, task, attempt, candidate


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_group", [[], [1], [9]])
async def test_validate_skill_rejects_missing_duplicated_or_unknown_cases(monkeypatch, bad_group):
    from contracts.errors.exceptions import AppException

    validation, task, _, candidate = _online(monkeypatch)
    body = _body()
    body["case_groups"]["negative"] = bad_group
    with pytest.raises(AppException):
        await validation.prepare_validation(task, candidate, body, "u", "t")
    validation.freeze_execution.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("passed", [False, True])
async def test_joint_validation_measures_controls_without_requiring_gain(monkeypatch, passed):
    validation, task, attempt, candidate = _online(monkeypatch)
    prepared = await validation.prepare_validation(task, candidate, _body(), "u", "t")
    candidate.validation = {k: prepared[k] for k in ("request_digest", "destination")}
    assert prepared["snapshot"]["case_groups"]["positive"] == [1]
    assert prepared["snapshot"]["case_ids"] == [1, 2, 3, 4]
    runner = AsyncMock(side_effect=[_report([4], 17), _report([1, 2, 3, 4], 18, passed)])
    monkeypatch.setattr(validation, "execute_phase", runner)
    await validation.validate_online(8, 5, prepared, "u", "t")
    assert runner.await_count == 2 and runner.await_args_list[0].kwargs["case_ids"] == [4]
    assert runner.await_args_list[1].kwargs["new_skill"]["name"] == "refund"
    assert task.status == "COMPLETED" and task.consumed_runs == 5
    assert attempt.report_refs == {"BASELINE": 17, "FULL_EVAL": 18}
    assert candidate.validation["joint"]["total"] == 4
    assert candidate.validation["report_evaluation_id"] == 18
    assert candidate.status == ("VALIDATED" if passed else "REJECTED")
    assert task.selected_candidate_id == (5 if passed else None)


@pytest.mark.asyncio
async def test_workbench_must_belong_to_triggering_user(monkeypatch):
    from contracts.errors.exceptions import AppException

    validation, task, _, candidate = _online(monkeypatch)
    body = _body()
    body["target"] = {"kind": "workbench_mount", "conversation_id": 3, "expected_version": 1}
    task.conversation_id = 3
    monkeypatch.setattr(validation, "get_conversation", Mock(return_value=None))
    with pytest.raises(AppException):
        await validation.prepare_validation(task, candidate, body, "u", "t")
    validation.freeze_execution.assert_not_called()


@pytest.mark.asyncio
async def test_cancelled_candidate_gets_no_writes(monkeypatch):
    validation, task, _, candidate = _online(monkeypatch)
    prepared = await validation.prepare_validation(task, candidate, _body(), "u", "t")
    task.status = "CANCELLED"
    monkeypatch.setattr(validation, "execute_phase", AsyncMock())
    await validation.validate_online(8, 5, prepared, "u", "t")
    validation.execute_phase.assert_not_called()
    assert not candidate.validation and task.status == "CANCELLED"


@pytest.mark.asyncio
async def test_failed_report_write_cannot_select_a_candidate(monkeypatch):
    validation, task, attempt, candidate = _online(monkeypatch)
    prepared = await validation.prepare_validation(task, candidate, _body(), "u", "t")
    candidate.validation = {k: prepared[k] for k in ("request_digest", "destination")}
    monkeypatch.setattr(validation, "execute_phase", AsyncMock(
        side_effect=[_report([4], 17), _report([1, 2, 3, 4], 18)],
    ))
    monkeypatch.setattr(validation.material, "put", Mock(side_effect=OSError("test")))
    await validation.validate_online(8, 5, prepared, "u", "t")
    assert task.status == "FAILED" and task.consumed_runs == 5
    assert task.selected_candidate_id is None and attempt.result == "INCONCLUSIVE"
    assert candidate.status == "DRAFT"
    assert attempt.report_refs == {"BASELINE": 17, "FULL_EVAL": 18}


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", [None, "regression", "negative", "varied_input", "positive"])
async def test_auto_grouping_runs_all_but_requires_full_coverage(monkeypatch, missing):
    from management.services.evolution import trace_agent
    from management.services.evolution.mutations import check_approval
    from contracts.errors.exceptions import AppException

    validation, task, attempt, candidate = _online(monkeypatch)
    body = _body()
    del body["case_groups"]
    prepared = await validation.prepare_validation(task, candidate, body, "u", "t")
    candidate.validation = {"destination": prepared["destination"]}
    roles = {"1": "negative", "2": "regression", "3": "positive", "4": "varied_input", "5": "unknown"}
    ask = AsyncMock(return_value={key: "unknown" if role == missing else role for key, role in roles.items()})
    monkeypatch.setattr(trace_agent, "ask_json", ask)
    reports = [] if missing == "regression" else [_report([2], 17)]
    runner = AsyncMock(side_effect=[*reports, _report(range(1, 6), 18)])
    monkeypatch.setattr(validation, "execute_phase", runner)
    await validation.validate_online(8, 5, prepared, "u", "t")
    assert ask.await_args.args[:2] == ("u", "t")
    assert "label" not in str(ask.await_args.args[2]) and "content" not in ask.await_args.args[2]
    assert runner.await_count == len(reports) + 1
    assert candidate.validation["joint"]["total"] == 5
    assert candidate.validation["missing_groups"] == ([missing] if missing else [])
    if missing:
        assert candidate.status == "DRAFT" and task.selected_candidate_id is None
        assert task.stop_reason == "incomplete_case_groups"
        with pytest.raises(AppException):
            check_approval(attempt, candidate, body["target"])
    else:
        assert candidate.status == "VALIDATED" and attempt.target_ids == [3, 4]
        assert runner.await_args_list[0].kwargs["case_ids"] == [2]
        check_approval(attempt, candidate, body["target"])


@pytest.mark.asyncio
async def test_invalid_auto_grouping_can_retry_manually(monkeypatch):
    from management.services.evolution import trace_agent

    validation, task, attempt, candidate = _online(monkeypatch)
    body = _body()
    del body["case_groups"]
    prepared = await validation.prepare_validation(task, candidate, body, "u", "t")
    monkeypatch.setattr(trace_agent, "ask_json", AsyncMock(return_value={"999": "positive"}))
    monkeypatch.setattr(validation, "execute_phase", AsyncMock())
    await validation.validate_online(8, 5, prepared, "u", "t")
    validation.execute_phase.assert_not_called()
    assert task.stop_reason == "grouping_failed" and candidate.status == "DRAFT"
    assert (await validation.prepare_validation(task, candidate, _body(), "u", "t"))["snapshot"]["target_ids"] == [1, 2]
