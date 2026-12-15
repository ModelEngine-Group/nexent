# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Persistence for human-facing tool display text (isolated from model-facing text).

Tenant-level rows are keyed by ``tool_id`` (MCP manual edits and protocol titles);
global seed rows are keyed by ``tool_name`` (built-in local tools). Active-row
uniqueness per ``(tool_id, locale)`` is enforced with a transaction-level advisory
lock because repository policy forbids non-primary unique constraints.
"""

import logging
from typing import Dict, List, Optional, Sequence

from sqlalchemy import func, insert, select, text, update

from infrastructure.rdb.client import get_db_session
from management.db.models import ToolDisplayText


logger = logging.getLogger(__name__)

SUPPORTED_LOCALES = ("zh", "en")


def _ensure_single_key(tool_id: Optional[int], tool_name: Optional[str]) -> None:
    """Exactly one of tool_id / tool_name must be non-null for a display text row."""
    if (tool_id is None) == (tool_name is None):
        raise ValueError("Exactly one of tool_id / tool_name must be non-null")


def _lock_tool_locale(session, tool_id: int, locale: str) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"tool_display_text:{tool_id}:{locale}"},
    )


def _active_row(session, tool_id: int, locale: str):
    stmt = select(ToolDisplayText).where(
        ToolDisplayText.tool_id == tool_id,
        ToolDisplayText.locale == locale,
        ToolDisplayText.delete_flag == "N",
    )
    return session.execute(stmt).scalars().first()


def upsert_manual_display_text(
    *,
    tool_id: int,
    locale: str,
    display_name: Optional[str],
    display_description: Optional[str],
    user_id: str,
) -> Dict:
    """Write a tenant-level manual display text row, keeping one active row per key.

    Null field values clear that field. The advisory lock serializes concurrent
    writers so the check-then-write cannot produce two active rows.
    """
    _ensure_single_key(tool_id, None)
    with get_db_session() as session:
        _lock_tool_locale(session, tool_id, locale)
        row = _active_row(session, tool_id, locale)
        if row is not None:
            stmt = (
                update(ToolDisplayText)
                .where(ToolDisplayText.tool_display_text_id == row.tool_display_text_id)
                .values(
                    display_name=display_name,
                    display_description=display_description,
                    text_source="manual",
                    updated_by=user_id,
                    update_time=func.now(),
                )
            )
            session.execute(stmt)
            row_id = row.tool_display_text_id
        else:
            stmt = insert(ToolDisplayText).values(
                tool_id=tool_id,
                tool_name=None,
                locale=locale,
                display_name=display_name,
                display_description=display_description,
                text_source="manual",
                created_by=user_id,
                updated_by=user_id,
            )
            row_id = session.execute(stmt).inserted_primary_key[0]
        refreshed = session.execute(
            select(ToolDisplayText).where(
                ToolDisplayText.tool_display_text_id == row_id
            )
        ).scalars().first()
        return _row_to_dict(refreshed)


def upsert_protocol_display_name(*, tool_id: int, display_name: str, user_id: str) -> None:
    """Store a captured MCP protocol title as the default display name.

    The title is written for every supported locale unless a manual row already
    exists for that locale; manual text is never overwritten. Seed rows are global
    (local tools) and never collide with MCP protocol rows.
    """
    _ensure_single_key(tool_id, None)
    with get_db_session() as session:
        for locale in SUPPORTED_LOCALES:
            _lock_tool_locale(session, tool_id, locale)
            row = _active_row(session, tool_id, locale)
            if row is not None and row.text_source == "manual":
                continue
            if row is not None:
                session.execute(
                    update(ToolDisplayText)
                    .where(ToolDisplayText.tool_display_text_id == row.tool_display_text_id)
                    .values(
                        display_name=display_name,
                        text_source="protocol",
                        updated_by=user_id,
                        update_time=func.now(),
                    )
                )
            else:
                session.execute(
                    insert(ToolDisplayText).values(
                        tool_id=tool_id,
                        tool_name=None,
                        locale=locale,
                        display_name=display_name,
                        display_description=None,
                        text_source="protocol",
                        created_by=user_id,
                        updated_by=user_id,
                    )
                )


def query_display_text_by_tool_ids(tool_ids: Sequence[int]) -> List[Dict]:
    """Batch-read active tenant-level display rows for the given tool ids."""
    if not tool_ids:
        return []
    with get_db_session() as session:
        stmt = select(ToolDisplayText).where(
            ToolDisplayText.tool_id.in_(list(tool_ids)),
            ToolDisplayText.delete_flag == "N",
        )
        return [_row_to_dict(row) for row in session.execute(stmt).scalars().all()]


def query_seed_display_text_by_names(tool_names: Sequence[str]) -> List[Dict]:
    """Batch-read active global seed rows for the given built-in tool names."""
    if not tool_names:
        return []
    with get_db_session() as session:
        stmt = select(ToolDisplayText).where(
            ToolDisplayText.tool_name.in_(list(tool_names)),
            ToolDisplayText.tool_id.is_(None),
            ToolDisplayText.text_source == "seed",
            ToolDisplayText.delete_flag == "N",
        )
        return [_row_to_dict(row) for row in session.execute(stmt).scalars().all()]


def _row_to_dict(row) -> Dict:
    return {
        "tool_display_text_id": row.tool_display_text_id,
        "tool_id": row.tool_id,
        "tool_name": row.tool_name,
        "locale": row.locale,
        "display_name": row.display_name,
        "display_description": row.display_description,
        "text_source": row.text_source,
        "created_by": row.created_by,
        "updated_by": row.updated_by,
        "delete_flag": row.delete_flag,
    }
