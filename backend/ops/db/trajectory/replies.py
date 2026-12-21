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
    AND b.turn_no > 0
"""
SEGMENT_JSON = """
    jsonb_build_object('trajectory_id', b.trajectory_id, 'turn_no', b.turn_no,
                       'agent_id', CAST(b.agent_id AS text), 'agent_version_no', b.agent_version_no,
                       'status', b.status, 'started_at', b.started_at,
                       'models', b.models, 'duration_ms', b.duration_ms, 'total_tokens', b.total_tokens)
"""
REPLY_FILTERS = {
    "opinion": "coalesce(m.opinion_flag,'none') = :opinion",
    "has_comment": "(nullif(btrim(m.opinion_comment), '') IS NOT NULL) = :has_comment",
    "reply_started_from": "e.started_at >= CAST(:reply_started_from AS timestamptz)",
    "reply_started_to": "e.started_at <= CAST(:reply_started_to AS timestamptz)",
}


def reply_projection(filters, params, conversation_scope):
    """Match one physical execution, count logical replies and hydrate only the requested page."""
    message_filters = []
    for key, expression in REPLY_FILTERS.items():
        if filters.get(key) is not None:
            message_filters.append(expression)
            params[key] = filters[key]
    segment_filters = []
    for key, column in (("agent_id", "agent_id"), ("agent_version_no", "agent_version_no"), ("reply_status", "status")):
        if filters.get(key) is not None:
            segment_filters.append(f"b.{column} = :{key}")
            params[key] = int(filters[key]) if key == "agent_id" else filters[key]
    match = " AND ".join(segment_filters) or "TRUE"
    conditions = " AND ".join(message_filters) or "TRUE"
    versions = "ARRAY[]::integer[]"
    if filters.get("agent_id"):
        owner = "AND s.user_id=:target_user_id" if filters.get("target_user_id") else ""
        versions = f"""ARRAY(
            SELECT DISTINCT b.agent_version_no
            FROM ({conversation_scope}) s JOIN nexent.trajectory_execution_t b
              ON b.conversation_id=s.conversation_id AND b.created_by=s.user_id
            WHERE b.delete_flag='N' AND b.turn_no>0 AND b.agent_id=:agent_id
              AND b.agent_version_no >= 0 {owner} ORDER BY b.agent_version_no DESC
        )"""
    independent = "FALSE" if message_filters else match
    legacy_fields = legacy_join = legacy_preview = preview_join = ""
    if filters.get("include_legacy_feedback"):
        legacy_fields = ", m.message_id AS answer_id, q.message_id AS question_id"
        # Keep execution identity and read the current vote; attested IDs are not AgentOS runs.
        legacy_join = """
            LEFT JOIN nexent.conversation_message_t q
              ON b.source_run_id IS NULL AND b.legacy_tenant_id=s.tenant_id
             AND b.status IN ('success','error','partial','cancelled')
             AND q.message_id=b.legacy_user_message_id AND q.conversation_id=b.conversation_id
             AND q.created_by=b.created_by AND q.message_role='user' AND q.delete_flag='N'
             AND q.message_source='CHAT' AND q.status='completed'
            LEFT JOIN nexent.conversation_message_t m
              ON m.message_id=b.legacy_assistant_message_id AND m.conversation_id=q.conversation_id
             AND m.created_by=q.created_by AND m.message_role='assistant' AND m.delete_flag='N'
             AND m.message_source='CHAT' AND m.status='completed' AND m.reply_revision=1
             AND m.source_run_id IS NULL AND m.source_user_message_id IS NULL
             AND m.message_index=q.message_index+1
             AND NOT EXISTS (
                 SELECT 1 FROM nexent.conversation_message_t sibling
                 WHERE sibling.conversation_id=q.conversation_id AND sibling.message_role IN ('user','assistant')
                   AND sibling.message_index IN (q.message_index, m.message_index)
                   AND sibling.message_id NOT IN (q.message_id, m.message_id)
             )
        """
        if message_filters:
            predicates = conditions.replace("e.started_at", "b.started_at")
            independent = f"({match}) AND m.message_id IS NOT NULL AND ({predicates})"
        preview_join = """
            LEFT JOIN nexent.conversation_message_t m ON m.message_id=i.answer_id
            LEFT JOIN nexent.conversation_message_t q ON q.message_id=i.question_id
        """
        legacy_preview = """
            || CASE WHEN i.answer_id IS NULL THEN '{}'::jsonb ELSE jsonb_build_object(
                'feedback', jsonb_build_object(
                    'question_preview', left(q.message_content, 240), 'answer_preview', left(m.message_content, 240),
                    'opinion_flag', m.opinion_flag, 'comment_preview', left(m.opinion_comment, 240),
                    'has_comment', nullif(btrim(m.opinion_comment), '') IS NOT NULL
                )
            ) END
        """
    cte = f"""
        replies AS MATERIALIZED (
            SELECT s.conversation_id, m.message_id, e.started_at
            FROM scope s {REPLY_MESSAGES}
            CROSS JOIN LATERAL (
                SELECT min(b.started_at) AS started_at, bool_or({match}) AS matched
                FROM nexent.trajectory_execution_t b WHERE {SEGMENTS}
            ) e
            WHERE e.matched AND {conditions}
        ),
        independent AS MATERIALIZED (
            SELECT s.conversation_id, b.trajectory_id, b.turn_no{legacy_fields}
            FROM scope s JOIN nexent.trajectory_execution_t b
              ON b.conversation_id=s.conversation_id AND b.created_by=s.user_id
            {legacy_join}
            WHERE b.delete_flag='N' AND b.turn_no>0 AND ({independent})
              AND NOT EXISTS (
                SELECT 1 FROM nexent.conversation_message_t m
                WHERE m.conversation_id=s.conversation_id AND m.created_by=s.user_id
                  AND m.message_role='assistant' AND m.source_run_id=b.source_run_id
              )
        ),
    """
    restriction = ""
    if message_filters or filters.get("agent_version_no") is not None or filters.get("reply_status"):
        restriction = """WHERE v.conversation_id IN (
            SELECT conversation_id FROM replies UNION ALL SELECT conversation_id FROM independent
        )"""
    fields = f""",
        (SELECT jsonb_agg(jsonb_build_object(
             'source', jsonb_build_object('conversation_id', r.conversation_id, 'assistant_message_id', m.message_id,
                 'reply_revision', m.reply_revision, 'feedback_revision', m.feedback_revision),
             'root_agent_id', e.segments->0->>'agent_id', 'agent_version_no', e.segments->0->'agent_version_no',
             'started_at', r.started_at, 'execution_count', jsonb_array_length(e.segments), 'segments', e.segments,
             'question_preview', left(q.message_content, 240), 'answer_preview', left(m.message_content, 240),
             'opinion_flag', m.opinion_flag, 'comment_preview', left(m.opinion_comment, 240),
             'has_comment', nullif(btrim(m.opinion_comment), '') IS NOT NULL
         ) ORDER BY r.started_at, r.message_id)
         FROM replies r JOIN nexent.conversation_message_t m ON m.message_id=r.message_id
         JOIN nexent.conversation_message_t q ON q.message_id=m.source_user_message_id
         CROSS JOIN LATERAL (
             SELECT jsonb_agg({SEGMENT_JSON} ORDER BY b.turn_no, b.trajectory_id) AS segments
             FROM nexent.trajectory_execution_t b WHERE {SEGMENTS}
         ) e WHERE r.conversation_id=p.conversation_id) AS matched_replies,
        (SELECT jsonb_agg({SEGMENT_JSON}{legacy_preview} ORDER BY b.turn_no, b.trajectory_id)
         FROM independent i JOIN nexent.trajectory_execution_t b USING (trajectory_id)
         {preview_join}
         WHERE i.conversation_id=p.conversation_id) AS independent_executions,
        (SELECT count(*) FROM replies r JOIN candidates v USING (conversation_id)) AS total_replies,
        (SELECT count(*) FROM independent i JOIN candidates v USING (conversation_id)) AS total_independent,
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
