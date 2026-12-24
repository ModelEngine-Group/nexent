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

# Sentinel distinguishing "field not submitted" (leave unchanged) from an explicit
# null/whitespace clear. Only submitted fields are written and marked manual.
UNSET = object()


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
    display_name=UNSET,
    display_description=UNSET,
    user_id: str,
) -> Dict:
    """Write a tenant-level manual display text row, keeping one active row per key.

    Only submitted fields are written and marked ``manual``; ``UNSET`` fields keep
    their current value and source so a description-only edit never freezes a
    protocol-sourced name. A submitted null/whitespace value clears that field.
    The advisory lock serializes concurrent writers so the check-then-write cannot
    produce two active rows.
    """
    _ensure_single_key(tool_id, None)
    with get_db_session() as session:
        _lock_tool_locale(session, tool_id, locale)
        row = _active_row(session, tool_id, locale)
        values: Dict = {"updated_by": user_id, "update_time": func.now()}
        if display_name is not UNSET:
            values["display_name"] = display_name
            values["name_source"] = "manual"
        if display_description is not UNSET:
            values["display_description"] = display_description
            values["description_source"] = "manual"
        if row is not None:
            stmt = (
                update(ToolDisplayText)
                .where(ToolDisplayText.tool_display_text_id == row.tool_display_text_id)
                .values(**values)
            )
            session.execute(stmt)
            row_id = row.tool_display_text_id
        else:
            insert_values = dict(
                tool_id=tool_id,
                tool_name=None,
                locale=locale,
                created_by=user_id,
                display_name=None,
                display_description=None,
                name_source=None,
                description_source=None,
            )
            insert_values.update(values)
            stmt = insert(ToolDisplayText).values(**insert_values)
            row_id = session.execute(stmt).inserted_primary_key[0]
        refreshed = session.execute(
            select(ToolDisplayText).where(
                ToolDisplayText.tool_display_text_id == row_id
            )
        ).scalars().first()
        return _row_to_dict(refreshed)


def upsert_protocol_display_name(*, tool_id: int, display_name: str, user_id: str) -> None:
    """Store a captured MCP protocol title as the default display name.

    The title is written for every supported locale unless the name was manually
    edited for that locale; a manual name is never overwritten. A description-only
    manual edit leaves ``name_source`` untouched, so the title keeps refreshing.
    Seed rows are global (local tools) and never collide with MCP protocol rows.
    """
    _ensure_single_key(tool_id, None)
    with get_db_session() as session:
        for locale in SUPPORTED_LOCALES:
            _lock_tool_locale(session, tool_id, locale)
            row = _active_row(session, tool_id, locale)
            if row is not None and row.name_source == "manual":
                continue
            if row is not None:
                session.execute(
                    update(ToolDisplayText)
                    .where(ToolDisplayText.tool_display_text_id == row.tool_display_text_id)
                    .values(
                        display_name=display_name,
                        name_source="protocol",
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
                        name_source="protocol",
                        description_source=None,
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
        ToolDisplayText.name_source == "seed",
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
        "name_source": row.name_source,
        "description_source": row.description_source,
        "created_by": row.created_by,
        "updated_by": row.updated_by,
        "delete_flag": row.delete_flag,
    }
