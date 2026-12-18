# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Extract and validate repository import dependencies against the target tenant."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from contracts.model.requests import ModelConnectStatusEnum
from contracts.agent.requests import RepositoryImportPrecheckResponse, RepositoryImportRequirementItem
from contracts.constants.constants import LANGUAGE
from contracts.agent.tool import ToolSourceEnum
from management.services.model.resolver import is_model_available
from management.db.skill import repository as skill_db
from management.db.knowledge_base.repository import get_knowledge_name_map_by_index_names, get_knowledge_record
from infrastructure.rdb.model_records import get_model_by_model_id, get_model_id_by_display_name
from management.db.mcp.remote import get_mcp_server_by_name_and_tenant
from management.db.tool.repository import query_all_tools
from management.services.repository.knowledge_naming import plan_official_knowledge_base_names
from management.services.skill.naming import build_skill_import_conflicts
from contracts.errors.exceptions import AgentToolImportError
from management.services.agent.policy import validate_import_tool_params

_KB_TOOL_CLASS_NAMES = frozenset({
    "KnowledgeBaseSearchTool",
    "DataMateSearchTool",
})

_REASON_MODEL_UNAVAILABLE = "model_unavailable"
_REASON_KB_NOT_FOUND = "kb_not_found"
_REASON_MCP_NOT_FOUND = "mcp_not_found"
_REASON_SKILL_DUPLICATE = "skill_duplicate"
_REASON_TOOL_UNAVAILABLE = "tool_unavailable"


def _tool_lookup_key(class_name: str, source: str) -> str:
    return f"{class_name}&{source}"


def _build_tenant_tool_map(tenant_id: str) -> Dict[str, Dict[str, Any]]:
    tools = query_all_tools(tenant_id=tenant_id)
    return {
        _tool_lookup_key(tool["class_name"], tool["source"]): tool
        for tool in tools
        if tool.get("class_name") and tool.get("source")
    }


def _check_model_available(display_name: Optional[str], tenant_id: str) -> Tuple[bool, Optional[str]]:
    if not display_name or not str(display_name).strip():
        return True, None

    name = str(display_name).strip()
    model_id = get_model_id_by_display_name(name, tenant_id)
    if not model_id:
        return False, _REASON_MODEL_UNAVAILABLE

    model_info = get_model_by_model_id(model_id, tenant_id)
    if not is_model_available(model_info):
        return False, _REASON_MODEL_UNAVAILABLE

    return True, None


def _check_kb_available(index_name: str, tenant_id: str) -> Tuple[bool, Optional[str]]:
    record = get_knowledge_record({
        "index_name": index_name,
        "tenant_id": tenant_id,
    })
    if not record:
        return False, _REASON_KB_NOT_FOUND
    return True, None


def _check_kb_embedding_available(
    record: Dict[str, Any],
    tenant_id: str,
) -> Tuple[bool, Optional[str]]:
    """Check that an existing official KB still has a usable tenant model."""
    model_id = record.get("embedding_model_id")
    model = get_model_by_model_id(model_id, tenant_id) if model_id else None
    if not model:
        return False, _REASON_MODEL_UNAVAILABLE

    connect_status = ModelConnectStatusEnum.get_value(model.get("connect_status"))
    if connect_status != ModelConnectStatusEnum.AVAILABLE.value:
        return False, _REASON_MODEL_UNAVAILABLE

    return True, None


def _check_mcp_available(server_name: str, tenant_id: str) -> Tuple[bool, Optional[str]]:
    if not server_name or not str(server_name).strip():
        return False, _REASON_MCP_NOT_FOUND
    url = get_mcp_server_by_name_and_tenant(str(server_name).strip(), tenant_id)
    if not url:
        return False, _REASON_MCP_NOT_FOUND
    return True, None


def _check_skill_available(
    skill_name: str,
    existing_skill_names: Set[str],
) -> Tuple[bool, Optional[str]]:
    if skill_name in existing_skill_names:
        return False, _REASON_SKILL_DUPLICATE
    return True, None


def _check_tool_available(
    class_name: str,
    source: str,
    tenant_tools: Dict[str, Dict[str, Any]],
) -> Tuple[bool, Optional[str]]:
    tool = tenant_tools.get(_tool_lookup_key(class_name, source))
    if tool is None or not tool.get("is_available"):
        return False, _REASON_TOOL_UNAVAILABLE
    return True, None


def _agent_dict(agent: Any) -> Dict[str, Any]:
    if isinstance(agent, dict):
        return agent
    if hasattr(agent, "model_dump"):
        return agent.model_dump()
    return {}


def _tool_dict(tool: Any) -> Dict[str, Any]:
    if isinstance(tool, dict):
        return tool
    if hasattr(tool, "model_dump"):
        return tool.model_dump()
    return {}


