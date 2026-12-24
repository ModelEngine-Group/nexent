# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management-owned experiment loop. Release locks before invoking a model or AgentOS."""

import asyncio
import logging

from infrastructure.rdb.client import get_db_session
from management.db.evolution import repository as db
from management.db.evolution.models import EvolutionAttempt, EvolutionCandidate, EvolutionTask
from management.services.evolution import guards, material, tool_text
from management.services.evolution.context import conflict, fail, resolve
from management.services.evolution.decisions import apply_edit, decide_full, scores, screen
from management.services.evolution.preflight import digest, expand_cases
from management.services.evolution.scoring import process_summary

logger = logging.getLogger(__name__)


def budget(snapshot, target_ids, *, repeat=False):
    return len(snapshot["cases"]) + (2 if repeat else 1) * len(expand_cases(snapshot["cases"], target_ids))


def choose_parent(rows, parent_id):
    baseline = next(
        (a.decision["result_ref"] for a, c in rows if a.phase == "BASELINE" and a.result == "ACCEPTED"), None
    )
    if not baseline:
        baseline = next((a.decision["baseline_ref"] for a, _ in rows if (a.decision or {}).get("baseline_ref")), None)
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


def _record_phase_usage(task, attempt, user, report_ref, count):
    """Account for a phase once under the task lock, including a late cancellation."""
    if attempt.report_refs.get(attempt.phase) == report_ref:
        return
    db.touch(task, user, consumed_runs=task.consumed_runs + count)
    db.touch(
        attempt,
        user,
        report_refs={**attempt.report_refs, attempt.phase: report_ref},
        run_count=attempt.run_count + count,
    )


def on_error(task_id, user, tenant, exc):
    from management.services.evolution.execution import execution_error, is_runtime_mismatch

    reason = str(exc) if isinstance(exc, ValueError) and str(exc).isidentifier() else "execution_failed"
    if is_runtime_mismatch(exc):
        reason = "runtime_mismatch"
    failure = getattr(exc, "failure", None)
    if failure:
        reason = execution_error(exc)
    with db.locked(task_id, tenant) as (session, task):
        count = getattr(exc, "agent_runs", 0)
        if task.status == "CANCELLED":
            # Only the interrupted phase may finish accounting. Never reopen a cancelled task.
            ref = getattr(exc, "report_ref", None)
            if task.kind == "offline" and ref is not None:
                rows = db.history(session, task)
                if rows:
                    attempt, _ = rows[-1]
                    if (attempt.attempt_id == getattr(exc, "attempt_id", None)
                            and attempt.phase == getattr(exc, "phase", None)):
                        _record_phase_usage(task, attempt, user, ref, count)
            return
        if task.status not in ("RUNNING", "QUEUED"):
            return
        logger.error("Evolution task %s failed (%s, %s)", task_id, type(exc).__name__, reason)
        rows = db.history(session, task)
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
                    decision={**(a.decision or {}), "reason": reason, **({"failure": failure} if failure else {})},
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
            source_evaluation_id=snapshot.get("source_evaluation_id"),
            snapshot=record,
            max_rounds=request.max_rounds,
            batch_size=request.batch_size,
            max_agent_runs=request.max_agent_runs,
        )
        task_id = task.task_id
        if snapshot.get("origin") == "trace":
            add_attempt(session, task, [], user, "GENERATING", None, target_ids=[], decision={"operation": "trace_first"})
        else:
            add_attempt(session, task, [], user, "BASELINE", None, target_ids=snapshot["case_ids"])
    dispatch(run_offline, task_id, user, tenant)
    return dict(task_id=task_id, status="QUEUED")


