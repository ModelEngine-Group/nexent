# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read ungranted personal knowledge bases eligible for managed user cleanup."""

from sqlalchemy import text

from infrastructure.rdb.client import get_db_session

_ES = """
    SELECT 'kb' AS resource_type, index_name AS resource_id, created_by AS owner_id, to_jsonb(kb) AS record
    FROM nexent.knowledge_record_t AS kb
    WHERE tenant_id = :tenant_id AND created_by = ANY(:user_ids) AND delete_flag = 'N'
"""
_AIDP = """
    SELECT 'aidp_kb' AS resource_type, kb_id AS resource_id, owner_user_id AS owner_id, to_jsonb(kb) AS record
    FROM nexent.aidp_kb_permission_t AS kb
    WHERE tenant_id = :tenant_id AND owner_user_id = ANY(:user_ids) AND delete_flag = 'N'
"""


def list_personal_knowledge_bases(tenant_id: str, user_ids: list[str], *, use_aidp: bool) -> list[dict]:
    source = _AIDP if use_aidp else _ES
    # Legacy writers can still add group access after the one-time backfill.
    # Do not delete a knowledge base shared through either representation.
    query = text(f"""
        SELECT personal.resource_type, personal.resource_id, personal.owner_id,
            MAX(COALESCE(
                NULLIF(personal.record->>'knowledge_name', ''),
                NULLIF(personal.record->>'kds_name', '')
            )) AS name
        FROM ({source}) AS personal
        WHERE (
            UPPER(COALESCE(personal.record->>'ingroup_permission', 'READ_ONLY')) = 'PRIVATE'
            OR regexp_replace(COALESCE(personal.record->>'group_ids', ''), '[[:space:]\\[\\]]', '', 'g') = ''
        )
        AND NOT EXISTS (
            SELECT 1 FROM nexent.resource_grant_t AS grant_record
            WHERE grant_record.tenant_id = :tenant_id
                AND grant_record.resource_type = personal.resource_type
                AND grant_record.resource_id = personal.resource_id
                AND grant_record.delete_flag = 'N'
        )
        GROUP BY personal.resource_type, personal.resource_id, personal.owner_id
        ORDER BY personal.resource_type, personal.resource_id, personal.owner_id
    """)
    with get_db_session() as session:
        return [dict(row) for row in session.execute(query, {"tenant_id": tenant_id, "user_ids": user_ids}).mappings()]
