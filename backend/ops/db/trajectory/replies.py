# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Optional reply projection on the existing, authorized conversation page."""

from sqlalchemy import select

from infrastructure.rdb.conversation_record import ConversationMessage
from infrastructure.rdb.trajectory.models import TrajectoryExecution
from ops.db.trajectory.catalog import _session

# The admission-supplied run identifies the reply even when a question is retried.
# Exclude copied, deleted and non-business messages rather than matching by index.
REPLY_MESSAGES = """
    JOIN nexent.conversation_message_t m
      ON m.conversation_id=s.conversation_id AND m.created_by=s.user_id
     AND m.delete_flag='N' AND m.message_role='assistant' AND m.status='completed'
     AND m.message_source='CHAT' AND m.source_run_id IS NOT NULL
    JOIN nexent.conversation_message_t q
      ON q.message_id=m.source_user_message_id AND q.conversation_id=m.conversation_id
     AND q.created_by=s.user_id AND q.delete_flag='N' AND q.message_role='user'
"""
SEGMENTS = """
    b.conversation_id=m.conversation_id AND b.source_run_id=m.source_run_id
    AND b.created_by=m.created_by AND b.delete_flag='N'
    AND b.status IN ('success','error','cancelled','partial')
"""
REPLY_FILTERS = {
    "agent_version_no": "e.version_no = :agent_version_no",
    "opinion": "coalesce(m.opinion_flag,'none') = :opinion",
    "has_comment": "(nullif(btrim(m.opinion_comment), '') IS NOT NULL) = :has_comment",
    "reply_started_from": "e.started_at >= CAST(:reply_started_from AS timestamptz)",
    "reply_started_to": "e.started_at <= CAST(:reply_started_to AS timestamptz)",
}


def reply_projection(filters, params, conversation_scope):
    predicates = []
    for key, expression in REPLY_FILTERS.items():
        if filters.get(key) is not None:
            predicates.append(expression)
            params[key] = filters[key]
    limit_conversations = bool(predicates)
    versions = "ARRAY[]::integer[]"
    if filters.get("agent_id"):
        predicates.append("e.agent_id = :agent_id")
        owner = "AND s.user_id=:target_user_id" if filters.get("target_user_id") else ""
        # Options reflect the actor and agent only, regardless of search and page.
        versions = f"""ARRAY(
            SELECT DISTINCT b.agent_version_no
            FROM ({conversation_scope}) s {REPLY_MESSAGES}
            JOIN nexent.trajectory_execution_t b ON {SEGMENTS}
            WHERE b.agent_id=:agent_id AND b.agent_version_no >= 0 {owner}
            ORDER BY b.agent_version_no DESC
        )"""
    conditions = " AND ".join(predicates) or "TRUE"
    # One row per logical reply. Filter before grouping conversations and paging.
    cte = f"""
        replies AS MATERIALIZED (
            SELECT s.conversation_id, s.tenant_id, m.message_id, e.started_at,
                   jsonb_build_object(
                       'source', jsonb_build_object(
                           'conversation_id', s.conversation_id, 'assistant_message_id', m.message_id,
                           'reply_revision', m.reply_revision, 'feedback_revision', m.feedback_revision),
                       'root_agent_id', CAST(e.agent_id AS text), 'agent_version_no', e.version_no,
                       'started_at', e.started_at, 'execution_count', e.execution_count,
                       'question_preview', left(q.message_content, 240), 'answer_preview', left(m.message_content, 240),
                       'opinion_flag', m.opinion_flag, 'comment_preview', left(m.opinion_comment, 240),
                       'has_comment', nullif(btrim(m.opinion_comment), '') IS NOT NULL
                   ) AS reply
            FROM scope s {REPLY_MESSAGES}
            CROSS JOIN LATERAL (
                SELECT (array_agg(b.agent_id ORDER BY b.turn_no))[1] AS agent_id,
                       (array_agg(b.agent_version_no ORDER BY b.turn_no))[1] AS version_no,
                       min(b.started_at) AS started_at, count(*) AS execution_count
                FROM nexent.trajectory_execution_t b WHERE {SEGMENTS}
            ) e
            WHERE e.execution_count > 0 AND {conditions}
        ),
    """
    restriction = (" WHERE EXISTS (SELECT 1 FROM replies r WHERE r.conversation_id=v.conversation_id)"
                   if limit_conversations else "")
    fields = f""",
        (SELECT jsonb_agg(r.reply ORDER BY r.started_at, r.message_id)
           FROM replies r WHERE r.conversation_id=p.conversation_id) AS matched_replies,
        (SELECT count(*) FROM replies r JOIN candidates v USING (conversation_id)) AS total_replies,
        {versions} AS agent_version_options
    """
    return cte, restriction, fields


def execution_sources(conversation_id, owner, trajectory_ids):
    """Map only authenticated execution IDs to current, completed replies."""
    if not trajectory_ids:
        return {}
    e, m = TrajectoryExecution, ConversationMessage
    stmt = select(e.trajectory_id, m.message_id, m.reply_revision, m.feedback_revision).join(
        m, (m.source_run_id == e.source_run_id) & (m.conversation_id == e.conversation_id),
    ).where(
        e.conversation_id == int(conversation_id), e.trajectory_id.in_(trajectory_ids),
        e.created_by == owner, e.delete_flag == "N", m.created_by == owner, m.delete_flag == "N",
        m.status == "completed", m.message_role == "assistant", m.message_source == "CHAT",
        m.source_user_message_id.is_not(None),
    )
    with _session() as session:
        return {str(row.trajectory_id): {
            "conversation_id": int(conversation_id), "assistant_message_id": row.message_id,
            "reply_revision": row.reply_revision, "feedback_revision": row.feedback_revision,
        } for row in session.execute(stmt)}
