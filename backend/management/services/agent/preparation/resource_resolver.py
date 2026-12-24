# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Database-backed Agent resource descriptions, without SDK object construction."""

import logging
from functools import cache
from typing import Any, Callable, Dict, List, Optional

from infrastructure.rdb.agent_tool_records import merge_tool_definition
from management.db.agent.knowledge import query_knowledge_source_bindings
from tools.snapshot.bindings import merge_runtime_tool_records, merge_workbench_tool_records
from permission.authorization.tool_access import load_tool_denylist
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
        policy = load_tool_denylist(tenant_id) if any(instance.get("uses_shared_tool_config") for instance in instances) else None
        return merge_runtime_tool_records(explicit_tools, pairs, query_tools_by_ids, shared_policy=policy)

    return merge_workbench_tool_records(explicit_tools, runtime_skill_snapshot)


def load_versioned_tool_reader(
    keys: set[tuple[int, int]], tenant_id: str,
) -> Callable[[tuple[int, int]], list[dict]]:
    """Batch catalog reads, then resolve each Agent version with the runtime merge rules."""
    tool_instances, skill_instances = query_knowledge_source_bindings(keys, tenant_id)
    bound_skills = {
        key: [
            (instance, (instance.get("tenant_id") or tenant_id, instance["skill_id"]))
            for instance in instances
        ]
        for key, instances in skill_instances.items()
    }
    skills = skill_db.query_skill_tool_bindings({
        skill_key for bindings in bound_skills.values() for _, skill_key in bindings
    })
    tool_ids = {instance["tool_id"] for instances in tool_instances.values() for instance in instances}
    tool_ids.update(tool_id for skill in skills.values() for tool_id in skill["tool_ids"])
    definitions = {
        tool["tool_id"]: tool
        for tool in (query_tools_by_ids(sorted(tool_ids), include_deleted=True) if tool_ids else [])
    }
    active_definitions = {
        tool_id: tool for tool_id, tool in definitions.items() if tool["delete_flag"] not in (None, "Y")
    }

    @cache
    def shared_policy():
        return load_tool_denylist(tenant_id)

    @cache
    def read_tools(key):
        explicit_tools = []
        for instance in tool_instances.get(key, []):
            definition = definitions.get(instance["tool_id"])
            if definition is None:
                raise AttributeError("Tool definition is missing")
            explicit_tools.append(merge_tool_definition(dict(instance), dict(definition)))
        bindings = bound_skills.get(key, [])
        policy = shared_policy() if any(instance.get("uses_shared_tool_config") for instance, _ in bindings) else None
        return merge_runtime_tool_records(
            explicit_tools,
            ((instance, skills.get(skill_key)) for instance, skill_key in bindings),
            lambda ids: [active_definitions[tool_id] for tool_id in ids if tool_id in active_definitions],
            shared_policy=policy,
        )

    return read_tools