def _extract_bundled_skill_names(snapshot: Any) -> List[str]:
    names = []
    for entry in snapshot.skills or []:
        skill_name = (
            entry.get("skill_name")
            if isinstance(entry, dict)
            else getattr(entry, "skill_name", None)
        )
        if skill_name:
            names.append(str(skill_name))
    return names


def _extract_skill_names(snapshot: Any, bundled_skill_names: List[str]) -> List[str]:
    names = dict.fromkeys(bundled_skill_names)
    for agent in snapshot.agent_info.values():
        agent_data = _agent_dict(agent)
        for skill_name in agent_data.get("skill_names") or []:
            if skill_name:
                names[str(skill_name)] = None

    return list(names)


def _mcp_dict(mcp: Any) -> Dict[str, Any]:
    if isinstance(mcp, dict):
        return mcp
    if hasattr(mcp, "model_dump"):
        return mcp.model_dump()
    return {
        key: getattr(mcp, key)
        for key in ("mcp_server_name", "mcp_url")
        if hasattr(mcp, key)
    }


def _extract_mcp_server_names(snapshot: Any) -> Set[str]:
    names: Set[str] = set()
    for mcp in snapshot.mcp_info or []:
        mcp_data = _mcp_dict(mcp)
        server_name = mcp_data.get("mcp_server_name")
        if server_name:
            names.add(str(server_name))

    for agent in snapshot.agent_info.values():
        agent_data = _agent_dict(agent)
        for tool in agent_data.get("tools") or []:
            tool_data = _tool_dict(tool)
            if tool_data.get("source") == ToolSourceEnum.MCP.value:
                usage = tool_data.get("usage")
                if usage:
                    names.add(str(usage))

    return names


def _extract_knowledge_bases(
    snapshot: Any,
    tenant_id: str,
) -> List[Tuple[str, str, Optional[str]]]:
    """Return (key, display_name, description) tuples for knowledge bases."""
    bundle_kb_metadata = {
        str(getattr(kb, "logical_index_name", "")): kb
        for kb in (getattr(snapshot, "knowledge_bases", None) or [])
        if getattr(kb, "logical_index_name", None)
    }
    index_names: Set[str] = set()
    for agent in snapshot.agent_info.values():
        agent_data = _agent_dict(agent)
        for tool in agent_data.get("tools") or []:
            tool_data = _tool_dict(tool)
            if tool_data.get("class_name") not in _KB_TOOL_CLASS_NAMES:
                continue
            params = tool_data.get("params") or {}
            for index_name in params.get("index_names") or []:
                if index_name:
                    index_names.add(str(index_name))

    if not index_names:
        return []

    name_map = get_knowledge_name_map_by_index_names(
        list(index_names),
        tenant_id=tenant_id,
    )
    items: List[Tuple[str, str, Optional[str]]] = []
    for index_name in sorted(index_names):
        bundle_kb = bundle_kb_metadata.get(index_name)
        display_name = (
            bundle_kb.display_name or index_name
            if bundle_kb is not None
            else None
        ) or name_map.get(index_name) or index_name
        description = (
            getattr(bundle_kb, "description", None)
            if bundle_kb is not None
            else None
        )
        items.append((
            f"knowledge_base:{index_name}",
            display_name,
            description,
        ))
    return items


def _extract_models(snapshot: Any) -> List[Tuple[str, str]]:
    """Return (key, display_name) tuples for models."""
    models: Dict[str, str] = {}
    for agent in snapshot.agent_info.values():
        agent_data = _agent_dict(agent)
        for field in ("model_name", "business_logic_model_name"):
            name = agent_data.get(field)
            if name and str(name).strip():
                label = str(name).strip()
                models.setdefault(f"model:{label}", label)
    return list(models.items())


def _extract_tools(
    snapshot: Any,
) -> List[Tuple[str, str, str, str]]:
    """Return (key, name, class_name, source) for import-required tools."""
    tools: Dict[str, Tuple[str, str, str]] = {}
    for agent in snapshot.agent_info.values():
        agent_data = _agent_dict(agent)
        for tool in agent_data.get("tools") or []:
            tool_data = _tool_dict(tool)
            class_name = tool_data.get("class_name")
            source = tool_data.get("source")
            if not class_name or not source:
                continue
            key = f"tool:{_tool_lookup_key(class_name, source)}"
            display = (
                tool_data.get("name")
                or tool_data.get("origin_name")
                or class_name
            )
            tools.setdefault(key, (str(display), str(class_name), str(source)))
    return [
        (key, name, class_name, source)
        for key, (name, class_name, source) in tools.items()
    ]


