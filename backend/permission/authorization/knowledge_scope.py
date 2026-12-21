# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve and project per-run knowledge scope using Runtime-accessible resources."""

import json
import re
import unicodedata
from collections.abc import Iterable
from copy import deepcopy
from typing import Any

from contracts.constants import environment
from contracts.errors.exceptions import ValidationError
from contracts.knowledge.scope import (
    ConversationKnowledgeScopeRequest,
    ResolvedKnowledgeScope,
)
from agentos.settings import ToolParamsRequest
from nexent.core.ext_components.aidp.constants import AIDP_SEARCH_TOOL_CLASS

from permission.authorization.knowledge_search import (
    resolve_knowledge_base_permissions,
)
from tools.knowledge.search import (
    MANAGED_KNOWLEDGE_TOOL_CLASSES as MANAGED_CLASSES,
)
from infrastructure.rdb.agent_tool_records import read_managed_knowledge_tool
from infrastructure.rdb.knowledge_search_records import (
    read_knowledge_search_records,
    read_local_knowledge_by_ids,
)

LOCAL_TOOL_CLASS = "KnowledgeBaseSearchTool"
AIDP_TOOL_CLASS = AIDP_SEARCH_TOOL_CLASS
LOCAL_RANGE_PARAM = "index_names"
AIDP_RANGE_PARAM = "kds_list"
AIDP_METADATA_FILTER_PARAM = "metadata_filter"
LOCAL_MAX_SELECT = 50
AIDP_MAX_SELECT = 10
RESOURCE_NAME_MAX_LENGTH = 100
RESOURCE_CONTEXT_MAX_LENGTH = 4000
STATIC_SCOPE_PATTERN = re.compile(
    r"\b(?:index_names|kds_list)\s*(?:=|:)\s*\[",
    re.IGNORECASE,
)


def _parse_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item).strip()]


def _tool_default(tool: dict[str, Any], param_name: str) -> list[str]:
    for param in tool.get("params") or []:
        if param.get("name") == param_name:
            return _parse_list(param.get("default"))
    return []


def _tool_identifier(tool: dict[str, Any]) -> str:
    return str(tool.get("name") or tool.get("class_name"))


def resolve_aidp_access_snapshot(user_id: str, tenant_id: str):
    """Resolve AIDP access lazily so deployments without the extension still import."""
    from contracts.constants.environment import (
        AIDP_API_KEY,
        AIDP_SERVER_URL,
        AIDP_TENANT_ID,
    )
    from ext_components.aidp.services.aidp_access_service import (
        resolve_current_aidp_access,
    )

    return resolve_current_aidp_access(
        server_url=AIDP_SERVER_URL,
        api_key=AIDP_API_KEY,
        user_id=user_id,
        tenant_id=tenant_id,
        aidp_tenant_id=AIDP_TENANT_ID,
    )


def filter_accessible_local_indices(index_names: list[str], user_id: str, tenant_id: str) -> list[str]:
    rows = read_knowledge_search_records(tenant_id, index_names)
    counts = {}
    for row in rows:
        name = row["index_name"]
        counts[name] = counts.get(name, 0) + 1
    decisions = resolve_knowledge_base_permissions(rows, user_id, tenant_id)
    return [name for name in index_names if counts.get(name) == 1 and decisions.get(name) is not None]


def read_local_display_names(index_names: list[str], tenant_id: str) -> dict[str, str]:
    return {
        row["index_name"]: row["knowledge_name"] or row["index_name"]
        for row in read_knowledge_search_records(tenant_id, index_names)
        if row["tenant_id"] == tenant_id
    }


