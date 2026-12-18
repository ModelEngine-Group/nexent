# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from types import SimpleNamespace as Row

import pytest

from management.services.evolution.access import candidate_actions, task_actions, select_candidate


def record(state="COMPLETED"):
    return Row(kind="offline", status=state, stop_reason=None, selected_candidate_id=8, base_version=7)


def version(i, state="VALIDATED"):
    return Row(candidate_id=i, status=state, validation={"full": {"total": 3}}, release=None)


def test_approved_history_overrides_recommendation_only_for_display_and_publish():
    t = record()
    earlier, newer = version(3), version(8)
    assert select_candidate(t, [earlier, newer]) == newer
    assert not candidate_actions(t, earlier, None, True, False)
    earlier.status = "APPROVED"
    assert select_candidate(t, [earlier, newer]) == earlier
    assert "publish" in candidate_actions(t, earlier, 3, True, False)
    assert "approve" not in candidate_actions(t, newer, 3, True, False)
    assert t.selected_candidate_id == 8


@pytest.mark.parametrize("state", ["REJECTED", "PUBLISHED", "STALE", "DRAFT"])
def test_not_promotable(state):
    candidate = version(3, state)
    assert "approve" not in candidate_actions(record(), candidate, None, True, False)
    assert candidate_actions(record(), candidate, None, False, False) == []


def test_mutation_limits():
    assert task_actions(record("QUEUED"), True) == ["cancel"]
    assert task_actions(record("RUNNING"), False) == []
    assert task_actions(record("FAILED"), True) == ["retry"]
    assert candidate_actions(record("RUNNING"), version(3), None, True, False) == []
    assert "approve" not in candidate_actions(record(), version(3), None, True, True)


def test_a_stale_frozen_core_requires_a_new_baseline():
    task = record("FAILED")
    task.stop_reason = "runtime_mismatch"
    assert task_actions(task, True) == []
    task.stop_reason = "execution_failed"
    assert task_actions(task, True) == ["retry"]


def test_unselected_failed_history_has_no_default():
    task = record("NO_IMPROVEMENT")
    task.selected_candidate_id = None
    assert select_candidate(task, [version(9, "REJECTED")]) is None
    assert candidate_actions(record("FAILED"), version(8), None, True, False) == []


def test_manual_draft_hides_previous_pass_until_conclusive_rejection():
    task = record()
    previous, latest = version(8), version(9, "DRAFT")
    for task.status in ("COMPLETED", "FAILED"):
        assert select_candidate(task, [previous, latest]) is latest
    latest.status = "REJECTED"
    task.status = "COMPLETED"
    assert select_candidate(task, [previous, latest]) is previous
    task.stop_reason = "review_rejected"
    assert select_candidate(task, [previous, latest]) is None
