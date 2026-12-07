# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Load exact Agent versions for preparation with the caller's tenant scope."""

from typing import Optional

from contracts.constants.constants import ASSET_OWNER_TENANT_ID, STATUS_RELEASED
from contracts.errors.exceptions import AgentNotFoundError
from sqlalchemy import or_, select
from sqlalchemy.orm import aliased

from infrastructure.rdb.agent_record import AgentInfo, AgentRelation, AgentVersion
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict


def read_northbound_agent_version(name: str, tenant_id: str) -> tuple[int, int]:
    """Resolve a tenant-owned name to an enabled published snapshot."""
    draft, snapshot = aliased(AgentInfo), aliased(AgentInfo)
    version = AgentVersion
    with get_db_session() as session:
        row = session.execute(
            select(snapshot.agent_id, snapshot.version_no)
            .select_from(draft)
            .join(snapshot, (snapshot.agent_id == draft.agent_id) & (snapshot.tenant_id == draft.tenant_id))
            .join(version, (version.agent_id == snapshot.agent_id) & (version.tenant_id == snapshot.tenant_id)
                  & (version.version_no == snapshot.version_no))
            .where(
                draft.name == name, draft.tenant_id == tenant_id, draft.version_no == 0, draft.delete_flag == "N",
                snapshot.version_no > 0, snapshot.delete_flag == "N", snapshot.enabled.is_not(False),
                version.delete_flag == "N", version.status == STATUS_RELEASED,
                or_(draft.current_version_no.is_(None), draft.current_version_no == snapshot.version_no),
            )
            .order_by(snapshot.version_no.desc()).limit(1),
        ).first()
    if row is None:
        raise AgentNotFoundError("agent not found")
    return row.agent_id, row.version_no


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
    *,
    db_session=None,
) -> Optional[int]:
    """
    Query current published version_no from agent draft (version_no=0)
    """
    with (get_db_session() if db_session is None else get_db_session(db_session)) as session:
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
