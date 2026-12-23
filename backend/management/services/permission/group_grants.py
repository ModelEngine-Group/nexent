# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve active tenant resources granted directly to one user group."""

from collections import defaultdict

from sqlalchemy import String, cast, func, select

from ext_components.aidp.database.db_models import AidpKbPermission
from infrastructure.rdb.account_record import TenantGroupInfo
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.knowledge_search_records import KnowledgeRecord
from infrastructure.rdb.mcp_execution_records import McpRecord
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.skill_execution_records import SkillInfo
from permission.authorization.grant_storage import list_by_group
from permission.authorization.grants import ResourceType


_RESOURCE_NAMES = {
    ResourceType.KB: (KnowledgeRecord, KnowledgeRecord.index_name, KnowledgeRecord.knowledge_name),
    ResourceType.AIDP_KB: (AidpKbPermission, AidpKbPermission.kb_id, AidpKbPermission.kds_name),
    ResourceType.AGENT: (AgentInfo, AgentInfo.agent_id, AgentInfo.display_name),
    ResourceType.MCP: (McpRecord, McpRecord.mcp_id, McpRecord.mcp_name),
    ResourceType.SKILL: (SkillInfo, SkillInfo.skill_id, SkillInfo.skill_name),
    ResourceType.MODEL: (ModelRecord, ModelRecord.model_id, func.coalesce(
        func.nullif(ModelRecord.display_name, ""), ModelRecord.model_name,
    )),
}


def list_group_resource_grants(tenant_id: str, group_id: int) -> list[dict]:
    with get_db_session() as session:
        group = session.scalar(select(TenantGroupInfo.group_id).where(
            TenantGroupInfo.tenant_id == tenant_id, TenantGroupInfo.group_id == group_id,
            TenantGroupInfo.delete_flag == "N",
        ))
        if group is None:
            raise LookupError("Group not found")
        grants = list_by_group(session, tenant_id=tenant_id, group_id=group_id)
        resources = defaultdict(list)
        for grant in grants:
            resources[grant.resource_type].append(grant.resource_id)

        names = {}
        for kind, resource_ids in resources.items():
            model, id_column, name_column = _RESOURCE_NAMES[kind]
            identifier = cast(id_column, String)
            rows = session.execute(select(identifier, name_column).where(
                model.tenant_id == tenant_id, model.delete_flag == "N", identifier.in_(resource_ids),
            ))
            # Iterate the row tuples explicitly: a Result also exposes keys(), which would mislead dict().
            names[kind] = {identifier: name for identifier, name in rows}

        return [
            {"resource_type": grant.resource_type, "resource_id": grant.resource_id,
             "resource_name": names[grant.resource_type][grant.resource_id], "action": grant.action}
            for grant in grants if names[grant.resource_type].get(grant.resource_id)
        ]
