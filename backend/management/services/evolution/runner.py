# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management-owned experiment loop. Release locks before invoking a model or AgentOS."""

import asyncio
import logging

from infrastructure.rdb.client import get_db_session
from management.db.evolution import repository as db
from management.db.evolution.models import EvolutionAttempt, EvolutionCandidate, EvolutionTask
from management.services.evolution import material
from management.services.evolution.context import conflict, fail, resolve
from management.services.evolution.decisions import apply_edit, decide_full, scores, screen
from management.services.evolution.preflight import digest, expand_cases
from management.services.evolution.scoring import process_summary

logger = logging.getLogger(__name__)


def budget(snapshot, target_ids):
    return len(snapshot["cases"]) + len(expand_cases(snapshot["cases"], target_ids))


def choose_parent(rows, parent_id):
    baseline = next(
        (a.decision["result_ref"] for a, c in rows if a.phase == "BASELINE" and a.result == "ACCEPTED"), None
    )
    if parent_id is None:
        return baseline, baseline
    parent = next(
        a.decision["result_ref"]
        for a, c in rows
        if c and c.candidate_id == parent_id and a.result == "ACCEPTED"
    )
    return baseline, parent


def summarize(parent, report):
    before, after = scores(parent), scores(report)
    total = len(after)
    passed = sum(r["passed"] for r in report["cases"])
    ref = report["report_ref"]
    return dict(
        **process_summary(parent, report),
        total=total,
        passed=passed,
        score=sum(after.values()) / total,
        before_passed=sum(r["passed"] for r in parent["cases"] if str(r["case_id"]) in after),
        after_passed=passed,
        report_ref=f"r{ref}",
        report_evaluation_id=ref,
        regressions=[int(k) for k in after if after[k] < before[k]],
        improvements=[int(k) for k in after if after[k] > before[k]],
    )


def review(initial, parent, target, full, ids, identity):
    proof = screen(parent, target, ids, identity)
    if not proof["qualified"]:
        return proof, dict(accepted=False, reason=proof["reason"], failed_case_ids=proof["failed_case_ids"])
    return proof, decide_full(initial, parent, full, proof, identity) if full else None


def destination(task, changes):
    result = dict(kind="agent_version", agent_id=task.agent_id, base_version=task.base_version)
    binding = next((d["binding_id"] for d in changes if d.get("skill_id")), None)
    if binding:
        result["binding_id"] = binding
    return result


def save_candidate(session, a, delta, changes, user, tenant):
    return db.create(
        session,
        EvolutionCandidate,
        user,
        tenant,
        attempt_id=a.attempt_id,
        status="DRAFT",
        content_digest=digest(changes),
        delta_ref=material.put(tenant, "delta", delta),
        cumulative_diff_ref=material.put(tenant, "cumulative", changes),
    )


def add_attempt(session, task, rows, user, phase, parent_id, **fields):
    return db.create(
        session,
        EvolutionAttempt,
        user,
        task.tenant_id,
        task_id=task.task_id,
        attempt_no=rows[-1][0].attempt_no + 1 if rows else 0,
        phase=phase,
        start_time=db.utcnow(),
        parent_id=parent_id,
        report_refs={},
        **fields,
    )


def finish(task, user, reason):
    state = "COMPLETED" if task.selected_candidate_id else "NO_IMPROVEMENT"
    db.touch(task, user, status=state, stop_reason=reason)


