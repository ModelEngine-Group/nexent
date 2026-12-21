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
from management.services.evolution.online_skills import new_draft, propose
from nexent.core.concurrency import run_blocking
from nexent.monitor.local_content import local_content_value


def should_investigate(reply):
    return bool(reply.get("comment") or reply.get("opinion_flag") or any(
        n.get("dispatched") or n.get("rejection") or n.get("skill_id")
        or n.get("business_status") in {"error", "failed"} for n in reply["nodes"]
    ))


def _reserve(reply, request=None):
    source, tenant, owner = reply["source"], reply["tenant_id"], reply["user_id"]
    with get_db_session() as session:
        actor_roles(session, owner, tenant)
        resolve_source(session, source, owner, tenant, [], lock=True)
        epoch = admitted_epoch(session, source, owner, tenant)
        if not request and (reply["epoch"] is None or epoch != reply["epoch"]):
            conflict("epoch_changed")
        t = EvolutionTask
        existing = session.scalars(db.active(t, tenant).where(
            t.kind == "online", t.created_by == owner, t.conversation_id == source["conversation_id"],
            t.assistant_message_id == source["assistant_message_id"],
        ).order_by(t.task_id.desc()))
        queued = None
        for task in existing:
            prior = task.snapshot
            if request and prior.get("request_id") == request["request_id"]:
                if prior["source"] != source or any(prior.get(k) != v for k, v in request.items()):
                    conflict("online_request_changed")
                return task.task_id, task.trigger, False
            if task.source_epoch != epoch or epoch is None:
                continue
            if not request:
                if prior["source"] == source or (task.trigger == "auto" and task.status in ACTIVE
                        and prior["source"]["reply_revision"] == source["reply_revision"]):
                    return task.task_id, task.trigger, False
            elif prior["source"] == source and task.trigger == "auto" and task.status == "QUEUED":
                queued = task

        if queued:
            queued = session.scalar(db.active(t, tenant).where(
                t.task_id == queued.task_id, t.status == "QUEUED", t.trigger == "auto"
            ).with_for_update(skip_locked=True).execution_options(populate_existing=True))
            if queued is not None:
                db.touch(queued, owner, trigger="manual", objective=request["objective"],
                         snapshot={**queued.snapshot, **request})
                return queued.task_id, "manual", False
        trigger = "manual" if request else "auto"
        task = db.create(
            session, t, owner, tenant, kind="online", trigger=trigger, status="QUEUED", objective=(request or {}).get("objective"),
            title=reply["agent_name"][:100], agent_id=reply["agent_id"], base_version=reply["agent_version_no"],
            conversation_id=source["conversation_id"], assistant_message_id=source["assistant_message_id"],
            source_run_id=reply["run_id"], source_epoch=epoch, max_rounds=1, batch_size=1,
            snapshot={"source": source, "agent_name": reply["agent_name"], "core": reply["core"],
                      "workbench_version": reply["workbench_version"], "owner_user_id": owner,
                      "requested_by": owner, "execution_ids": reply["executions"], **(request or {})},
        )
        return task.task_id, task.trigger, True


def request_once(source, request, user, tenant):
    reply = load_reply_trace(source, user, tenant, owner_only=True)
    task_id, _, fresh = _reserve(reply, request)
    if fresh:
        runner.dispatch(_run, task_id, user, tenant, reply)
    return {"task_id": task_id}


async def analyze_automatic(source: dict, user_id: str, tenant_id: str):
    try:
        reply = await run_blocking(
            "online-read-trace", load_reply_trace, source, user_id, tenant_id, automatic=True,
            lane="control-io", owner="management",
        )
        if not should_investigate(reply):
            return None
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
        if task.snapshot.get("request_id"):
            if task.created_by != reply["user_id"] or task.snapshot["source"] != reply["source"]:
                return False
            actor_roles(session, task.created_by, task.tenant_id)
            resolve_source(session, reply["source"], task.created_by, task.tenant_id, [])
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
        request = task.snapshot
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
            evidence.update(objective=request.get("objective"), action=request.get("action"))
            suggestion, delta, reason = await propose(evidence)
            if suggestion and suggestion["kind"] == "new_skill" and request.get("action") == "draft_skill":
                suggestion["include_script"] = request.get("include_script", False)
                delta = await new_draft(suggestion, user, tenant)
            if suggestion:
                suggestion.update(reply_revision=reply["source"]["reply_revision"], evidence_refs=[
                    {"trajectory_id": n["trajectory_id"], "span_id": n["span_id"], "name": n["name"]}
                    for n in reply["nodes"] if n["kind"] == "tool" or n.get("skill_id") or n.get("rejection")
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
            if not draft and evidence.get("diagnosis"):
                report = evidence["diagnosis"]
                decision.update(model_calls=report["model_calls"], findings=report["findings"], missing=report["missing"])
            status = "NO_IMPROVEMENT"
            if suggestion:
                status = "WAITING_CONFIRMATION" if suggestion["kind"] == "new_skill" else "COMPLETED"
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


def retry_source(session, task, user, tenant):
    source = task.snapshot["source"]
    current = admitted_feedback(session, source, user, tenant)
    if not current:
        # Distinguish a changed/deleted reply from an invalid consent epoch.
        from infrastructure.rdb.conversation_record import ConversationRecord

        conversation = session.get(ConversationRecord, source["conversation_id"])
        if (not conversation or not conversation.online_evolution_enabled
                or conversation.online_evolution_epoch != task.source_epoch):
            conflict("epoch_changed")
        resolve_source(session, source, user, tenant, [])
        conflict("source_changed")
    if current["epoch"] != task.source_epoch:
        conflict("epoch_changed")
    return current["source"]


async def handle(task_id: int, action: str, user: str, tenant: str, *, include_script=False) -> None:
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
        if confirmation:
            if automatic or snapshot.get("request_id"):
                resolve_source(session, snapshot["source"], user, tenant, [])
            if action == "draft":
                task.suggestion = {**task.suggestion, "include_script": include_script}
        else:
            options = {"owner_only": True} if snapshot.get("request_id") else {"automatic": automatic}
            source = retry_source(session, task, user, tenant) if automatic else snapshot["source"]
            reply = load_reply_trace(source, snapshot["requested_by"], tenant, **options)
            if automatic:
                task.snapshot = {**snapshot, "source": source}
        db.touch(task, user, status="QUEUED", stop_reason=None)
    runner.dispatch(_run, task_id, user, tenant, None if confirmation else reply)
