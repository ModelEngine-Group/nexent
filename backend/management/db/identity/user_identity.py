# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read display-only CAS identities for explicitly linked platform users."""

from typing import Dict, Iterable, Optional

from sqlalchemy import select

from infrastructure.rdb.account_access import get_cas_identities as get_cas_identities
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.client import get_db_session
from management.db.agent.models import AgentRepository


def get_repository_agent_identity_ids(repository_ids: Iterable[int]) -> Dict[int, Dict[str, Optional[str]]]:
    """Read creators only through a listing's explicit tenant/version association."""
    ids = sorted({value for value in repository_ids if isinstance(value, int)})
    if not ids:
        return {}
    statement = (
        select(AgentRepository.agent_repository_id, AgentInfo.created_by, AgentRepository.publisher_user_id)
        .outerjoin(
            AgentInfo,
            (AgentInfo.agent_id == AgentRepository.agent_id)
            & (AgentInfo.tenant_id == AgentRepository.publisher_tenant_id)
            & (AgentInfo.version_no == AgentRepository.version_no)
            & (AgentInfo.delete_flag == "N"),
        )
        .where(AgentRepository.agent_repository_id.in_(ids), AgentRepository.delete_flag == "N")
    )
    with get_db_session() as session:
        return {
            repository_id: {"author_id": creator, "submitter_id": publisher}
            for repository_id, creator, publisher in session.execute(statement).all()
        }
