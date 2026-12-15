# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import logging
from collections import defaultdict
from typing import Dict, Iterable, Optional, Set, Tuple

from sqlalchemy import or_, select

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.agent_record import AgentInfo


AgentReference = Tuple[int, int]
logger = logging.getLogger("agent_automation.agent_identity_adapter")


def resolve_agent_identities(
    references: Iterable[Tuple[int, Optional[int]]],
    tenant_id: str,
) -> Tuple[Dict[AgentReference, str], Set[AgentReference]]:
    """Resolve Agent display names and deletion flags in one query.

    Soft-deleted Agents keep their last name so historical tasks and runs stay
    readable; callers receive the deleted references separately to mark them.
    """
    normalized_references = {
        (int(agent_id), int(version_no or 0))
        for agent_id, version_no in references
        if agent_id
    }
    if not normalized_references:
        return {}, set()

    agent_ids = {agent_id for agent_id, _ in normalized_references}
    try:
        with get_db_session() as session:
            rows = session.execute(
                select(
                    AgentInfo.agent_id,
                    AgentInfo.version_no,
                    AgentInfo.name,
                    AgentInfo.display_name,
                    AgentInfo.tenant_id,
                    AgentInfo.delete_flag,
                ).where(
                    AgentInfo.agent_id.in_(agent_ids),
                    or_(
                        AgentInfo.tenant_id == tenant_id,
                        AgentInfo.tenant_id == ASSET_OWNER_TENANT_ID,
                    ),
                )
            ).all()
    except Exception:
        logger.warning("Failed to resolve Agent display names", exc_info=True)
        return {}, set()

    candidates = defaultdict(dict)
    for row in rows:
        key = (int(row.agent_id), int(row.version_no or 0))
        current = candidates[key].get("row")
        if current is None or row.tenant_id == tenant_id:
            candidates[key]["row"] = row

    resolved: Dict[AgentReference, str] = {}
    deleted: Set[AgentReference] = set()
    for reference in normalized_references:
        agent_id, version_no = reference
        row = candidates.get((agent_id, version_no), {}).get("row")
        if row is None:
            row = candidates.get((agent_id, 0), {}).get("row")
        if row is None:
            available = [
                item["row"]
                for (candidate_id, _), item in candidates.items()
                if candidate_id == agent_id and item.get("row") is not None
            ]
            row = max(available, key=lambda item: int(item.version_no or 0), default=None)
        if row is not None:
            if row.delete_flag == "Y":
                deleted.add(reference)
            display_name = (row.display_name or row.name or "").strip()
            if display_name:
                resolved[reference] = display_name

    return resolved, deleted


def resolve_agent_display_names(
    references: Iterable[Tuple[int, Optional[int]]],
    tenant_id: str,
) -> Dict[AgentReference, str]:
    """Resolve user-facing Agent names in one query at the automation boundary."""
    names, _deleted = resolve_agent_identities(references, tenant_id)
    return names


def bound_agent_deleted(agent_id: int, tenant_id: str) -> bool:
    """Return True when the bound Agent draft row has been soft-deleted."""
    with get_db_session() as session:
        flags = session.execute(
            select(AgentInfo.delete_flag).where(
                AgentInfo.agent_id == agent_id,
                AgentInfo.version_no == 0,
                AgentInfo.tenant_id.in_([tenant_id, ASSET_OWNER_TENANT_ID]),
            )
        ).scalars().all()
    return "Y" in flags
