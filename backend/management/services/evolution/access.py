# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Task visibility and action predicates shared by REST reads and mutations."""

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AgentDraftEditError, AgentNotFoundError, AppException, ForbiddenError

ACTIVE = {"QUEUED", "RUNNING"}
APPROVED = {"APPROVED", "PUBLISHED"}


def authorized(task, user):
    """Online tasks are private to the requester. Automatic tasks belong to the conversation owner."""
    snapshot = getattr(task, "snapshot", {}) or {}
    if (snapshot.get("origin") == "trace" or snapshot.get("diagnosis")) and task.created_by != user:
        raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND)
    if task.kind == "online":
        if task.created_by != user:
            raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND)
        return True
    from management.services.agent.authorization import authorize_debug_version, require_agent_draft_edit

    try:
        authorize_debug_version(task.agent_id, task.base_version, user, task.tenant_id)
    except (ForbiddenError, AgentNotFoundError) as exc:
        raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND) from exc
    try:
        require_agent_draft_edit(agent_id=task.agent_id, tenant_id=task.tenant_id, user_id=user)
    except AgentDraftEditError:
        return False
    return True


def task_actions(task, can_edit, *, has_candidate=False):
    if not can_edit:
        return []
    if task.status in ACTIVE:
        return ["cancel"]
    if task.status == "FAILED":
        if task.kind == "offline" and task.stop_reason == "runtime_mismatch":
            return []
        # Once an online draft exists, retry its validation from the candidate.
        return [] if task.kind == "online" and has_candidate else ["retry"]
    if task.kind == "online" and task.status == "WAITING_CONFIRMATION":
        return ["draft", "dismiss"]
    return []


def select_candidate(task, candidates):
    approved = next((c for c in candidates if c.status in APPROVED), None)
    selected = next((c for c in candidates if c.candidate_id == task.selected_candidate_id), None)
    latest = candidates[-1] if candidates else None
    draft = latest if latest and latest.status == "DRAFT" else None
    if approved:
        return approved
    if getattr(task, "stop_reason", None) == "review_rejected":
        return None
    if task.status in ACTIVE and task.kind == "offline":
        draft = None
    return draft or (selected if selected and selected.status == "VALIDATED" else None)


def candidate_actions(task, candidate, approved_id, can_edit, stale, *, latest=True):
    if not latest or not can_edit or task.status in ACTIVE or task.status == "CANCELLED" or candidate is None:
        return []
    if task.kind == "offline" and task.status == "FAILED":
        return []
    if candidate.release and (candidate.release.get("skill_id") or candidate.release.get("skill_ids")):
        return []
    if approved_id:
        if approved_id != candidate.candidate_id or candidate.status != "APPROVED":
            return []
        return ["reject"] if stale else ["publish", "reject"]
    if stale or candidate.status in {"PUBLISHED", "REJECTED", "STALE"}:
        return []
    if candidate.status == "DRAFT":
        return (["trial"] if task.kind == "offline" else []) + ["revise", "validate", "reject"]
    if (candidate.status == "VALIDATED" and task.status == "COMPLETED"
            and task.selected_candidate_id == candidate.candidate_id and candidate.validation):
        if not (candidate.validation.get("full") or candidate.validation.get("joint")):
            return []
        return (["trial"] if task.kind == "offline" else []) + ["revise", "approve", "reject"]
    return []
