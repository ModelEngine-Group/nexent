# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorized read models. Resolve the current result without materializing diffs in task lists."""

from datetime import timezone

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from infrastructure.rdb.client import get_db_session
from management.db.agent.version import batch_query_current_version_nos
from management.db.evolution import repository as db
from management.services.evolution import material
from management.services.evolution.access import (
    ACTIVE,
    APPROVED,
    authorized,
    candidate_actions,
    select_candidate,
    task_actions,
)
from management.services.evolution.decisions import change_origins, field_key


def presentation(task, candidates, can_edit, stale):
    chosen = select_candidate(task, candidates)
    state = chosen.status if chosen else None
    approved = chosen.candidate_id if state in APPROVED else None
    release = chosen.release if chosen else None
    actions = candidate_actions(task, chosen, approved, can_edit, stale)
    display = task.status.lower()
    if getattr(task, "stop_reason", None) == "review_rejected":
        display = "rejected"
    elif state == "PUBLISHED":
        display = "mounted" if (release or {}).get("workbench_version") else "published"
    elif release and (release.get("skill_id") or release.get("skill_ids")):
        display = "unbound"
    elif task.status not in ACTIVE | {"FAILED", "CANCELLED"} and chosen:
        display = (
            "stale"
            if stale
            else {
                "VALIDATED": "pending_review",
                "APPROVED": "pending_publish",
                "DRAFT": "draft",
                "STALE": "stale",
            }.get(state, display)
        )
    return dict(
        display_candidate_id=chosen.candidate_id if chosen else None,
        candidate_status=state,
        approved_candidate_id=approved,
        candidate_count=len(candidates),
        display_status=display,
        actions=task_actions(task, can_edit, has_candidate=bool(candidates)) if not approved else [],
        candidate_actions=actions,
        validation_summary=(
            {key: value for key, value in chosen.validation.items() if key not in {"evidence", "case_changes"}}
            if chosen and chosen.validation else None
        ),
        release=release,
    )


def attempt_view(a, candidate, can_edit):
    decision = a.decision or {}
    fields = ["planner", "generator", "model_calls", "missing", "operation", "discarded", "review_rejected", "reason", "diagnosis_category", "component", "field_path", "binding_id", "tool_id", "skill_id"]
    if can_edit:
        fields.extend(
            [
                "failure",
                "rule_warning",
                "issue_id",
                "hypothesis_id",
                "gaps",
                "recommended_action",
                "rationale",
                "expected_behavior",
                "diagnosis",
                "actual_answer",
                "expected_answer",
                "evidence",
            ]
        )
    result = {k: decision[k] for k in fields if k in decision}
    result.update(
        attempt_id=a.attempt_id,
        attempt_no=a.attempt_no,
        parent_id=a.parent_id,
        phase=a.phase,
        result=a.result,
        target_ids=a.target_ids,
        run_count=a.run_count,
    )
    ref = a.report_refs.get(a.phase)
    if type(ref) is int:
        result.update(report_ref=f"r{ref}", report_evaluation_id=ref)
    if candidate:
        result.update(
            candidate_id=candidate.candidate_id,
            candidate_status=candidate.status,
        )
    return result


