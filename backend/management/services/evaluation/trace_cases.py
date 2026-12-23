# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Preview authorized reply sources and save only reviewed case inputs and references."""

from collections import Counter, defaultdict
from datetime import datetime, timezone

from contracts.constants import environment
from contracts.constants.constants import MAX_CASES_PER_SET, MAX_EVALUATION_SETS
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from contracts.reply_trace import TraceExecutionSource, TraceImport, TracePreview
from contracts.access.roles import has_any_role
from web.server.agent_attachments import _build_internal_s3_url, validate_attachment_references
from infrastructure.rdb.client import bound_ambient_session, get_db_session
from management.db.conversation.trace_source import actor_roles, resolve_execution, resolve_source
from management.db.evaluation.trace_cases import insert_reviewed, previous_turns, target_cases
from management.services.conversation.reply_trace import read_segments
from management.services.evaluation.sets import (
    MAX_TURNS_PER_SESSION, _check_set_not_in_use, count_evaluation_sets_impl, create_empty_evaluation_set,
)


def _permissions(session, user_id, tenant_id, *, write=False):
    roles = actor_roles(session, user_id, tenant_id)
    if not environment.TRAJECTORY_READ_ENABLED or not has_any_role(roles, {"SU", "OPS"}):
        raise AppException(ErrorCode.COMMON_FORBIDDEN, "Trajectory access required")
    if write and not has_any_role(roles, {"DEV", "ADMIN", "SU"}):
        raise AppException(ErrorCode.COMMON_FORBIDDEN, "Evaluation editing access required")
    return roles


def _key(source):
    # Tenant and set are implicit in target_cases. A new opinion is not a new reply.
    return source["conversation_id"], source["assistant_message_id"], source["reply_revision"]


def _index(rows):
    existing, turns = set(), defaultdict(int)
    for ref, session_id, turn_order in rows:
        if ref:
            existing.add(_key(ref))
        if session_id:
            turns[session_id] = max(turns[session_id], turn_order)
    return existing, turns


def _input(reply, user_id, tenant_id, requested=None):
    query = (reply["question"] or "").strip()
    refs = list(dict.fromkeys(_build_internal_s3_url(file) for file in reply["minio_files"] or []))
    if not query or requested and (requested.query != query or not set(requested.attachment_refs) <= set(refs)):
        raise AppException(ErrorCode.AGENT_EVOLUTION_INVALID, "Invalid trace input", {"reason": "input_mismatch"})
    selected = refs if requested is None else requested.attachment_refs
    if selected:
        try:
            validate_attachment_references(selected, user_id, tenant_id)
        except (PermissionError, ValueError) as exc:
            raise AppException(ErrorCode.COMMON_FORBIDDEN, "Attachment unavailable",
                               {"reason": "attachment_unavailable"}) from exc
    inputs = {"query": query, "attachment_refs": selected}
    if requested and requested.context.strip():
        inputs["context"] = requested.context.strip()
    return inputs


def _task_context(session, reply, inputs):
    turns = previous_turns(session, reply)
    if not turns:
        return []
    lines = [f"User: {q or ''}\nAssistant: {a or ''}" for q, a in reversed(turns[:10])]
    context = "\n\n".join(lines)
    inputs["context"] = context[-12000:]
    return ["context_truncated"] if len(turns) > 10 or len(context) > 12000 else []


def _execution_draft(session, source, tenant_id):
    execution = resolve_execution(session, source, tenant_id)
    nodes = read_segments(execution, include_nodes=True)
    root = next((node for node in nodes if node.get("root")), {})
    query = root.get("input")
    query = query.strip() if isinstance(query, str) else ""
    return {
        "source": source, "inputs": {"query": query, "attachment_refs": []},
        "label": {"answer": ""}, "missing": [] if query else ["query"],
        "answer": root.get("output") if isinstance(root.get("output"), str) else None,
        "agent_id": execution["agent_id"], "agent_version_no": execution["agent_version_no"],
        "execution_ids": execution["executions"], "execution_count": 1,
    }


