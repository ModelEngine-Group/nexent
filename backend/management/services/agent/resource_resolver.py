# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Database-backed Agent resource descriptions, without SDK object construction."""

import logging
from typing import Any, Dict, List, Optional

from infrastructure.agent_preparation_tools import merge_runtime_tool_records
from management.db.skill import repository as skill_db
from management.db.tool.repository import query_tools_by_ids, search_tools_for_sub_agent

logger = logging.getLogger("create_agent_info")


def _get_skills_for_template(
    agent_id: int,
    tenant_id: str,
    version_no: int = 0,
    runtime_skill_snapshot: Optional[List[Dict[str, Any]]] = None,
) -> List[dict]:
    """Get skills list for prompt template injection.

    Args:
        agent_id: Agent ID
        tenant_id: Tenant ID
        version_no: Version number

    Returns:
        List of skill dicts with name and description
    """
    try:
        if runtime_skill_snapshot is None:
            from management.services.skill.service import SkillService

            skill_service = SkillService()
            enabled_skills = skill_service.get_enabled_skills_for_agent(
                agent_id=agent_id,
                tenant_id=tenant_id,
                version_no=version_no,
            )
        else:
            enabled_skills = runtime_skill_snapshot
        return [
            {"name": s.get("name", ""), "description": s.get("description", "")}
            for s in enabled_skills
        ]
    except Exception as e:
        logger.error(
            f"Failed to get skills for agent {agent_id} (tenant={tenant_id}, version={version_no}): {e}",
            exc_info=True,
        )
        return []


def _resolve_runtime_tool_records(
    agent_id: int,
    tenant_id: str,
    version_no: int = 0,
    runtime_skill_snapshot: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Merge explicitly enabled tools with tools required by enabled skills."""
    explicit_tools = search_tools_for_sub_agent(
        agent_id,
        tenant_id,
        version_no=version_no,
    )
    if runtime_skill_snapshot is None:
        instances = skill_db.search_skills_for_agent(agent_id=agent_id, tenant_id=tenant_id, version_no=version_no)
        pairs = ((instance, skill_db.get_skill_by_id(
            instance.get("skill_id"), instance.get("tenant_id") or tenant_id,
        )) for instance in instances)
        return merge_runtime_tool_records(explicit_tools, pairs, query_tools_by_ids)

    def snapshot_definitions(_tool_ids):
        return [
            definition
            for skill in runtime_skill_snapshot
            for definition in skill.get("tool_definitions") or []
        ]

    pairs = ((skill, skill) for skill in runtime_skill_snapshot)
    return merge_runtime_tool_records(
        explicit_tools, pairs, snapshot_definitions, use_snapshot_definitions=True,
    )