def _resolve_local_override(
    knowledge_ids: Iterable[str],
    user_id: str,
    tenant_id: str,
    *, read_local_ids=read_local_knowledge_by_ids, filter_local=filter_accessible_local_indices,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    numeric_ids = []
    invalid_count = 0
    for value in knowledge_ids:
        try:
            parsed = int(value)
            if not 0 < parsed < 2 ** 63:
                raise ValueError("Invalid knowledge base ID")
            numeric_ids.append(parsed)
        except (TypeError, ValueError):
            invalid_count += 1
    records = read_local_ids(numeric_ids, tenant_id)
    accessible_indices = set(filter_local(
        [record["index_name"] for record in records],
        user_id=user_id,
        tenant_id=tenant_id,
    ))
    accessible = [record for record in records if record["index_name"] in accessible_indices]
    warnings = []
    removed_count = invalid_count + len(numeric_ids) - len(accessible)
    if removed_count:
        warnings.append({
            "code": "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE",
            "source": "local",
            "count": removed_count,
        })

    model_keys = {
        str(record.get("embedding_model_id") or record.get("embedding_model_name") or "")
        for record in accessible
    }
    model_keys.discard("")
    if len(model_keys) > 1:
        raise ValidationError(
            "Selected local knowledge bases must use the same embedding model."
        )
    return accessible, warnings


def _resolve_aidp_override(
    kds_ids: Iterable[str],
    accessible_id_set: set[str],
    snapshot_name_to_id: dict[str, str],
) -> tuple[list[str], dict[str, str], list[dict[str, Any]]]:
    requested = [str(kds_id) for kds_id in kds_ids]
    accessible = [kds_id for kds_id in requested if kds_id in accessible_id_set]
    accessible_set = set(accessible)
    name_map = {
        name: kds_id
        for name, kds_id in snapshot_name_to_id.items()
        if kds_id in accessible_set
    }
    warnings = []
    if len(accessible) != len(requested):
        warnings.append({
            "code": "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE",
            "source": "aidp",
            "count": len(requested) - len(accessible),
        })
    return accessible, name_map, warnings


def _merge_tool_params(
    request_tool_params: ToolParamsRequest | None,
    scope_overrides: dict[str, dict[str, dict[str, Any]]],
) -> ToolParamsRequest:
    payload = (
        request_tool_params.model_dump(mode="python")
        if request_tool_params is not None
        else {"agents": {}}
    )
    agents = payload.setdefault("agents", {})
    for agent_name, tool_overrides in scope_overrides.items():
        agent_payload = agents.setdefault(agent_name, {"tools": {}})
        tools = agent_payload.setdefault("tools", {})
        for tool_name, params in tool_overrides.items():
            existing = tools.setdefault(tool_name, {})
            if AIDP_RANGE_PARAM in params:
                existing.pop(LOCAL_RANGE_PARAM, None)
            existing.update(params)
    return ToolParamsRequest.model_validate(payload)


def resolve_tree_knowledge_scope(
    scope: ConversationKnowledgeScopeRequest, *, tenant_id: str, user_id: str, agent_tree: list[dict],
    request_tool_params: ToolParamsRequest | None = None,
    resolve_local_override=_resolve_local_override, filter_local=filter_accessible_local_indices,
    read_local_names=read_local_display_names, resolve_aidp=resolve_aidp_access_snapshot,
) -> ResolvedKnowledgeScope:
    """Resolve an authorized scope for a detached tree of configured tools."""
    from permission.authorization.workbench_skills import validate_workbench_overrides

    agent_tree = deepcopy(agent_tree)
    supplied_agents = request_tool_params.agents if request_tool_params is not None else {}
    desired = scope.model_dump(mode="json")
    if not scope.aidp.metadata_filter.enabled:
        desired.get("aidp", {}).pop("metadata_filter", None)
    warnings: list[dict[str, Any]] = []

    local_records: list[dict[str, Any]] = []
    aidp_ids: list[str] = []
    aidp_name_map: dict[str, str] = {}
    aidp_snapshot = None
    aidp_capability_present = any(
        tool.get("class_name") == AIDP_TOOL_CLASS
        for node in agent_tree
        for tool in node["tools"]
    )
    if scope.aidp.mode != "disabled" and aidp_capability_present:
        try:
            aidp_snapshot = resolve_aidp(user_id, tenant_id)
        except Exception:  # noqa: BLE001 - Fail closed if the optional provider is unavailable.
            warnings.append({
                "code": "KNOWLEDGE_SCOPE_SOURCE_UNAVAILABLE",
                "source": "aidp",
                "count": 1,
            })
    if scope.local.mode == "override":
        local_records, local_warnings = resolve_local_override(
            scope.local.knowledge_ids, user_id, tenant_id
        )
        warnings.extend(local_warnings)
    if scope.aidp.mode == "override":
        aidp_ids, aidp_name_map, aidp_warnings = _resolve_aidp_override(
            scope.aidp.kds_ids,
            aidp_snapshot.accessible_id_set if aidp_snapshot else set(),
            aidp_snapshot.name_to_id if aidp_snapshot else {},
        )
        warnings.extend(aidp_warnings)

    scope_overrides: dict[str, dict[str, dict[str, Any]]] = {}
    effective_local_indices: list[str] = []
    effective_aidp_ids: list[str] = []
    aidp_tool_names: list[tuple[str, str]] = []
    local_capable = False
    aidp_capable = False

    for node in agent_tree:
        agent_name = node.get("runtime_ref") or node.get("agent_name")
        if not agent_name:
            continue
        for tool in node["tools"]:
            class_name = tool.get("class_name")
            identifier = _tool_identifier(tool)
            supplied_agent = supplied_agents.get(agent_name)
            if supplied_agent is not None:
                validate_workbench_overrides(tool, supplied_agent.tools.get(identifier, supplied_agent.tools.get(class_name)))
            if class_name == LOCAL_TOOL_CLASS:
                local_capable = True
                if scope.local.mode == "inherit":
                    indices = filter_local(
                        _tool_default(tool, LOCAL_RANGE_PARAM),
                        user_id=user_id,
                        tenant_id=tenant_id,
                    )
                elif scope.local.mode == "override":
                    indices = [record["index_name"] for record in local_records]
                else:
                    indices = []
                scope_overrides.setdefault(agent_name, {}).setdefault(identifier, {})[
                    LOCAL_RANGE_PARAM
                ] = indices
                effective_local_indices.extend(indices)
            elif class_name == AIDP_TOOL_CLASS:
                aidp_capable = True
                if scope.aidp.mode == "inherit":
                    defaults = _tool_default(tool, AIDP_RANGE_PARAM)
                    accessible_id_set = (
                        aidp_snapshot.accessible_id_set if aidp_snapshot else set()
                    )
                    kds_ids = [
                        kds_id for kds_id in defaults if kds_id in accessible_id_set
                    ]
                elif scope.aidp.mode == "override":
                    kds_ids = list(aidp_ids)
                else:
                    kds_ids = []
                scope_overrides.setdefault(agent_name, {}).setdefault(identifier, {})[
                    AIDP_RANGE_PARAM
                ] = kds_ids
                aidp_tool_names.append((agent_name, identifier))
                effective_aidp_ids.extend(kds_ids)

    if scope.local.mode == "override" and not local_capable:
        warnings.append({
            "code": "KNOWLEDGE_SCOPE_CAPABILITY_UNSUPPORTED",
            "source": "local",
            "count": max(1, len(scope.local.knowledge_ids)),
        })
    if scope.aidp.mode == "override" and not aidp_capable:
        warnings.append({
            "code": "KNOWLEDGE_SCOPE_CAPABILITY_UNSUPPORTED",
            "source": "aidp",
            "count": max(1, len(scope.aidp.kds_ids)),
        })

    effective_local_indices = list(dict.fromkeys(effective_local_indices))
    effective_aidp_ids = list(dict.fromkeys(effective_aidp_ids))

    aidp_metadata_filter: dict[str, Any] = {"enabled": False}
    requested_filter = scope.aidp.metadata_filter
    if requested_filter.enabled:
        aidp_metadata_filter = {
            "enabled": True,
            "match": requested_filter.match,
            "conditions": [
                {"operator": condition.operator, "value": condition.value}
                for condition in requested_filter.conditions
            ],
        }
        # The filter applies to every AIDP tool of the run; the tool itself
        # decides the effective kds_list, so no per-tool filtering is needed.
        for agent_name, identifier in aidp_tool_names:
            scope_overrides.setdefault(agent_name, {}).setdefault(identifier, {})[
                AIDP_METADATA_FILTER_PARAM
            ] = aidp_metadata_filter

    local_by_index = {record["index_name"]: record for record in local_records}
    if scope.local.mode == "override":
        effective_local_ids = [
            str(local_by_index[index]["knowledge_id"])
            for index in effective_local_indices
            if index in local_by_index
        ]
        local_display_names = [
            str(local_by_index[index].get("knowledge_name") or index)
            for index in effective_local_indices
            if index in local_by_index
        ]
    else:
        effective_local_ids = []
        local_name_map = read_local_names(
            effective_local_indices,
            tenant_id=tenant_id,
        ) if effective_local_indices else {}
        local_display_names = [
            local_name_map.get(index_name, index_name)
            for index_name in effective_local_indices
        ]

    if scope.aidp.mode != "override" and effective_aidp_ids:
        allowed_ids = set(effective_aidp_ids)
        aidp_name_map = {
            name: kds_id
            for name, kds_id in (
                aidp_snapshot.name_to_id.items() if aidp_snapshot else []
            )
            if kds_id in allowed_ids
        }
    aidp_display_by_id = {kds_id: name for name, kds_id in aidp_name_map.items()}
    aidp_display_names = [
        aidp_display_by_id.get(kds_id, kds_id) for kds_id in effective_aidp_ids
    ]

    return ResolvedKnowledgeScope(
        desired_scope=desired,
        tool_params=_merge_tool_params(request_tool_params, scope_overrides),
        local_knowledge_ids=effective_local_ids,
        local_index_names=effective_local_indices,
        local_display_names=local_display_names,
        aidp_kds_ids=effective_aidp_ids,
        aidp_display_names=aidp_display_names,
        aidp_metadata_filter=aidp_metadata_filter,
        local_disabled=scope.local.mode == "disabled" or (
            scope.local.mode == "override" and not effective_local_indices
        ),
        aidp_disabled=scope.aidp.mode == "disabled" or (
            scope.aidp.mode == "override" and not effective_aidp_ids
        ),
        local_capable=local_capable,
        aidp_capable=aidp_capable,
        warnings=warnings,
        managed_tool_overrides=scope_overrides,
    )


def _sanitize_resource_name(value: Any) -> str:
    """Keep resource data inert and bounded before adding it to model context."""
    characters = []
    for character in str(value):
        if character.isspace():
            characters.append(" ")
        elif not unicodedata.category(character).startswith("C"):
            characters.append(character)
    text = "".join(characters)
    return " ".join(text.split())[:RESOURCE_NAME_MAX_LENGTH]


def _bounded_resource_names(names: Iterable[Any], max_items: int) -> list[str]:
    result = []
    current_length = 0
    for name in list(names)[:max_items]:
        sanitized = _sanitize_resource_name(name)
        if not sanitized:
            continue
        candidate = f"{len(result) + 1}. {sanitized}"
        if current_length + len(candidate) > RESOURCE_CONTEXT_MAX_LENGTH:
            break
        result.append(sanitized)
        current_length += len(candidate)
    return result


def build_runtime_knowledge_resources(
    resolved: ResolvedKnowledgeScope,
) -> dict[str, Any]:
    """Project the authorized scope to bounded, display-only SDK inputs."""
    return {
        "local_capable": resolved.local_capable,
        "aidp_capable": resolved.aidp_capable,
        "local_disabled": resolved.local_disabled,
        "aidp_disabled": resolved.aidp_disabled,
        "local_display_names": _bounded_resource_names(resolved.local_display_names, LOCAL_MAX_SELECT),
        "aidp_display_names": _bounded_resource_names(resolved.aidp_display_names, AIDP_MAX_SELECT),
    }


def mount_knowledge_records(
    records, scope, tenant_id, *, aidp_enabled=None, read_catalog_tool=read_managed_knowledge_tool,
):
    """Return an isolated root tool list, preserving unrelated tools."""
    records = deepcopy(records)
    if scope is None:
        return records
    if aidp_enabled is None:
        aidp_enabled = environment.ENABLE_AIDP_KNOWLEDGE
    source = "aidp" if aidp_enabled else "local"
    other = scope.local if source == "aidp" else scope.aidp
    if other.mode == "override":
        raise ValidationError("Knowledge source changed; reselect knowledge bases")
    selection = getattr(scope, source)
    kind = "AidpSearchTool" if source == "aidp" else "KnowledgeBaseSearchTool"
    tool = next((t for t in records if t.get("class_name") == kind), None)
    result = [t for t in records if t.get("class_name") not in MANAGED_CLASSES]
    if selection.mode == "disabled" or (selection.mode == "inherit" and tool is None):
        return result
    if tool is None:
        tool = deepcopy(read_catalog_tool(tenant_id, kind))
    if tool is None:
        raise ValidationError("Managed knowledge tool is unavailable")
    return [*result, tool]
