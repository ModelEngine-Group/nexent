# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import asyncio
from contextlib import nullcontext
from types import SimpleNamespace as Row

import pytest

from management.services.evolution import execution, runner
from management.services.evolution.runner import Experiment, budget, summarize, review, choose_parent


def test_concurrent_proposals_share_jiuwen_loop(monkeypatch):
    from openjiuwen.core.runner import Runner  # noqa: F401 - load before timing shutdown
    from nexent.core.concurrency import LanePolicy, ManagedTaskSpec, ThreadManager

    from management import thread_management
    from management.services.evolution import jiuwen

    manager = ThreadManager(
        "evolution-ut",
        {
            lane: LanePolicy(name=lane, max_workers=2, max_queue_size=2)
            for lane in ("evaluation", "background-service")
        },
    )
    monkeypatch.setattr(thread_management, "config_thread_manager", manager)
    loops, ready = {}, asyncio.Event()

    async def propose(snapshot, parent, changes, tenant, generating, *, user, record):
        loops[user] = asyncio.get_running_loop()
        if len(loops) == 2:
            ready.set()
        await asyncio.wait_for(ready.wait(), timeout=3)
        return None

    monkeypatch.setattr(jiuwen, "propose", propose)
    manager.start()
    try:
        jobs = [
            manager.submit(
                "evaluation", ManagedTaskSpec(task_name="proposal", owner="config", run_id=str(i)),
                Experiment(i, i, {}, str(i), "tenant").generate, {}, [],
            )
            for i in (1, 2)
        ]
        assert [job.future.result(8) for job in jobs] == [False, False]
        assert loops["1"] is loops["2"]
    finally:
        assert not asyncio.run(manager.shutdown(timeout=5)).stuck_execution_ids


def report(a, b, ref):
    return dict(
        status="VALID",
        report_ref=ref,
        cases=[
            dict(case_id=i, quality_score=q, passed=q > 0.6, required_passed=True, status="VALID")
            for i, q in enumerate([a, b], 1)
        ],
    )


def test_parent_survives_failed_sibling_and_recommendation_loss():
    rows = [
        (Row(result="ACCEPTED", phase="BASELINE", decision={"result_ref": "b"}), None),
        (Row(result="ACCEPTED", phase="FULL_EVAL", decision={"result_ref": "ok"}), Row(candidate_id=3)),
        (Row(result="REJECTED", phase="FULL_EVAL", decision={"result_ref": "bad"}), Row(candidate_id=4)),
    ]
    assert choose_parent(rows, 3) == ("b", "ok")
    assert choose_parent(rows, None) == ("b", "b")


@pytest.mark.parametrize("outcome", ["cancelled", "late_report", "failure", "success"])
def test_inflight_phase_accounts_once_and_preserves_cancellation(monkeypatch, outcome):
    task = Row(kind="offline", status="RUNNING", consumed_runs=5, stop_reason=None)
    attempt = Row(attempt_id=7, phase="BASELINE", run_count=2, report_refs={"BASELINE": 12},
                  result=None, decision={})
    monkeypatch.setattr(runner.db, "locked", lambda *_: nullcontext((None, task)))
    monkeypatch.setattr(runner.db, "history", lambda *_: [(attempt, None)])
    cancelled = outcome in {"cancelled", "late_report"}

    async def evaluate(**kwargs):
        if cancelled:
            task.status, task.stop_reason = "CANCELLED", "cancelled"
        if outcome in {"failure", "cancelled"}:
            error = ValueError("cancelled" if cancelled else "invalid_report")
            error.agent_runs, error.report_ref = 1, 13
            error.attempt_id, error.phase = kwargs["attempt_id"], kwargs["phase"]
            raise error
        return dict(agent_runs=1, report_ref=13, status="VALID")

    monkeypatch.setattr(execution, "execute_phase", evaluate)
    job = Experiment(1, 7, {}, "user", "tenant")
    if outcome == "success":
        assert asyncio.run(job.execute("TARGET_EVAL"))["status"] == "VALID"
        assert task.status == "RUNNING"
    else:
        with pytest.raises(ValueError, match="cancelled" if cancelled else "invalid_report") as caught:
            asyncio.run(job.execute("TARGET_EVAL"))
        for _ in range(2):
            runner.on_error(1, "user", "tenant", caught.value)
        assert task.status == ("CANCELLED" if cancelled else "FAILED")
        assert task.stop_reason == ("cancelled" if cancelled else "invalid_report")
        assert attempt.result == (None if cancelled else "INCONCLUSIVE")
    assert (task.consumed_runs, attempt.run_count) == (6, 3)
    assert attempt.report_refs == {"BASELINE": 12, "TARGET_EVAL": 13}