def preview_cases(request: TracePreview, user_id: str, tenant_id: str) -> dict:
    drafts, missing, seen = [], [], set()
    with get_db_session() as session:
        roles = _permissions(session, user_id, tenant_id)
        rows = target_cases(session, tenant_id, request.evaluation_set_id)[1] if request.evaluation_set_id else []
        existing, turns = _index(rows)
        for item in request.sources:
            source = item.model_dump(mode="json")
            single = isinstance(item, TraceExecutionSource)
            key = (source["conversation_id"], source["trajectory_id"]) if single else _key(source)
            if key in seen:
                continue
            try:
                if single:
                    drafts.append(_execution_draft(session, source, tenant_id))
                    seen.add(key)
                    continue
                reply = resolve_source(session, source, user_id, tenant_id, roles)
                read_segments(reply, include_nodes=False)
                inputs = _input(reply, user_id, tenant_id)
            except AppException as exc:
                missing.append({"source": source, "reason": exc.details.get("reason", "trace_unavailable")})
                continue
            seen.add(key)
            drafts.append({
                "source": source, "duplicate": key in existing, "inputs": inputs, "label": {"answer": ""},
                "answer": reply["answer"], "opinion_flag": reply["opinion_flag"], "comment": reply["comment"],
                "agent_id": reply["agent_id"], "agent_version_no": reply["agent_version_no"],
                "execution_ids": reply["executions"], "execution_count": len(reply["executions"]),
                "message_index": reply["message_index"],
                **({"missing": _task_context(session, reply, inputs)} if request.purpose == "task" else {}),
            })
    replies = [draft for draft in drafts if "message_index" in draft]
    counts = Counter(d["source"]["conversation_id"] for d in replies)
    for draft in sorted(replies, key=lambda d: d["message_index"]):
        cid = draft["source"]["conversation_id"]
        sid = f"trace-{cid}"
        if not draft["duplicate"] and (counts[cid] > 1 or sid in turns):
            turns[sid] += 1
            draft.update(session_id=sid, turn_order=turns[sid])
    return {"drafts": drafts, "missing": missing}


def _reviewed(item, reply, user_id, inputs):
    return {
        "inputs": inputs, "label": item.label.model_dump(),
        "session_id": item.session_id, "turn_order": item.turn_order or 0,
        "source_ref": {
            **reply["source"], "tenant_id": reply["tenant_id"], "agent_id": reply["agent_id"],
            "agent_version_no": reply["agent_version_no"], "execution_ids": reply["executions"],
            "opinion_flag": reply["opinion_flag"], "reviewed_by": user_id,
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
        },
    }


def import_cases(request: TraceImport, user_id: str, tenant_id: str) -> dict:
    cases, skipped = [], []
    with get_db_session() as session, bound_ambient_session(session):
        roles = _permissions(session, user_id, tenant_id, write=True)
        set_id = request.evaluation_set_id
        if not set_id:
            if count_evaluation_sets_impl(tenant_id) >= MAX_EVALUATION_SETS:
                raise AppException(ErrorCode.COMMON_RATE_LIMIT_EXCEEDED, "Evaluation set limit reached")
            meta = create_empty_evaluation_set(
                tenant_id=tenant_id, name=request.new_set_name, description=None, source_filename=None,
                created_by=user_id,
            )
            set_id = meta["evaluation_set_id"]
        target, rows = target_cases(session, tenant_id, set_id, lock=True)
        existing, turns = _index(rows)
        for item in sorted(request.cases, key=lambda c: c.turn_order or 0):
            source = item.source.model_dump()
            reply = resolve_source(session, source, user_id, tenant_id, roles, lock=True)
            read_segments(reply, include_nodes=False)
            inputs = _input(reply, user_id, tenant_id, item.inputs)
            key = _key(source)
            if key in existing:
                skipped.append(source)
                continue
            if item.session_id:
                turns[item.session_id] += 1
                if item.turn_order != turns[item.session_id] or item.turn_order > MAX_TURNS_PER_SESSION:
                    raise AppException(ErrorCode.AGENT_EVALUATION_TURN_ORDER_MISMATCH, "Invalid session turn order",
                                       {"session_id": item.session_id, "expected": turns[item.session_id],
                                        "actual": item.turn_order})
            existing.add(key)
            cases.append(_reviewed(item, reply, user_id, inputs))
        if len(cases) + len(rows) > MAX_CASES_PER_SET:
            raise AppException(ErrorCode.AGENT_EVOLUTION_INVALID, "Evaluation case limit reached")
        added = []
        if cases:
            _check_set_not_in_use(set_id, tenant_id)
            added = insert_reviewed(session, target, cases, len(rows), user_id)
        return {"evaluation_set_id": set_id, "added_case_ids": added, "skipped_sources": skipped}
