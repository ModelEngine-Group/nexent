# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""User decisions apply to a single immutable candidate under its task lock."""

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from infrastructure.rdb.client import bound_ambient_session, get_db_session
from management.db.evolution import repository as db
from management.services.evolution import material, runner, views
from management.services.evolution.access import APPROVED, authorized, candidate_actions, select_candidate, task_actions
from management.services.evolution.context import conflict, fail
from management.services.evolution.decisions import apply_edit, field_key
from management.services.evolution.preflight import digest


def require_write(task, user):
    if not authorized(task, user):
        raise AppException(ErrorCode.COMMON_FORBIDDEN)


async def task_action(task_id, action, user, tenant, attempt_id=None, *, include_script=False):
    with db.locked(task_id, tenant) as (session, task):
        require_write(task, user)
        online = task.kind == "online"
        if action == "cancel" and task.status == "CANCELLED":
            return dict(task_id=task_id, status=task.status)
        if action not in task_actions(task, True) and not (online and action == "draft"):
            conflict("task_state_changed")
        if action == "cancel":
            db.touch(task, user, status="CANCELLED", stop_reason="cancelled")
            return dict(task_id=task_id, status=task.status)
        if not online:
            next_id = runner.retry(session, task, attempt_id, user)
    if online:
        from management.services.evolution.online import handle

        await handle(task_id, action, user, tenant, include_script=include_script)
        row = views.get_task(task_id, user, tenant)
        return dict(task_id=task_id, status=row["status"], stop_reason=row["stop_reason"])
    runner.dispatch(runner.run_offline, task_id, user, tenant)
    return dict(task_id=task_id, attempt_id=next_id, status="QUEUED")


def revise_content(delta, changes, value):
    if delta["component"] == "new_skill":
        from contracts.evolution_skill import SkillDraft

        try:
            value = SkillDraft.model_validate(value).model_dump(exclude_none=True)
        except ValueError:
            fail("invalid_skill")
        if bool(value.get("files")) != bool(delta["after"].get("files")):
            fail("invalid_skill")
        if value == delta["after"]:
            fail("no_change")
        return dict(delta, before=delta["after"], after=value), [dict(delta, before=None, after=value)]
    target = {k: v for k, v in delta.items() if k not in ("before", "after")}
    original = next((d["before"] for d in changes if field_key(d) == field_key(delta)), delta["after"])
    try:
        change, updated = apply_edit(changes, dict(target, value=original), value)
    except ValueError as exc:
        fail(str(exc))
    if not updated:
        fail("empty_candidate")
    return change, updated


def check_approval(a, c, target):
    validation = c.validation or {}
    report = validation.get("full") or validation.get("joint") or {}
    if a.result != "ACCEPTED" or not report.get("report_evaluation_id"):
        conflict("missing_validation")
    if not target or target != validation.get("destination"):
        conflict("target_changed")


def revision(session, task, rows, a, c, changes, value, user, tenant):
    delta = material.read(tenant, c.delta_ref)
    change, updated = revise_content(delta, changes, value)
    decision = {
        k: v
        for k, v in (a.decision or {}).items()
        if k in {"component", "field_path", "binding_id", "skill_id", "tool_id", "diagnosis_category"}
    }
    decision.update(
        operation="manual",
        comparison_parent_id=c.candidate_id
        if a.result == "ACCEPTED"
        else (a.decision or {}).get("comparison_parent_id", a.parent_id)
    )
    attempt = runner.add_attempt(
        session, task, rows, user, "VALIDATING", c.candidate_id, target_ids=a.target_ids, decision=decision
    )
    draft = runner.save_candidate(session, attempt, change, updated, user, tenant)
    if task.kind == "offline":
        db.touch(draft, user, validation={"destination": runner.destination(task, updated)})
    return draft.candidate_id