def task_view(session, task, user, *, detail=False):
    can_edit = authorized(task, user)
    rows = db.history(session, task)
    candidates = [c for _, c in rows if c]
    production = (
        batch_query_current_version_nos([task.agent_id], task.tenant_id).get(task.agent_id)
        if task.agent_id
        else None
    )
    stale = task.kind == "offline" and production != task.base_version
    snapshot = task.snapshot
    source = dict(snapshot.get("source") or {})
    if snapshot.get("origin"):
        source["origin"] = snapshot["origin"]
    if snapshot.get("private_set"):
        source["private_set"] = True
    for key in ("evaluation_set_id", "evaluation_set_name", "source_evaluation_id", "workbench_version"):
        if snapshot.get(key) is not None and not snapshot.get("private_set"):
            source[key] = snapshot[key]
    suggestion = {
        k: v
        for k, v in (task.suggestion or {}).items()
        if k in {"title", "summary", "requirements", "kind", "proposed_name"}
    }
    if detail and suggestion.get("kind") == "offline":
        suggestion["findings"] = task.suggestion["findings"]
    result = dict(
        task_id=task.task_id,
        title=task.title,
        kind=task.kind,
        trigger=task.trigger,
        status=task.status,
        stop_reason=task.stop_reason,
        latest_phase=rows[-1][0].phase if rows else None,
        latest_attempt_id=rows[-1][0].attempt_id if rows else None,
        agent_id=task.agent_id,
        agent_name=snapshot.get("agent_name"),
        agent_version_no=task.base_version,
        scope_mode=snapshot.get("scope_mode"),
        resolved_components=snapshot.get("resolved_components"),
        source_summary=source,
        suggestion=suggestion or None,
        selected_candidate_id=task.selected_candidate_id,
        created_at=task.create_time.replace(tzinfo=timezone.utc).isoformat(),
        **presentation(task, candidates, can_edit, stale),
    )
    if detail:
        if task.kind == "offline" and snapshot.get("case_ids"):
            result["evaluation_scope"] = {
                "case_count": len(snapshot["case_ids"]),
                "available_case_count": snapshot.get("available_case_count"),
                "focus_case_count": len(snapshot.get("focus_case_ids") or []),
            }
        result.update(
            validation_missing=snapshot.get("validation_missing", []),
            attempts=[attempt_view(a, c, can_edit) for a, c in rows],
            base_version=task.base_version,
            production_version=production,
            max_rounds=task.max_rounds,
            max_agent_runs=task.max_agent_runs,
            consumed_runs=task.consumed_runs,
            objective=task.objective,
        )
        if can_edit and task.kind == "offline":
            result["diagnosis"] = snapshot.get("diagnosis")
            if task.status == "FAILED" and rows:
                failure = result["attempts"][-1].get("failure")
                if failure and failure.get("case_id") and snapshot.get("dataset_ref"):
                    try:
                        cases = material.read(task.tenant_id, snapshot["dataset_ref"])["cases"]
                    except (ValueError, OSError, KeyError):
                        cases = []  # Keep failure and retry available when the snapshot is missing.
                    case = next((c for c in cases if c["evaluation_set_case_id"] == failure["case_id"]), None)
                    if case:
                        failure = dict(failure, question=case["inputs"]["query"][:300])
                        result["attempts"][-1]["failure"] = failure
        if snapshot.get("origin") == "trace" and not snapshot.get("case_ids") and can_edit:
            result["trace_sources"] = snapshot.get("trace_sources", [])
            result["validation_input"] = material.read(task.tenant_id, snapshot["asset_ref"])["validation_input"]
        if snapshot.get("private_set"):
            result["attempts"] = [public_summary(row) for row in result["attempts"]]
            result["validation_summary"] = public_summary(result["validation_summary"])
        rejected = next((c for a, c in rows if c and (a.decision or {}).get("review_rejected")), None)
        if rejected and can_edit:
            result["review_reason"] = rejected.release_note
    return result


def public_summary(value):
    """Private reports have no standalone route. Keep measurements in the task."""
    if isinstance(value, dict):
        return {k: public_summary(v) for k, v in value.items() if k not in {"report_ref", "report_evaluation_id"}}
    if isinstance(value, list):
        return [public_summary(v) for v in value]
    return value


def list_tasks(
    user, tenant, *, page=1, page_size=20, keyword=None, display_status=None, pending_only=False, **filters
):
    items = []
    pending_count = 0
    with get_db_session() as session:
        for task in db.task_rows(session, tenant, **filters):
            if (
                task.kind == "online"
                and filters.get("conversation_id")
                and task.snapshot.get("owner_user_id", task.created_by) != user
            ):
                continue
            if task.kind == "online" and task.created_by != user:
                continue
            try:
                row = task_view(session, task, user)
            except AppException as exc:
                if exc.error_code != ErrorCode.COMMON_RESOURCE_NOT_FOUND:
                    raise
                continue
            if display_status and display_status != row["display_status"]:
                continue
            if (
                keyword
                and keyword.casefold()
                not in f"{task.title} {row['agent_name']} {row['source_summary']}".casefold()
            ):
                continue
            pending = bool((set(row["actions"]) - {"cancel"}) or row["candidate_actions"])
            pending_count += int(pending)
            if pending or not pending_only:
                items.append(row)
    start = (page - 1) * page_size
    return dict(
        items=items[start : start + page_size],
        page=page,
        page_size=page_size,
        total=len(items),
        pending_count=pending_count,
    )


