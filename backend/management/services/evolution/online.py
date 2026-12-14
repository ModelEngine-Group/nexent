# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Create online tasks only for admitted replies and handle existing private suggestions."""

from contracts.errors.exceptions import AppException
from infrastructure.rdb.client import get_db_session
from management.db.conversation.trace_source import actor_roles, admitted_epoch, admitted_feedback, resolve_source
from management.db.evolution import repository as db
from management.db.evolution.models import EvolutionTask
from management.services.conversation.reply_trace import load_reply_trace
from management.services.evolution import runner
from management.services.evolution.access import ACTIVE, authorized
from management.services.evolution.context import conflict
from management.services.evolution.online_skills import new_draft, propose, purpose_for
from nexent.core.concurrency import run_blocking
from nexent.monitor.local_content import local_content_value


def _pending(session, existing, source, purpose):
    original = existing.snapshot["source"]
    if original["reply_revision"] != source["reply_revision"]:
        return False
    if existing.status in ACTIVE:
        return True
    if (existing.suggestion or {}).get("kind") != purpose:
        return False
    if existing.status == "WAITING_CONFIRMATION":
        return True
    if existing.status == "COMPLETED":
        return any(c and c.status in {"DRAFT", "VALIDATED", "APPROVED"} for _, c in db.history(session, existing))
    return False


def _reserve(reply):
    source, tenant, owner = reply["source"], reply["tenant_id"], reply["user_id"]
    with get_db_session() as session:
        resolve_source(session, source, owner, tenant, actor_roles(session, owner, tenant), lock=True)
        if reply["epoch"] is None or admitted_epoch(session, source, owner, tenant) != reply["epoch"]:
            conflict("epoch_changed")
        t = EvolutionTask
        existing = session.scalars(db.active(t, tenant).where(
            t.kind == "online", t.conversation_id == source["conversation_id"],
            t.assistant_message_id == source["assistant_message_id"],
        ).order_by(t.task_id.desc()))
        purpose = purpose_for(reply)
        for task in existing:
            # Notifications can repeat even after a terminal decision.
            if task.snapshot["source"] == source or _pending(session, task, source, purpose):
                return task.task_id, task.trigger, False

        task = db.create(
            session, t, owner, tenant, kind="online", trigger="auto", status="QUEUED",
            title=reply["agent_name"][:100], agent_id=reply["agent_id"], base_version=reply["agent_version_no"],
            conversation_id=source["conversation_id"], assistant_message_id=source["assistant_message_id"],
            source_run_id=reply["run_id"], source_epoch=reply["epoch"], max_rounds=1, batch_size=1,
            snapshot={"source": source, "agent_name": reply["agent_name"], "core": reply["core"],
                      "workbench_version": reply["workbench_version"], "owner_user_id": owner,
                      "requested_by": owner, "execution_ids": reply["executions"]},
        )
        return task.task_id, task.trigger, True


async def analyze_automatic(source: dict, user_id: str, tenant_id: str):
    try:
        reply = await run_blocking(
            "online-read-trace", load_reply_trace, source, user_id, tenant_id, automatic=True,
            lane="control-io", owner="management",
        )
        task_id, trigger, fresh = await run_blocking(
            "online-reserve", _reserve, reply, lane="control-io", owner="management",
        )
    except AppException as exc:
        if exc.details.get("reason") in {"trace_unavailable", "reply_not_found", "epoch_changed", "source_changed"}:
            return None
        raise
    if fresh:
        runner.dispatch(_run, task_id, user_id, tenant_id, reply)
    return task_id, trigger


def _eligible(session, task, reply):
    if task.trigger != "auto":
        return True
    current = admitted_feedback(session, task.snapshot["source"], task.created_by, task.tenant_id)
    if not current or current["epoch"] != task.source_epoch:
        return False
    if current["source"] != reply["source"]:
        reply.update(source=current["source"], opinion_flag=current["opinion_flag"],
                     comment=local_content_value(current["comment"], redact_json_strings=True))
        task.snapshot = {**task.snapshot, "source": current["source"]}
    return True