async def mutate(candidate_id, action, body, user, tenant):
    dispatch = None
    target = body.get("target")
    with get_db_session() as session, bound_ambient_session(session):
        task = db.task_for_candidate(session, tenant, candidate_id, lock=True)
        require_write(task, user)
        task_id = task.task_id
        rows = db.history(session, task)
        a, c = next((a, c) for a, c in rows if c and c.candidate_id == candidate_id)
        approved = next((x.candidate_id for _, x in rows if x and x.status in APPROVED), None)
        current = select_candidate(task, [x for _, x in rows if x])
        # While validating, the UI shows the last accepted result. Only the running
        # attempt itself can acknowledge a duplicate validation submission.
        pending = (action == "validate" and task.kind == "offline" and task.status in {"QUEUED", "RUNNING"}
                   and c is rows[-1][1] and c.status == "DRAFT" and not approved
                   and (c.validation or {}).get("request_digest") == digest(body))
        if current is not c and not pending:
            conflict("candidate_changed")
        if task.kind == "offline" and task.status in {"CANCELLED", "FAILED"}:
            conflict("task_state_changed")
        if body["content_digest"] != c.content_digest:
            conflict("candidate_changed")
        changes = material.read(tenant, c.cumulative_diff_ref)
        if not changes or digest(changes) != c.content_digest:
            conflict("candidate_changed")
        if action == "publish" and c.release and (c.status == "PUBLISHED" or c.release.get("skill_id")):
            if c.approved_target != target:
                conflict("target_changed")
            return dict(status=c.status, release=c.release, actions=[])
        if action == "approve" and c.status == "APPROVED":
            if c.approved_target != target:
                conflict("target_changed")
            if task.status != "COMPLETED":
                conflict("task_state_changed")
            check_approval(a, c, target)
            from management.services.evolution.publication import checked_report, check_destination

            checked_report(task, c, tenant)
            check_destination(task, target, user, tenant)
            db.touch(c, user, release_note=body.get("release_note", c.release_note))
            return dict(status=c.status, candidate_id=candidate_id, approved_target=target)
        if (
            action == "validate"
            and (c.validation or {}).get("request_digest") == digest(body)
            and (task.status in ("QUEUED", "RUNNING") or c.status == "VALIDATED")
        ):
            if task.kind == "online":
                from management.services.evolution.online_validation import prepare_validation

                current = await prepare_validation(task, c, body, user, tenant)
                if current["request_digest"] != c.validation["environment_digest"]:
                    conflict("environment_changed")
            return dict(task_id=task_id)
        stale = (task.kind == "offline" and task.snapshot.get("origin") == "trace"
                 and views.batch_query_current_version_nos([task.agent_id], tenant).get(task.agent_id) != task.base_version)
        if action not in candidate_actions(task, c, approved, True, stale):
            conflict("candidate_state_changed")
        if action == "reject":
            discard = c.status == "DRAFT" and (a.decision or {}).get("operation") == "manual"
            db.touch(c, user, status="REJECTED", release_note=body.get("reason"))
            db.touch(a, user, decision={**(a.decision or {}), "discarded" if discard else "review_rejected": True})
            if not discard:
                db.touch(task, user, stop_reason="review_rejected")
        elif action == "revise":
            candidate_id = revision(session, task, rows, a, c, changes, body["value"], user, tenant)
        elif action == "validate":
            if rows[-1][0].attempt_id != a.attempt_id:
                conflict("newer_revision_exists")
            if task.kind == "online":
                from management.services.evolution.online_validation import (
                    prepare_validation,
                    validate_online,
                )

                if body.get("cases"):
                    fail("invalid_case_selection")
                prepared = await prepare_validation(task, c, body, user, tenant)
                dispatch = (validate_online, candidate_id, prepared)
            else:
                if runner.destination(task, changes) != target:
                    conflict("target_changed")
                if task.snapshot.get("origin") == "trace" and not task.snapshot.get("case_ids"):
                    from management.services.evolution.validation import freeze_validation

                    await freeze_validation(session, task, a, body, user, tenant)
                elif any(k not in ("target", "content_digest") for k in body):
                    fail("frozen_evaluation_required")
                dispatch = (runner.run_offline,)
            db.touch(task, user, status="QUEUED", stop_reason=None)
            validation = {"request_digest": digest(body), "destination": target}
            if task.kind == "online":
                validation["environment_digest"] = prepared["request_digest"]
            db.touch(c, user, validation=validation)
            db.touch(a, user, result=None, start_time=db.utcnow(), end_time=None)
        elif action in ("approve", "publish"):
            from management.services.evolution.publication import check_destination, checked_report, publish

            check_approval(a, c, target)
            check_destination(task, target, user, tenant)
            if action == "approve":
                checked_report(task, c, tenant)
                db.touch(
                    c,
                    user,
                    status="APPROVED",
                    approved_by=user,
                    approved_at=db.utcnow(),
                    approved_target=target,
                    release_note=body.get("release_note"),
                )
            else:
                if c.approved_target != target:
                    conflict("target_changed")
                release = await publish(session, task, c, changes, user, tenant)
                released = release.get("agent_version_no") or release.get("workbench_version")
                db.touch(
                    c,
                    user,
                    status="PUBLISHED" if released else "APPROVED",
                    published_version=release.get("agent_version_no"),
                    release=release,
                )
    if dispatch:
        runner.dispatch(dispatch[0], task_id, user, tenant, *dispatch[1:])
        return dict(task_id=task_id)
    return views.get_candidate(candidate_id, user, tenant)


async def trial(candidate_id, body, user, tenant):
    from management.services.evolution.execution import trial_pair

    with get_db_session() as session, bound_ambient_session(session):
        task = db.task_for_candidate(session, tenant, candidate_id, lock=True)
        require_write(task, user)
        rows = db.history(session, task)
        current = select_candidate(task, [c for _, c in rows if c])
        if not current or current.candidate_id != candidate_id or current.content_digest != body.content_digest:
            conflict("candidate_changed")
        stale = views.batch_query_current_version_nos([task.agent_id], tenant).get(task.agent_id) != task.base_version
        if "trial" not in candidate_actions(task, current, None, True, stale):
            conflict("candidate_state_changed")
        changes = material.read(tenant, current.cumulative_diff_ref)
        if digest(changes) != body.content_digest:
            conflict("candidate_changed")
        args = (task.task_id, current.attempt_id, candidate_id, task.agent_id, task.base_version, changes,
                body, user, tenant, task.snapshot.get("resource_digest"),
                material.read(tenant, task.snapshot["asset_ref"])["targets"] if "skill_script" in
                task.snapshot.get("resolved_components", []) else [])
    try:
        return await trial_pair(*args)
    except ValueError as exc:
        fail(str(exc) if str(exc).isidentifier() else "input_unavailable")
