# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import asyncio
from types import SimpleNamespace as Row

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

    async def propose(snapshot, parent, changes, tenant, generating, *, user):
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