async def _run(task_id, reply, user, tenant):
    with db.locked(task_id, tenant) as (session, task):
        if task.status != "QUEUED":
            return
        draft = reply is None
        if not draft and not _eligible(session, task, reply):
            db.touch(task, user, status="CANCELLED", stop_reason="epoch_changed")
            return
        suggestion = task.suggestion
        runner.add_attempt(session, task, db.history(session, task), user,
                           "GENERATING" if draft else "DIAGNOSING", None, target_ids=[])
        db.touch(task, user, status="RUNNING")

    while True:
        if draft:
            delta = await new_draft(suggestion, user, tenant)
            reason = None
        else:
            # Read the capture as its owner. Analyze and derive resources only as the requester.
            evidence = dict(reply, owner_user_id=reply["user_id"], user_id=user)
            suggestion, delta, reason = await propose(evidence)
            if suggestion:
                suggestion.update(reply_revision=reply["source"]["reply_revision"], evidence_refs=[
                    {"trajectory_id": n["trajectory_id"], "span_id": n["span_id"], "name": n["name"]}
                    for n in reply["nodes"] if n["kind"] == "tool" or n.get("skill_id")
                ])

        with db.locked(task_id, tenant) as (session, task):
            if task.status != "RUNNING":
                return
            attempt, _ = db.history(session, task)[-1]
            if not draft and not _eligible(session, task, reply):
                db.touch(task, user, status="CANCELLED", stop_reason="epoch_changed")
                db.touch(attempt, user, result="NO_CHANGE", end_time=db.utcnow())
                return
            if not draft and evidence["source"] != reply["source"]:
                # A feedback event reused this in-flight task. Only its latest revision may be saved.
                continue
            decision = {"reason": reason}
            status = "NO_IMPROVEMENT"
            if suggestion:
                status = "WAITING_CONFIRMATION"
                task.title = suggestion["title"][:100]
                decision.update(component=suggestion["kind"], rationale=suggestion["summary"],
                                evidence=suggestion["evidence_refs"])
            if delta:
                runner.save_candidate(session, attempt, delta, [delta], user, tenant)
                decision.update({k: delta[k] for k in ("binding_id", "skill_id", "field_path") if k in delta})
                attempt.phase = "GENERATING"
                status = "COMPLETED"
            db.touch(attempt, user, decision=decision, result=None if delta else "NO_CHANGE", end_time=db.utcnow())
            db.touch(task, user, suggestion=suggestion, status=status, stop_reason=reason)
            return


async def handle(task_id: int, action: str, user: str, tenant: str) -> None:
    with db.locked(task_id, tenant) as (session, task):
        authorized(task, user)
        if task.kind != "online":
            conflict("not_online")
        if action == "dismiss" and task.status == "WAITING_CONFIRMATION":
            db.touch(task, user, status="CANCELLED", stop_reason="dismissed")
            return
        confirmation = (task.suggestion or {}).get("kind") == "new_skill"
        if action == "draft" and confirmation:
            if task.status in ACTIVE or any(c for _, c in db.history(session, task)):
                return
            if task.status != "WAITING_CONFIRMATION":
                conflict("task_state_changed")
        elif action == "retry" and task.status == "FAILED":
            if any(c for _, c in db.history(session, task)):
                conflict("retry_candidate_validation")
        else:
            conflict("task_state_changed")
        snapshot = task.snapshot
        automatic = task.trigger == "auto"
        if not confirmation:
            reply = load_reply_trace(snapshot["source"], snapshot["requested_by"], tenant, automatic=automatic)
        db.touch(task, user, status="QUEUED", stop_reason=None)
    runner.dispatch(_run, task_id, user, tenant, None if confirmation else reply)
