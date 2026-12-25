# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Search authorized, published metadata only. No archive access or model calls."""

from dataclasses import dataclass
from datetime import UTC, datetime

from contracts.errors.trajectory import QueryError
from sqlalchemy import and_, func, or_, select, text, true
from sqlalchemy.orm import aliased

from infrastructure.rdb.account_record import UserAccount, UserTenant
from infrastructure.rdb.conversation_record import ConversationMessage as Message
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.trajectory.models import TrajectoryExecution as Run
from infrastructure.rdb.trajectory.models import TrajectoryStep as Step
from infrastructure.rdb.trajectory.models import TrajectoryStepReplica as Replica
from infrastructure.rdb.trajectory.repository import (
    READABLE_STATUSES,
    STEP_INDEX_VERSION,
)

from .catalog import _session


@dataclass(frozen=True)
class SearchCandidates:
    target: str
    before: datetime
    ids: tuple[str, ...]


def database_time():
    """Use the acknowledgement clock and release the connection before remote I/O."""
    with _session() as session:
        return session.scalar(select(func.clock_timestamp()))


def _candidate_scope(tenant, candidates):
    # A negative external answer is valid only for the exact local revision that was
    # acknowledged before this search. Include new, queued and interrupted writes locally.
    delivered = (
        select(Replica.replica_id)
        .join(Run, Run.trajectory_id == Replica.trajectory_id)
        .where(
            Replica.target_id == candidates.target,
            Replica.tenant_id == tenant,
            Replica.trajectory_id == Step.trajectory_id,
            Replica.source_indexed_at == Run.indexed_at,
            Replica.confirmed_at < candidates.before,
        )
        .correlate(Step)
        .exists()
    )
    return or_(Step.trajectory_id.in_(candidates.ids), ~delivered)


def _visible(tenant):
    # Ownership is checked against today's membership, not just the stored tenant label.
    return (
        select(ConversationRecord.conversation_id)
        .join(UserAccount, UserAccount.user_id == ConversationRecord.created_by)
        .join(UserTenant, UserTenant.user_id == ConversationRecord.created_by)
        .where(
            ConversationRecord.conversation_id == Run.conversation_id,
            ConversationRecord.created_by == Run.created_by,
            ConversationRecord.delete_flag == "N",
            UserAccount.delete_flag == "N",
            UserTenant.delete_flag == "N",
            UserTenant.tenant_id == tenant,
        )
        .correlate(Run)
        .exists()
    )


def _ready(cutoff):
    return and_(
        Run.step_index_state == "ready",
        Run.index_version == STEP_INDEX_VERSION,
        Run.indexed_at <= cutoff,
        Run.status.in_(READABLE_STATUSES),
        Run.capture_status.in_(("ready", "incomplete")),
        Run.publication_no.is_not(None),
        Run.confirmed_sha256.is_not(None),
    )


def _conditions(tenant, query):
    clauses = [
        Step.tenant_id == tenant,
        Step.delete_flag == "N",
        Step.agent_id == int(query.agent_id),
        Step.tool_name == query.tool_name,
        Step.started_at >= query.started_from,
        Step.started_at < query.started_to,
    ]
    if query.agent_version_no is not None:
        clauses.append(Step.agent_version_no == query.agent_version_no)
    if query.behavior == "rejected":
        clauses.append(Step.step_status == "rejected")
    elif query.behavior == "failed":
        clauses.extend((Step.dispatched.is_(True), Step.step_status.in_(("error", "failed"))))
    elif query.behavior == "recovered":
        clauses.append(Step.recovered_by.is_not(None))
    elif query.behavior == "repeated":
        clauses.extend(
            (
                Step.dispatched.is_(True),
                Step.same_target.is_(True),
                Step.parameters_changed.is_(False),
                Step.result_changed.is_(False),
            )
        )
    return clauses