def retry(session, task, attempt_id, user):
    rows = db.history(session, task)
    if not rows or rows[-1][0].attempt_id != attempt_id:
        conflict("attempt_changed")
    current, draft = rows[-1]
    if draft:
        if draft.status != "DRAFT":
            conflict("candidate_state_changed")
        decision = {k: v for k, v in current.decision.items() if k not in ("reason", "failure")}
        db.touch(current, user, result=None, end_time=None, decision=decision)
        db.touch(task, user, status="QUEUED", stop_reason=None)
        return current.attempt_id
    trace = (current.decision or {}).get("operation") == "trace_first"
    phase = "GENERATING" if trace else ("DIAGNOSING" if choose_parent(rows, None)[0] else "BASELINE")
    attempt = add_attempt(
        session,
        task,
        rows,
        user,
        phase,
        task.selected_candidate_id,
        target_ids=task.snapshot["case_ids"] if phase == "BASELINE" else [],
        decision={k: v for k, v in (current.decision or {}).items() if k in {"operation", "checkpoint_ref"}},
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
                rounds = sum(1 for x, candidate in rows if candidate and
                             (x.decision or {}).get("operation") != "manual")
                if rounds >= task.max_rounds:
                    finish(task, user, "round_limit")
                    return
                a = add_attempt(session, task, rows, user, "DIAGNOSING", task.selected_candidate_id, target_ids=[])
                c = None
            decision = a.decision or {}
            manual = decision.get("operation") == "manual"
            aid, has_candidate = a.attempt_id, c is not None
            base_ref, parent_ref = choose_parent(rows, decision.get("comparison_parent_id", a.parent_id))
            parent = next((p for _, p in rows if p and p.candidate_id == a.parent_id), None)
            changes_ref = parent.cumulative_diff_ref if parent else None
        job = Experiment(task_id, aid, snapshot, user, tenant)
        if snapshot.get("origin") == "trace" and not snapshot["case_ids"]:
            if not has_candidate and not job.generate(None, []):
                return
            if not await job.prepare_trace():
                return
            snapshot = job.snapshot
            has_candidate = True
        if base_ref is None:
            await job.baseline()
            continue
        initial = material.read(tenant, base_ref)
        parent = initial if base_ref == parent_ref else material.read(tenant, parent_ref)
        if not has_candidate:
            changes = material.read(tenant, changes_ref) if changes_ref else []
            if not job.generate(parent, changes):
                return
        await job.validate(initial, parent)
        if manual:
            with db.locked(task_id, tenant) as (_, task):
                if task.status == "RUNNING":
                    finish(task, user, "manual_validation")
            return


async def _until_cancelled(generate, task_id, tenant):
    from nexent.core.concurrency import run_blocking

    work = asyncio.create_task(generate)
    try:
        while not work.done():
            done, _ = await asyncio.wait({work}, timeout=1)
            if not done and await run_blocking(
                "evolution-cancel", db.is_cancelled, tenant, task_id, lane="control-io", owner="management"
            ):
                raise ValueError("cancelled")
        return work.result()
    finally:
        if not work.done():
            work.cancel()
        await asyncio.gather(work, return_exceptions=True)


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

    async def prepare_trace(self):
        from contracts.errors.exceptions import AppException
        from management.services.evolution.validation import freeze_validation

        reason = "review_first" if self.snapshot["review_first"] else "validation_required"
        if not self.snapshot["review_first"] and not self.snapshot["validation_missing"]:
            try:
                with self.lock() as (session, task):
                    a, _ = self.current(session, task)
                    self.snapshot = await freeze_validation(
                        session, task, a, self.snapshot["validation_input"], self.user, self.tenant
                    )
                return True
            except AppException as exc:
                reason = (exc.details or {}).get("reason", "validation_required")
        with self.lock() as (session, task):
            a, _ = self.current(session, task)
            db.touch(a, self.user, phase="VALIDATING", end_time=db.utcnow())
            pending = dict(task.snapshot)
            if reason != "review_first" and reason != "validation_required":
                pending["validation_missing"] = [reason]
            db.touch(task, self.user, status="COMPLETED", stop_reason=reason, snapshot=pending)
        return False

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
            a, _ = db.history(session, task)[-1]
            cancelled = task.status == "CANCELLED"
            if (task.status != "RUNNING" and not cancelled) or a.attempt_id != self.aid or a.phase != phase:
                raise ValueError("cancelled")
            _record_phase_usage(task, a, self.user, report["report_ref"], report["agent_runs"])
        # Commit the dispatched calls before stopping the worker.
        if cancelled:
            raise ValueError("cancelled")
        if report["status"] != "VALID":
            ineffective = any(str(r.get("reason")).startswith("missing_effect:") for r in report["cases"])
            error = ValueError("candidate_not_effective" if ineffective else "invalid_report")
            invalid = [r for r in report["cases"] if r["status"] != "VALID"]
            error.failure = dict(step="effects" if ineffective else "score", total=len(report["cases"]),
                                 completed=len(report["cases"]) - len(invalid))
            if len(invalid) == 1:
                error.failure["case_id"] = invalid[0]["case_id"]
            raise error
        return report

    async def baseline(self):
        with self.lock() as (session, task):
            a, _ = self.current(session, task)
            key = (a.decision or {}).get("checkpoint_ref")
            completed = material.read(self.tenant, key) if key else {}
            missing = len(self.snapshot["cases"]) - len(completed)
            if task.max_agent_runs and task.consumed_runs + missing > task.max_agent_runs:
                raise ValueError("budget_exhausted")

        def checkpoint(row, report_id):
            completed[str(row["case_id"])] = dict(row, report_ref=report_id)
            ref = material.put(self.tenant, "baseline", completed)
            with self.lock() as (session, task):
                a, _ = self.current(session, task)
                db.touch(a, self.user, decision={**(a.decision or {}), "checkpoint_ref": ref})

        report = await self.execute("BASELINE", completed=completed, checkpoint=checkpoint)
        scores(report)
        if set(self.snapshot["case_ids"]) != {r["case_id"] for r in report["cases"]}:
            raise ValueError("incomplete_coverage")
        ref = material.put(self.tenant, "results", report)
        with self.lock() as (session, task):
            a, draft = self.current(session, task)
            if draft:
                db.touch(a, self.user, phase="VALIDATING", decision={**a.decision, "baseline_ref": ref})
            else:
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

        def record(**facts):
            # Persist at invocation time so a failed generation leaves its actual provenance.
            with self.lock() as (session, task):
                attempt, _ = self.current(session, task)
                db.touch(attempt, self.user, decision={**(attempt.decision or {}), **facts})

        # Evaluation workers have separate loops. Jiuwen's shared callbacks and HTTP clients
        # must stay on the SDK-owned loop, even for concurrent runs of the same model.
        if parent is None:
            from management.services.evolution.jiuwen import trace_proposal

            def generate():
                return trace_proposal(self.snapshot, self.user, self.tenant, record=record)
        else:
            def generate():
                return propose(self.snapshot, parent, changes, self.tenant, generating, user=self.user, record=record)

        proposal = get_execution_loop(config_thread_manager).run(
            lambda: _until_cancelled(generate(), self.task_id, self.tenant)
        )
        if proposal is None:
            return False
        proposal = dict(proposal)
        issue = proposal.pop("analysis", None)
        ref = material.put(self.tenant, "analysis", issue) if issue else None
        with self.lock() as (session, task):
            a, _ = self.current(session, task)
            proposal = {**(a.decision or {}), **proposal}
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
            candidate = save_candidate(session, a, delta, cumulative, self.user, self.tenant)
            if parent is None:
                db.touch(candidate, self.user, validation={"destination": destination(task, cumulative)})
        return True

    async def validate(self, initial, parent):
        with self.lock() as (session, task):
            a, c = self.current(session, task)
            ids = a.target_ids
            if not ids:
                raise ValueError("missing_targets")
            prior = (a.decision or {}).get("screen_ref")
            delta = material.read(self.tenant, c.delta_ref)
            repeat = delta["component"] == "skill_content"
            needed = budget(self.snapshot, ids, repeat=repeat)
            if prior:
                needed -= len(expand_cases(self.snapshot["cases"], ids))
            if task.max_agent_runs and task.consumed_runs + needed > task.max_agent_runs:
                raise ValueError("budget_exhausted")
            changes = material.read(self.tenant, c.cumulative_diff_ref)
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
        if prior:
            saved = material.read(self.tenant, prior)
            if saved["identity"] != identity:
                raise ValueError("invalid_target_proof")
            target = saved["target"]
        else:
            target = await self.execute("TARGET_EVAL", case_ids=ids, **kwargs)
        proof, outcome = review(initial, parent, target, None, ids, identity)
        validation["target"] = summarize(parent, target)
        comparison = dict(proof=proof, target=target)
        result_ref = None
        if outcome is None and repeat:
            repeated = await self.execute("STABILITY_EVAL", case_ids=ids, **kwargs)
            comparison["stability"] = repeated
            validation["stability"] = summarize(parent, repeated)
            unstable = guards.unstable_cases(target, repeated, ids)
            if unstable:
                outcome = dict(accepted=False, reason="unstable_target", failed_case_ids=unstable)
        if outcome is None:
            with self.lock() as (session, task):
                a, c = self.current(session, task)
                db.touch(c, self.user, validation=validation)
                screen_ref = prior or material.put(self.tenant, "screen", dict(identity=identity, target=target))
                db.touch(a, self.user, decision={**a.decision, "proof": proof, "screen_ref": screen_ref})
            full = await self.execute("FULL_EVAL", **kwargs)
            outcome = decide_full(initial, parent, full, proof, identity)
            validation["full"] = summarize(parent, full)
            validation.update(validation["full"])
            validation["from_baseline"] = summarize(initial, full)
            validation["baseline"] = summarize(initial, initial)
            baseline_scores = scores(initial)
            validation["case_changes"] = [
                dict(case_id=row["case_id"], before=baseline_scores[str(row["case_id"])], after=row["quality_score"],
                     passed=row["passed"]) for row in full["cases"]
            ]
            result_ref = material.put(self.tenant, "results", full)
            validation["evidence"] = [
                dict(case_id=r["case_id"], execution_id=r["receipt"]["execution_id"]) for r in full["cases"]
            ]
        if outcome["accepted"]:
            reason, warning = await guards.review_rules(delta, self.snapshot, self.user, self.tenant)
            if reason:
                outcome.update(accepted=False, reason=reason)
                validation["rule_warning"] = warning
            else:
                validation.update(await tool_text.display_labels(
                    changes, self.snapshot.get("diagnosis_fields", []), self.user, self.tenant))
        comparison.update(decision=outcome)
        ref = material.put(self.tenant, "comparison", comparison)
        with self.lock() as (session, task):
            a, c = self.current(session, task)
            decision = dict(
                a.decision,
                reason=outcome["reason"],
                rule_warning=validation.get("rule_warning"),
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