def build_repository_import_precheck(
    *,
    agent_repository_id: int,
    display_name: str,
    snapshot: Any,
    tenant_id: str,
    require_kb_embedding_model: bool = False,
    language: str = LANGUAGE["ZH"],
) -> RepositoryImportPrecheckResponse:
    """Build import precheck response for a repository listing snapshot."""
    tenant_tools = _build_tenant_tool_map(tenant_id)
    existing_skill_names = {
        skill.get("name")
        for skill in skill_db.list_skills(tenant_id)
        if skill.get("name")
    }

    items: List[RepositoryImportRequirementItem] = []

    for key, model_name in _extract_models(snapshot):
        available, reason = _check_model_available(model_name, tenant_id)
        items.append(RepositoryImportRequirementItem(
            type="model",
            key=key,
            name=model_name,
            available=available,
            reason_code=reason,
        ))

    # Only the official-bundle precheck opts into logical-name resolution.
    # Ordinary repository snapshots must keep their existing index_name path.
    bundle_knowledge_bases = getattr(snapshot, "knowledge_bases", None)
    official_snapshot = require_kb_embedding_model and bool(bundle_knowledge_bases)
    knowledge_plan = (
        plan_official_knowledge_base_names(
            bundle_knowledge_bases, tenant_id, get_knowledge_record, language=language
        )
        if official_snapshot
        else {}
    )
    for key, kb_name, description in _extract_knowledge_bases(snapshot, tenant_id):
        index_name = key.split(":", 1)[1]
        suggested_new_name = None
        if official_snapshot:
            # Official bundles do not contain a tenant index_name. They carry
            # a logical reference and a user-facing knowledge_name instead.
            if index_name in knowledge_plan:
                record, suggested_new_name = knowledge_plan[index_name]
            else:
                record = get_knowledge_record({
                    "knowledge_name": kb_name,
                    "tenant_id": tenant_id,
                })
            available, reason = True, None
            if record and require_kb_embedding_model:
                available, reason = _check_kb_embedding_available(record, tenant_id)
        else:
            available, reason = _check_kb_available(index_name, tenant_id)
            record = get_knowledge_record({
                "index_name": index_name,
                "tenant_id": tenant_id,
            })
        kb_description = record.get("knowledge_describe") if record else description
        items.append(RepositoryImportRequirementItem(
            type="knowledge_base",
            key=key,
            name=kb_name,
            description=kb_description,
            available=available,
            reason_code=reason,
            resolution_required=bool(official_snapshot and record),
            existing_index_name=record.get("index_name") if record else None,
            suggested_new_name=suggested_new_name,
        ))

    for server_name in sorted(_extract_mcp_server_names(snapshot)):
        available, reason = _check_mcp_available(server_name, tenant_id)
        items.append(RepositoryImportRequirementItem(
            type="mcp",
            key=f"mcp:{server_name}",
            name=server_name,
            available=available,
            reason_code=reason,
        ))

    bundled_skill_names = _extract_bundled_skill_names(snapshot)
    skill_suggestions = {
        conflict["skill_name"]: conflict["suggested_new_name"]
        for conflict in build_skill_import_conflicts(
            bundled_skill_names, existing_skill_names, language=language
        )
    }
    for skill_name in _extract_skill_names(snapshot, bundled_skill_names):
        available, reason = _check_skill_available(
            skill_name,
            existing_skill_names,
        )
        items.append(RepositoryImportRequirementItem(
            type="skill",
            key=f"skill:{skill_name}",
            name=skill_name,
            available=available,
            reason_code=reason,
            suggested_new_name=skill_suggestions.get(skill_name),
        ))

    for key, tool_name, class_name, source in _extract_tools(snapshot):
        available, reason = _check_tool_available(
            class_name,
            source,
            tenant_tools,
        )
        if available:
            try:
                for agent in snapshot.agent_info.values():
                    for tool in _agent_dict(agent).get("tools") or []:
                        data = _tool_dict(tool)
                        if data.get("class_name") == class_name and data.get("source") == source:
                            validate_import_tool_params(
                                class_name, source, data.get("params"),
                                tenant_tools.get(_tool_lookup_key(class_name, source)),
                            )
            except AgentToolImportError:
                available, reason = False, "tool_params_incompatible"
        items.append(RepositoryImportRequirementItem(
            type="tool",
            key=key,
            name=tool_name,
            available=available,
            reason_code=reason,
        ))

    total_count = len(items)
    available_count = sum(1 for item in items if item.available)
    if total_count == 0:
        percent = 100
    else:
        percent = round(available_count / total_count * 100)

    return RepositoryImportPrecheckResponse(
        agent_repository_id=agent_repository_id,
        display_name=display_name,
        total_count=total_count,
        available_count=available_count,
        percent=percent,
        has_abnormal=available_count < total_count,
        items=items,
    )
