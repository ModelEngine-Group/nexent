# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from typing import Any

from agentos.settings import ToolParamsRequest
from contracts.knowledge.scope import (
    ConversationKnowledgeScopeRequest,
    ResolvedKnowledgeScope,
)
from runtime.agentos.prepared.tool_bindings import read_runtime_tool_records

from permission.authorization.knowledge_scope import (
    STATIC_SCOPE_PATTERN,
    mount_knowledge_records,
    resolve_tree_knowledge_scope,
)
from infrastructure.rdb.agent_snapshot_records import (
    query_current_version_no,
    read_child_agent_relations,
    resolve_child_agent_version,
    search_agent_info_by_agent_id,
)


def resolve_root_version(
    agent_id: int,
    tenant_id: str,
    requested_version_no: int | None,
    is_debug: bool,
) -> int:
    """Mirror the version selection used by create_agent_run_info."""
    if requested_version_no is not None:
        return requested_version_no
    if is_debug:
        return 0
    return query_current_version_no(agent_id=agent_id, tenant_id=tenant_id) or 0


def _walk_agent_tree(
    agent_id: int,
    tenant_id: str,
    version_no: int,
    seen: set[tuple[int, int]] | None = None,
) -> list[dict[str, Any]]:
    if seen is None:
        seen = set()
    key = (int(agent_id), int(version_no))
    if key in seen:
        return []
    seen.add(key)

    agent_info = search_agent_info_by_agent_id(agent_id, tenant_id, version_no)
    node = {
        "agent_id": int(agent_id),
        "version_no": int(version_no),
        "agent_name": agent_info.get("name"),
        "tools": read_runtime_tool_records(agent_id, tenant_id, version_no),
        "has_static_scope_reference": bool(
            STATIC_SCOPE_PATTERN.search(
                str(agent_info.get("prompt") or "")
            )
        ),
    }
    nodes = [node]
    for relation in read_child_agent_relations(agent_id, tenant_id, version_no):
        child_id = int(relation["selected_agent_id"])
        child_version = resolve_child_agent_version(
            agent_id=child_id,
            pinned=relation.get("selected_agent_version_no"),
            tenant_id=tenant_id,
        )
        nodes.extend(_walk_agent_tree(child_id, tenant_id, child_version, seen))
    return nodes


def snapshot_runtime_knowledge_tree(
    agent_id: int,
    tenant_id: str,
    version_no: int,
) -> list[dict[str, Any]]:
    """Freeze the knowledge-capable static tree for one request."""
    return _walk_agent_tree(agent_id, tenant_id, version_no)


def resolve_runtime_workbench_knowledge(
    scope: ConversationKnowledgeScopeRequest, agent_id: int, version_no: int, *, tenant_id: str, user_id: str,
    request_tool_params: ToolParamsRequest | None = None, runtime_records: list[dict] | None = None,
) -> tuple[ResolvedKnowledgeScope, list[dict]]:
    """Resolve Workbench knowledge against the root alone, including a catalog mount when selected."""
    root = search_agent_info_by_agent_id(agent_id, tenant_id, version_no)
    if runtime_records is None:
        runtime_records = read_runtime_tool_records(agent_id, tenant_id, version_no)
    records = mount_knowledge_records(runtime_records, scope, tenant_id)
    resolved = resolve_tree_knowledge_scope(
        scope, tenant_id=tenant_id, user_id=user_id, request_tool_params=request_tool_params,
        agent_tree=[{"agent_name": root["name"], "tools": records}],
    )
    return resolved, records
