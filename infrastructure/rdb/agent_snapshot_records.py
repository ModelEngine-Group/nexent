# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Load exact Agent versions for preparation with the caller's tenant scope."""

from typing import Optional

from sqlalchemy import or_

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.errors.exceptions import AgentNotFoundError
from infrastructure.rdb.agent_record import AgentInfo, AgentRelation
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict


def search_agent_info_by_agent_id(agent_id: int, tenant_id: str, version_no: int = 0):
    """
    Search agent info by agent_id.
    Default version_no=0 queries the draft version.

    Args:
        agent_id: Agent ID
        tenant_id: Tenant ID
        version_no: Version number to filter. Default 0 = draft/editing state
    """
    with get_db_session() as session:
        agent = (
            session.query(AgentInfo)
            .filter(
                AgentInfo.agent_id == agent_id,
                AgentInfo.version_no == version_no,
                or_(
                    AgentInfo.tenant_id == tenant_id,
                    AgentInfo.tenant_id == ASSET_OWNER_TENANT_ID,
                ),
                AgentInfo.delete_flag != "Y",
            )
            .first()
        )

        if not agent:
            raise AgentNotFoundError("agent not found")

        agent_dict = as_dict(agent)

        return agent_dict


def query_current_version_no(
    agent_id: int,
    tenant_id: str,
) -> Optional[int]:
    """
    Query current published version_no from agent draft (version_no=0)
    """
    with get_db_session() as session:
        agent = (
            session.query(AgentInfo)
            .filter(
                AgentInfo.agent_id == agent_id,
                or_(
                    AgentInfo.tenant_id == tenant_id,
                    AgentInfo.tenant_id == ASSET_OWNER_TENANT_ID,
                ),
                AgentInfo.version_no == 0,
                AgentInfo.delete_flag == "N",
            )
            .first()
        )
        return agent.current_version_no if agent else None


def read_child_agent_relations(
    agent_id: int, tenant_id: str, version_no: int = 0, *,
    relation=AgentRelation, sessions=get_db_session, serialize=as_dict,
) -> list[dict]:
    """Load exactly the parent's scoped child bindings, including version pins."""
    with sessions() as session:
        rows = session.query(relation).filter(
            relation.parent_agent_id == agent_id,
            relation.tenant_id == tenant_id,
            relation.version_no == version_no,
            relation.delete_flag != "Y",
        ).all()
        return [serialize(row) for row in rows]


def resolve_child_agent_version(
    agent_id: int, pinned: int | None, tenant_id: str, *, current_version=query_current_version_no,
) -> int:
    if pinned is not None:
        return pinned
    return current_version(agent_id=agent_id, tenant_id=tenant_id) or 0