def _reply():
    question = aliased(Message)
    # Ambiguous replies, missing questions and independent calls never gain a reply identity.
    return (
        select(
            func.count().label("link_count"),
            func.min(Message.message_id).label("message_id"),
            func.min(Message.reply_revision).label("reply_revision"),
            func.min(Message.feedback_revision).label("feedback_revision"),
            func.min(Message.opinion_flag).label("opinion_flag"),
        )
        .select_from(Message)
        .join(
            question,
            and_(
                question.message_id == Message.source_user_message_id,
                question.conversation_id == Message.conversation_id,
                question.created_by == Message.created_by,
                question.message_role == "user",
                question.delete_flag == "N",
            ),
        )
        .where(
            Message.conversation_id == Run.conversation_id,
            Message.created_by == Run.created_by,
            Message.source_run_id == Run.source_run_id,
            Message.source_run_id.is_not(None),
            Message.source_run_id != "",
            Message.message_role == "assistant",
            Message.message_source == "CHAT",
            Message.status == "completed",
            Message.delete_flag == "N",
        )
        .correlate(Run)
        .lateral()
    )


def _sources(tenant, cutoff):
    """All values used to authorize, identify and version a search result."""
    sibling = aliased(Run)
    # Include non-matching siblings so a page of hits cannot select a whole reply by accident.
    segments = (
        select(func.count())
        .where(
            sibling.conversation_id == Run.conversation_id,
            sibling.created_by == Run.created_by,
            sibling.source_run_id == Run.source_run_id,
            sibling.delete_flag == "N",
            sibling.turn_no > 0,
        )
        .correlate(Run)
        .scalar_subquery()
    )
    reply = _reply()
    return (
        select(
            Run.trajectory_id,
            Run.conversation_id,
            Run.turn_no,
            Run.indexed_at,
            Run.created_by,
            Run.source_run_id,
            Run.agent_id,
            Run.agent_version_no,
            Run.status,
            Run.execution_status,
            Run.capture_status,
            Run.duration_ms,
            Run.total_tokens,
            Run.started_at,
            Run.publication_no,
            Run.confirmed_sha256,
            *reply.c,
            segments.label("segment_count"),
        )
        .select_from(Run)
        .join(reply, true())
        .where(
            Run.delete_flag == "N",
            Run.turn_no > 0,
            _visible(tenant),
            _ready(cutoff),
        )
    )


def _runs(tenant, clauses, cutoff, budget):
    hits = (
        select(
            Step.trajectory_id,
            func.max(Step.started_at).label("last_hit"),
            func.count().label("step_count"),
            func.count().filter(Step.dispatched).label("dispatch_count"),
        )
        .where(*clauses)
        .group_by(Step.trajectory_id)
        .subquery()
    )
    return (
        _sources(tenant, cutoff)
        .add_columns(
            hits.c.last_hit,
            hits.c.step_count,
            hits.c.dispatch_count,
        )
        .join(hits, Run.trajectory_id == hits.c.trajectory_id)
        .order_by(hits.c.last_hit.desc(), Run.trajectory_id.desc())
        .limit(budget + 1)
    )


def _revision(row):
    return (
        row.trajectory_id,
        row.conversation_id,
        row.created_by,
        row.source_run_id,
        row.publication_no,
        row.confirmed_sha256,
        row.indexed_at,
        row.status,
        row.capture_status,
        row.link_count,
        row.message_id,
        row.reply_revision,
        row.feedback_revision,
        row.segment_count,
    )


def check_sources(tenant, cutoff, revision):
    """Use a fresh transaction to catch revocation or edits during the detail query."""
    if not revision:
        return
    expected = {row[0]: row for row in revision}
    statement = _sources(tenant, cutoff).where(Run.trajectory_id.in_(expected.keys()))
    with _session() as session:
        current = {row.trajectory_id: _revision(row) for row in session.execute(statement)}
    if current != expected:
        raise QueryError("snapshot_reset", 409)