@pytest.mark.parametrize("attempt_id,phase", [(6, "BASELINE"), (7, "TARGET_EVAL")])
def test_cancelled_task_ignores_unrelated_phase_receipts(monkeypatch, attempt_id, phase):
    task = Row(kind="offline", status="CANCELLED", consumed_runs=2)
    attempt = Row(attempt_id=7, phase="BASELINE", run_count=2, report_refs={})
    monkeypatch.setattr(runner.db, "locked", lambda *_: nullcontext((None, task)))
    monkeypatch.setattr(runner.db, "history", lambda *_: [(attempt, None)])
    error = ValueError("cancelled")
    error.attempt_id, error.phase = attempt_id, phase
    error.report_ref, error.agent_runs = 23, 1
    runner.on_error(1, "user", "tenant", error)
    assert (task.consumed_runs, attempt.run_count, attempt.report_refs) == (2, 2, {})


def test_full_budget_includes_prefix_union():
    snapshot = {"cases": [dict(session_id="s", turn_order=n, evaluation_set_case_id=n) for n in range(1, 7)]}
    assert budget(snapshot, [2, 3]) == 9


def test_preserves_initial_regressions_and_coverage():
    start, current = report(0.2, 0.9, 1), report(0.4, 0.86, 2)
    target = report(0.60, 0.0, 3)
    target["cases"].pop()
    proof, result = review(start, current, target, report(0.60, 0.82, 4), [1], {"candidate_id": 42})
    assert proof["qualified"] and not result["accepted"]
    assert result["reason"] == "initial_regression"
    summary = summarize(current, report(0.75, 0.81, 4))
    assert summary["total"] == 2 and summary["after_passed"] == 2 and summary["report_evaluation_id"] == 4


def test_exact_threshold_rejects_without_full():
    initial = report(0.2, 0.9, 1)
    target = report(0.25, 0.0, 3)
    target["cases"].pop()
    proof, result = review(initial, initial, target, None, [1], {})
    assert not proof["qualified"] and not result["accepted"]


def test_trace_baseline_is_never_the_first_candidate_report():
    rows = [(Row(result="ACCEPTED", phase="FULL_EVAL", decision={"baseline_ref": "raw", "result_ref": "better"}),
             Row(candidate_id=11))]
    assert choose_parent(rows, 11) == ("raw", "better")


def test_continuous_parent_uses_only_accepted_results_across_generators():
    from management.services.evolution.decisions import apply_edit

    first = dict(component="prompt", field_path="duty", value="old")
    other = dict(component="skill_description", skill_id=1, binding_id=2, field_path="description", value="fees")
    _, changes = apply_edit([], first, "round one")
    rows = [(Row(phase="BASELINE", result="ACCEPTED", decision=dict(result_ref="original")), None)]
    for i, generator, result in [(1, "jiuwen_editor", "ACCEPTED"), (2, "nexent_field", "REJECTED"),
                                  (3, "nexent_field", "ACCEPTED"), (4, "jiuwen_editor", "FAILED")]:
        rows.append((Row(phase="VALIDATING", result=result, decision=dict(generator=generator, result_ref=str(i))),
                     Row(candidate_id=i)))
        if i == 2:
            assert choose_parent(rows, 1) == ("original", "1")
    _, inherited = apply_edit(changes, other, "round three")
    assert choose_parent(rows, 3) == ("original", "3")
    delta, remaining = apply_edit(inherited, first, "old")
    assert delta["before"] == "round one" and [v["after"] for v in remaining] == ["round three"]
