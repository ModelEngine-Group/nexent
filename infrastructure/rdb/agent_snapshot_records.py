# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Load exact Agent versions for preparation with the caller's tenant scope."""

from typing import Optional

from sqlalchemy import or_

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.errors.exceptions import AgentNotFoundError
from infrastructure.rdb.agent_record import AgentInfo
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