def _incomplete(tenant, query, cutoff):
    # A missing execution cannot be attributed to any particular tool or child Agent.
    window = (
        Run.delete_flag == "N",
        Run.turn_no > 0,
        _visible(tenant),
        Run.status != "expired",
        Run.step_index_state.is_distinct_from("revoking"),
        or_(Run.started_at.is_(None), Run.started_at < query.started_to),
        func.coalesce(Run.finished_at, Run.started_at, query.started_from) >= query.started_from,
    )
    pending = (
        select(Run.trajectory_id)
        .where(
            *window,
            or_(_ready(cutoff).is_not(True), Run.capture_status.is_distinct_from("ready")),
        )
        .exists()
    )
    # A published legacy node can lack the exact filter fields. Never substitute the root version.
    missing = [Step.started_at.is_(None), Step.agent_id.is_(None)]
    possible = [or_(Step.agent_id.is_(None), Step.agent_id == int(query.agent_id))]
    if query.agent_version_no is not None:
        missing.append(Step.agent_version_no.is_(None))
        possible.append(or_(Step.agent_version_no.is_(None), Step.agent_version_no == query.agent_version_no))
    uncertain = (
        select(Step.trajectory_id)
        .join(Run, Run.trajectory_id == Step.trajectory_id)
        .where(
            *window,
            _ready(cutoff),
            Step.delete_flag == "N",
            Step.tenant_id == tenant,
            Step.tool_name == query.tool_name,
            *possible,
            or_(*missing),
            or_(
                Step.started_at.is_(None),
                and_(Step.started_at >= query.started_from, Step.started_at < query.started_to),
            ),
        )
        .exists()
    )
    return select(or_(pending, uncertain))


def _iso(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z") if value else None


def _details(session, clauses, page, budget):
    groups = {r.trajectory_id: [] for r in page}
    if not page:
        return groups
    if sum(r.step_count for r in page) > budget:
        raise QueryError("query_budget_exceeded", 503)
    stmt = (
        select(
            Step.trajectory_id,
            Step.node_id,
            Step.trace_id,
            Step.span_id,
            Step.step_order,
            Step.agent_id,
            Step.agent_version_no,
            Step.tool_name,
            Step.node_kind,
            Step.step_status,
            Step.dispatched,
            Step.recovered_by,
            Step.same_target,
            Step.parameters_changed,
            Step.result_changed,
            Step.error_code,
            Step.duration_ms,
            Step.started_at,
            Step.evidence_complete,
        )
        .where(*clauses, Step.trajectory_id.in_(list(groups)))
        .order_by(Step.trajectory_id, Step.step_order, Step.node_id)
    )
    for row in session.execute(stmt).mappings():
        groups[row.trajectory_id].append(dict(row, started_at=_iso(row.started_at), agent_id=str(row.agent_id)))
    return groups


def _item(run, steps):
    reply_source = None
    if run.link_count == 1:
        reply_source = {
            "conversation_id": run.conversation_id,
            "assistant_message_id": run.message_id,
            "reply_revision": run.reply_revision,
            "feedback_revision": run.feedback_revision,
        }
    return {
        "conversation_id": run.conversation_id,
        "trajectory_id": run.trajectory_id,
        "turn_no": run.turn_no,
        "agent_id": str(run.agent_id) if run.agent_id is not None else None,
        "agent_version_no": run.agent_version_no,
        "status": run.status,
        "execution_status": run.execution_status,
        "capture_status": run.capture_status,
        "duration_ms": run.duration_ms,
        "total_tokens": run.total_tokens,
        "started_at": _iso(run.started_at),
        "last_hit": _iso(run.last_hit),
        "reply_source": reply_source,
        "opinion_flag": run.opinion_flag if reply_source else None,
        "reply_execution_count": run.segment_count if reply_source else 0,
        "steps": steps,
    }


def search_page(tenant, query, cutoff, offset, budget, *, candidates: SearchCandidates | None = None):
    """Page complete runs, using a bounded digest of the matched scope to detect changes."""
    clauses = _conditions(tenant, query)
    if candidates is not None:
        clauses.append(_candidate_scope(tenant, candidates))
    with _session() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        rows = session.execute(_runs(tenant, clauses, cutoff, budget)).all()
        if len(rows) > budget:
            raise QueryError("candidate_budget_exceeded", 503)
        page = rows[offset : offset + query.page_size]
        incomplete = session.scalar(_incomplete(tenant, query, cutoff))
        details = _details(session, clauses, page, budget)
    replies = {r.message_id for r in rows if r.link_count == 1}
    return {
        "revision": [_revision(row) for row in rows],
        "step_count": sum(r.step_count for r in rows),
        "dispatch_count": sum(r.dispatch_count for r in rows),
        "execution_count": len(rows),
        "reply_count": len(replies),
        "unlinked_execution_count": sum(r.link_count != 1 for r in rows),
        "coverage": "partial" if incomplete else "complete",
        "items": [_item(r, details[r.trajectory_id]) for r in page],
    }