def on_error(task_id, user, tenant, exc):
    from management.services.evolution.execution import is_runtime_mismatch

    reason = str(exc) if isinstance(exc, ValueError) and str(exc).isidentifier() else "execution_failed"
    if is_runtime_mismatch(exc):
        reason = "runtime_mismatch"
    logger.error("Evolution task %s failed (%s, %s)", task_id, type(exc).__name__, reason)
    with db.locked(task_id, tenant) as (session, task):
        if task.status not in ("RUNNING", "QUEUED"):
            return
        rows = db.history(session, task)
        count = getattr(exc, "agent_runs", 0)
        db.touch(task, user, status="FAILED", stop_reason=reason, consumed_runs=task.consumed_runs + count)
        if rows:
            a, c = rows[-1]
            if not a.result:
                refs = dict(a.report_refs)
                if getattr(exc, "report_ref", None):
                    refs[a.phase] = exc.report_ref
                db.touch(
                    a,
                    user,
                    result="INCONCLUSIVE",
                    decision={**(a.decision or {}), "reason": reason},
                    report_refs=refs,
                    end_time=db.utcnow(),
                    run_count=a.run_count + count,
                )


def dispatch(fn, task_id, user, tenant, *args):
    from management.thread_management import config_thread_manager
    from nexent.core.concurrency import ManagedTaskSpec

    def run():
        try:
            asyncio.run(fn(task_id, *args, user, tenant))
        except Exception as exc:
            on_error(task_id, user, tenant, exc)

    try:
        config_thread_manager.submit(
            "evaluation",
            ManagedTaskSpec(task_name="agent-evolution", owner="config", run_id=f"evolution-{task_id}"),
            run,
        )
    except Exception as exc:
        on_error(task_id, user, tenant, exc)
        raise


async def start(request, user, tenant):
    preview, snapshot = await resolve(request, user, tenant)
    if preview["config_digest"] != request.config_digest:
        conflict("preview_changed")
    if not preview["can_start"]:
        fail(preview["reasons"][0])
    record = material.persist_snapshot(tenant, snapshot)
    with get_db_session() as session:
        task = db.create(
            session,
            EvolutionTask,
            user,
            tenant,
            kind="offline",
            status="QUEUED",
            title=request.title,
            agent_id=request.agent_id,
            base_version=request.agent_version_no,
            objective=request.objective,
            source_evaluation_id=request.source_evaluation_id,
            snapshot=record,
            max_rounds=request.max_rounds,
            batch_size=request.batch_size,
            max_agent_runs=request.max_agent_runs,
        )
        task_id = task.task_id
        add_attempt(session, task, [], user, "BASELINE", None, target_ids=snapshot["case_ids"])
    dispatch(run_offline, task_id, user, tenant)
    return dict(task_id=task_id, status="QUEUED")


def retry(session, task, attempt_id, user):
    rows = db.history(session, task)
    if not rows or rows[-1][0].attempt_id != attempt_id:
        conflict("attempt_changed")
    phase = "DIAGNOSING" if choose_parent(rows, None)[0] else "BASELINE"
    attempt = add_attempt(
        session,
        task,
        rows,
        user,
        phase,
        task.selected_candidate_id,
        target_ids=task.snapshot["case_ids"] if phase == "BASELINE" else [],
    )
    db.touch(task, user, status="QUEUED", stop_reason=None)
    return attempt.attempt_id


async def run_offline(task_id, user, tenant):
    with db.locked(task_id, tenant) as (session, task):
        if task.status != "QUEUED":
            return
        db.touch(task, user, status="RUNNING")
        snapshot = task.snapshot
    snapshot = material.restore_snapshot(tenant, snapshot)
    while True:
        with db.locked(task_id, tenant) as (session, task):
            if task.status != "RUNNING":
                return
            rows = db.history(session, task)
            a, c = rows[-1]
            if a.result:
                rounds = sum(
                    x.phase != "BASELINE" and x.result not in ("INCONCLUSIVE", None) for x, _ in rows
                )
                if rounds >= task.max_rounds:
                    finish(task, user, "round_limit")
                    return
                a = add_attempt(
                    session, task, rows, user, "DIAGNOSING", task.selected_candidate_id, target_ids=[]
                )
                c = None
            manual = c is not None
            aid = a.attempt_id
            if a.phase == "BASELINE":
                if task.max_agent_runs and task.consumed_runs + len(snapshot["cases"]) > task.max_agent_runs:
                    finish(task, user, "budget_exhausted")
                    return
                base_ref = None
            else:
                base_ref, parent_ref = choose_parent(rows, None if manual else a.parent_id)
                parent = next((p for _, p in rows if p and p.candidate_id == a.parent_id), None)
                changes_ref = parent.cumulative_diff_ref if parent else None
                if manual:
                    validation_parent = (a.decision or {}).get("comparison_parent_id")
                    base_ref, parent_ref = choose_parent(rows, validation_parent)
        job = Experiment(task_id, aid, snapshot, user, tenant)
        if base_ref is None:
            await job.baseline()
            continue
        initial = material.read(tenant, base_ref)
        parent = initial if base_ref == parent_ref else material.read(tenant, parent_ref)
        if not manual:
            changes = material.read(tenant, changes_ref) if changes_ref else []
            if not job.generate(parent, changes):
                return
        await job.validate(initial, parent)
        if manual:
            with db.locked(task_id, tenant) as (_, task):
                if task.status == "RUNNING":
                    finish(task, user, "manual_validation")
            return