def get_task(task_id, user, tenant):
    with get_db_session() as session:
        return task_view(session, db.task_query(session, tenant, task_id), user, detail=True)


def _validation_detail(candidate, attempt, changes, can_edit, tenant):
    validation = candidate.validation
    if not validation or not can_edit:
        return {k: v for k, v in validation.items() if k != "evidence"} if validation else validation
    from management.services.evolution.scoring import case_evidence

    details = attempt.decision or {}
    if details.get("result_ref"):
        report = material.read(tenant, details["result_ref"])
    elif details.get("evidence_ref"):
        reports = material.read(tenant, details["evidence_ref"])["reports"]
        report = reports.get("FULL_EVAL") or reports.get("TARGET_EVAL") or {}
    elif details.get("comparison_ref"):
        report = material.read(tenant, details["comparison_ref"]).get("target", {})
    else:
        return validation
    rows = report.get("cases", [])
    if not rows or not all(row.get("receipt", {}).get("execution_id") for row in rows):
        return validation
    return dict(validation, evidence=case_evidence(rows, changes))


def get_candidate(candidate_id, user, tenant):
    with get_db_session() as session:
        task = db.task_for_candidate(session, tenant, candidate_id)
        can_edit = authorized(task, user)
        rows = db.history(session, task)
        a, c = next((a, c) for a, c in rows if c and c.candidate_id == candidate_id)
        approved = next((x.candidate_id for _, x in rows if x and x.status in APPROVED), None)
        production = (
            batch_query_current_version_nos([task.agent_id], tenant).get(task.agent_id)
            if task.agent_id
            else None
        )
        stale = task.kind == "offline" and production != task.base_version

        def visible(change):
            if can_edit:
                return change
            return dict(
                {k: change[k] for k in ("component", "field_path", "binding_id") if k in change},
                restricted=True,
            )

        changes = material.read(tenant, c.cumulative_diff_ref)
        current = select_candidate(task, [x for _, x in rows if x])
        lineage, attempts = {}, {}
        for attempt, item in rows:
            if not item:
                continue
            info = attempt.decision or {}
            if info.get("component") and info.get("field_path"):
                lineage[item.candidate_id] = (attempt.parent_id, info)
                attempts[item.candidate_id] = attempt
        origins = change_origins(candidate_id, lineage, changes)
        output = []
        for change in changes:
            item = visible(change)
            origin = origins.get(field_key(change))
            if origin is not None:
                source = attempt_view(attempts[origin], None, can_edit)
                if source.get("operation") == "trace_first" and can_edit:
                    conversations = {
                        ref["trajectory_id"]: ref["conversation_id"]
                        for ref in task.snapshot.get("trace_sources", []) if ref.get("trajectory_id")
                    }
                    source["evidence"] = [
                        dict(step, conversation_id=step.get("conversation_id") or conversations.get(step["trajectory_id"]))
                        for step in source.get("evidence") or [] if isinstance(step, dict) and step.get("trajectory_id")
                    ]
                item = dict(item, origin=source)
            output.append(item)
        validation = _validation_detail(c, a, changes, can_edit, tenant)
        if task.snapshot.get("private_set"):
            validation = public_summary(validation)
        return dict(
            task_id=task.task_id,
            candidate_id=candidate_id,
            attempt_id=a.attempt_id,
            parent_id=a.parent_id,
            status=c.status,
            content_digest=c.content_digest,
            delta=visible(material.read(tenant, c.delta_ref)),
            cumulative_diff=output,
            operation=(a.decision or {}).get("operation"),
            validation=validation,
            reason=(c.release_note if c.status == "REJECTED" else None) or (a.decision or {}).get("reason"),
            approved_target=c.approved_target,
            target=(c.validation or {}).get("destination") or (task.suggestion or {}).get("target"),
            release=c.release,
            can_publish=can_edit,
            actions=candidate_actions(task, c, approved, can_edit, stale, latest=c is current),
        )
