# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from contracts.errors.exceptions import AppException
from management.services.evolution import online, trace_agent


@pytest.mark.asyncio
async def test_unconfirmed_rule_blocks_improved_candidate(monkeypatch):
    from management.services.evolution.guards import review_rules

    ask = AsyncMock(return_value={"unresolved": [], "unsupported": ["Prefer last amount"], "conflicts": []})
    monkeypatch.setattr(trace_agent, "ask_json", ask)
    edit = dict(component="skill_content", before="sum", after="deduplicate and take last amount")
    reason, detail = await review_rules(edit, {"objective": "deduplicate"}, "u", "t")
    assert reason == "unconfirmed_rule" and "Prefer last amount" in detail
    assert ask.call_args.args[2]["objective"] == "deduplicate"


def test_retry_refreshes_feedback_but_never_crosses_consent_epoch(monkeypatch):
    task = SimpleNamespace(source_epoch=5, snapshot={"source": {"feedback_revision": 0}})
    latest = {"source": {"feedback_revision": 1}, "epoch": 5}
    monkeypatch.setattr(online, "admitted_feedback", lambda *args: latest)
    assert online.retry_source(None, task, "u", "t") == latest["source"]
    latest["epoch"] = 6
    with pytest.raises(AppException) as exc:
        online.retry_source(None, task, "u", "t")
    assert exc.value.details["reason"] == "epoch_changed"


@pytest.mark.asyncio
@pytest.mark.parametrize("answer,reason", [
    ({"unresolved": [], "unsupported": [], "conflicts": ["Opposite rules"]}, "conflicting_rules"),
    ({"unresolved": ["Keep one without resolving inconsistent values"], "unsupported": [],
      "conflicts": []}, "unconfirmed_rule"),
    ({"unresolved": [], "unsupported": [], "conflicts": []}, None),
])
async def test_rule_check_distinguishes_replacement_and_conflict(monkeypatch, answer, reason):
    from management.services.evolution.guards import review_rules

    ask = AsyncMock(side_effect=[{}, answer])
    monkeypatch.setattr(trace_agent, "ask_json", ask)
    code, _ = await review_rules(dict(component="skill_content", after="edited"), {}, "u", "t")
    assert code == reason and ask.await_count == 2


@pytest.mark.asyncio
async def test_missing_ambiguity_check_cannot_approve(monkeypatch):
    from management.services.evolution.guards import review_rules

    ask = AsyncMock(return_value={"unsupported": [], "conflicts": []})
    monkeypatch.setattr(trace_agent, "ask_json", ask)
    with pytest.raises(ValueError, match="rule_review_failed"):
        await review_rules(dict(component="skill_content", after="keep one per key"), {}, "u", "t")
    assert ask.await_count == 2


def test_stability_requires_same_coverage_and_no_repeated_failure():
    from management.services.evolution.guards import unstable_cases

    def result(score, passed=True):
        row = dict(case_id=2, passed=passed, required_passed=True, status="VALID", quality_score=score)
        return dict(status="VALID", cases=[row])

    assert not unstable_cases(result(1), result(1), [2])
    assert unstable_cases(result(1), result(0, False), [2]) == [2]
    with pytest.raises(ValueError, match="incomplete_coverage"):
        unstable_cases(result(1), result(1), [2, 3])