class Experiment:
    def __init__(self, task_id, aid, snapshot, user, tenant):
        self.task_id, self.aid, self.snapshot, self.user, self.tenant = task_id, aid, snapshot, user, tenant

    def lock(self):
        return db.locked(self.task_id, self.tenant)

    def current(self, session, task):
        a, c = db.history(session, task)[-1]
        if task.status != "RUNNING" or a.attempt_id != self.aid:
            raise ValueError("cancelled")
        return a, c

    async def execute(self, phase, **kwargs):
        from management.services.evolution.execution import execute_phase

        with self.lock() as (session, task):
            a, _ = self.current(session, task)
            db.touch(a, self.user, phase=phase)
        report = await execute_phase(
            task_id=self.task_id,
            attempt_id=self.aid,
            phase=phase,
            snapshot=self.snapshot,
            user_id=self.user,
            tenant_id=self.tenant,
            is_cancelled=lambda: db.is_cancelled(self.tenant, self.task_id),
            **kwargs,
        )
        with self.lock() as (session, task):
            a, _ = self.current(session, task)
            db.touch(task, self.user, consumed_runs=task.consumed_runs + report["agent_runs"])
            db.touch(
                a,
                self.user,
                report_refs={**a.report_refs, phase: report["report_ref"]},
                run_count=a.run_count + report["agent_runs"],
            )
        if report["status"] != "VALID":
            ineffective = any(str(r.get("reason")).startswith("missing_effect:") for r in report["cases"])
            raise ValueError("candidate_not_effective" if ineffective else "invalid_report")
        return report

    async def baseline(self):
        report = await self.execute("BASELINE")
        scores(report)
        if set(self.snapshot["case_ids"]) != {r["case_id"] for r in report["cases"]}:
            raise ValueError("incomplete_coverage")
        ref = material.put(self.tenant, "results", report)
        with self.lock() as (session, task):
            a, _ = self.current(session, task)
            db.touch(a, self.user, result="ACCEPTED", decision=dict(result_ref=ref), end_time=db.utcnow())

    def generate(self, parent, changes):
        from nexent.core.agents.cores.jiuwen.execution_loop import get_execution_loop

        from management.services.evolution.jiuwen import propose
        from management.thread_management import config_thread_manager

        def generating(ids):
            with self.lock() as (session, task):
                a, _ = self.current(session, task)
                if (
                    task.max_agent_runs
                    and task.consumed_runs + budget(self.snapshot, ids) > task.max_agent_runs
                ):
                    db.touch(
                        a,
                        self.user,
                        result="NO_CHANGE",
                        target_ids=ids,
                        end_time=db.utcnow(),
                        decision={"reason": "budget_exhausted"},
                    )
                    finish(task, self.user, "budget_exhausted")
                    return False
                db.touch(a, self.user, phase="GENERATING", target_ids=ids)
                return True

        # Evaluation workers have separate loops. Jiuwen's shared callbacks and HTTP clients
        # must stay on the SDK-owned loop, even for concurrent runs of the same model.
        proposal = get_execution_loop(config_thread_manager).run(
            lambda: propose(self.snapshot, parent, changes, self.tenant, generating, user=self.user)
        )
        if proposal is None:
            return False
        issue = proposal.pop("analysis", None)
        ref = material.put(self.tenant, "analysis", issue) if issue else None
        with self.lock() as (session, task):
            a, _ = self.current(session, task)
            if "target" not in proposal:
                db.touch(
                    a, self.user, result="NO_CHANGE", decision=proposal, issue_ref=ref, end_time=db.utcnow()
                )
                finish(task, self.user, proposal["reason"])
                return False
            target, value = proposal.pop("target"), proposal.pop("value")
            delta, cumulative = apply_edit(changes, target, value)
            proposal.update(
                {
                    k: v
                    for k, v in target.items()
                    if k in ("component", "field_path", "binding_id", "tool_id", "skill_id")
                }
            )
            db.touch(a, self.user, phase="VALIDATING", issue_ref=ref, decision=proposal)
            save_candidate(session, a, delta, cumulative, self.user, self.tenant)
        return True

    async def validate(self, initial, parent):
        with self.lock() as (session, task):
            a, c = self.current(session, task)
            ids = a.target_ids
            if not ids:
                raise ValueError("missing_targets")
            if task.max_agent_runs and task.consumed_runs + budget(self.snapshot, ids) > task.max_agent_runs:
                raise ValueError("budget_exhausted")
            changes = material.read(self.tenant, c.cumulative_diff_ref)
            delta = material.read(self.tenant, c.delta_ref)
            if digest(changes) != c.content_digest:
                raise ValueError("candidate_changed")
            identity = dict(
                task=self.task_id,
                attempt=self.aid,
                candidate=c.content_digest,
                parent=a.parent_id,
                config=self.snapshot["config_digest"],
                targets=ids,
            )
            kwargs = dict(candidate_id=c.candidate_id, cumulative_diff=changes, target_ids=ids, delta=[delta])
            validation = {
                **(c.validation or {}),
                "destination": destination(task, changes),
                "target_ids": ids,
            }
        target = await self.execute("TARGET_EVAL", case_ids=ids, **kwargs)
        proof, outcome = review(initial, parent, target, None, ids, identity)
        validation["target"] = summarize(parent, target)
        comparison = dict(proof=proof, target=target)
        result_ref = None
        if outcome is None:
            with self.lock() as (session, task):
                a, c = self.current(session, task)
                db.touch(c, self.user, validation=validation)
                db.touch(a, self.user, decision={**a.decision, "proof": proof})
            full = await self.execute("FULL_EVAL", **kwargs)
            outcome = decide_full(initial, parent, full, proof, identity)
            validation["full"] = summarize(parent, full)
            validation.update(validation["full"])
            result_ref = material.put(self.tenant, "results", full)
            validation["evidence"] = [
                dict(case_id=r["case_id"], execution_id=r["receipt"]["execution_id"]) for r in full["cases"]
            ]
        comparison.update(decision=outcome)
        ref = material.put(self.tenant, "comparison", comparison)
        with self.lock() as (session, task):
            a, c = self.current(session, task)
            decision = dict(
                a.decision,
                reason=outcome["reason"],
                comparison_ref=ref,
                result_ref=result_ref,
                failed_case_ids=outcome["failed_case_ids"],
            )
            accepted = outcome["accepted"]
            db.touch(
                a,
                self.user,
                result="ACCEPTED" if accepted else "REJECTED",
                decision=decision,
                end_time=db.utcnow(),
            )
            db.touch(
                c,
                self.user,
                status="VALIDATED" if accepted else "REJECTED",
                validation=dict(validation, reason=outcome["reason"]),
            )
            if accepted:
                db.touch(task, self.user, selected_candidate_id=c.candidate_id)
