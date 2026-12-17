# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Build portable Agent tool descriptors from persisted, authorized resources."""

from copy import deepcopy
from typing import Any, Dict, Optional

from contracts.agentos import EvaluationAnalysisTool
from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from contracts.errors.exceptions import ValidationError
from contracts.tool import ToolParamsRequest
from nexent.core.agents.contracts.config import ToolConfig

from infrastructure.agent_preparation_analysis import prepare_analysis_tool
from infrastructure.agent_preparation_knowledge import prepare_knowledge_search
from infrastructure.agent_preparation_tools import read_runtime_tool_records
from infrastructure.knowledge_search import MANAGED_KNOWLEDGE_TOOL_CLASSES
from infrastructure.knowledge_tool_parameters import knowledge_tool_name, storage_knowledge_params
from infrastructure.local_tool_execution import (
    LOCAL_PARAMETER_OVERRIDES_METADATA, LOCAL_SDK_CLASS_NAMES,
    LOCAL_SEARCH_TUNING_FIELDS, LOCAL_SEARCH_TUNING_METADATA,
)
from infrastructure.mcp_execution import MCP_ARGUMENT_OVERRIDES
from infrastructure.shared_aidp_tool import SCOPED_SHARED_AIDP_CATALOG_ID, shared_aidp_parameters
from infrastructure.workbench_skill_execution import validate_workbench_overrides


def _normalize_tool_params_request(
    tool_params: Optional[ToolParamsRequest | Dict[str, Any]],
) -> ToolParamsRequest:
    """Normalize request-scoped tool parameter overrides into a ToolParamsRequest."""
    if tool_params is None:
        return ToolParamsRequest()
    if isinstance(tool_params, ToolParamsRequest):
        return tool_params
    if not isinstance(tool_params, dict):
        raise ValidationError("tool_params must be an object.")
    try:
        return ToolParamsRequest.model_validate(tool_params)
    except Exception as exc:
        raise ValidationError(f"Invalid tool_params payload: {exc}") from exc


def _get_agent_tool_overrides(
    tool_params: Optional[ToolParamsRequest],
    agent_name: Optional[str],
) -> Dict[str, Dict[str, Any]]:
    """Resolve tool overrides for a specific agent by its name."""
    if tool_params is None:
        return {}
    if not agent_name:
        return {}
    agent_override = tool_params.agents.get(agent_name)
    if agent_override is None:
        return {}
    return dict(agent_override.tools)


def _merge_tool_params(
    tool_record: Dict[str, Any],
    override_params: Optional[Dict[str, Any]],
    extra_params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Merge request overrides on top of tool instance defaults from DB.

    Args:
        tool_record: Tool configuration from database
        override_params: Request-scoped overrides from tool_params
        extra_params: Additional internal params not in DB schema (e.g., document_paths)

    Returns:
        Merged params dict with DB defaults, overrides, and extra params
    """
    merged_params: Dict[str, Any] = {}
    for param in tool_record.get("params", []):
        merged_params[param["name"]] = param.get("default")

    if override_params:
        canonical = knowledge_tool_name(tool_record.get("name"), tool_record.get("class_name"))
        try:
            merged_params.update(storage_knowledge_params(canonical, override_params))
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    # Extra params (e.g., internal access control params) always take precedence
    if extra_params:
        merged_params.update(extra_params)

    return merged_params


def compile_portable_tool_records(
    records: list[dict], *, agent_id: int, version_no: int, tenant_id: str, user_id: str,
    agent_name: str | None, language: str, tool_params: ToolParamsRequest | dict | None = None,
    runtime_knowledge_tools: list[dict] | None = None, authorized_knowledge_tools: dict | None = None,
) -> list[ToolConfig]:
    """Compile existing tools without creating model, storage, or vector clients."""
    overrides = _get_agent_tool_overrides(_normalize_tool_params_request(tool_params), agent_name)
    if runtime_knowledge_tools is not None:
        records = [
            tool for tool in records if tool.get("class_name") not in MANAGED_KNOWLEDGE_TOOL_CLASSES
        ] + [
            deepcopy(tool) for tool in runtime_knowledge_tools
            if tool.get("class_name") in MANAGED_KNOWLEDGE_TOOL_CLASSES
        ]

    tools = []
    seen = set()
    for record in records:
        class_name = record.get("class_name")
        source = record.get("source")
        name = record.get("name")
        identifier = name or class_name
        if identifier in SYSTEM_MANAGED_TOOL_NAMES:
            continue
        if identifier in seen:
            raise ValidationError(
                f"Duplicate tool identifier '{identifier}' found in agent '{agent_name or agent_id}'."
            )
        seen.add(identifier)
        override = overrides.get(name, overrides.get(class_name))
        if runtime_knowledge_tools is None or class_name not in MANAGED_KNOWLEDGE_TOOL_CLASSES:
            validate_workbench_overrides(record, override)
        scoped_knowledge = authorized_knowledge_tools is not None and class_name in MANAGED_KNOWLEDGE_TOOL_CLASSES
        if scoped_knowledge:
            grant = authorized_knowledge_tools.get((agent_id, version_no), {}).get(identifier)
            if grant is None:
                raise ValidationError("Agent knowledge configuration changed while preparing the run")
            try:
                override = {**(storage_knowledge_params(knowledge_tool_name(name, class_name), override) or {}), **grant}
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc

        shared_aidp = class_name == "AidpSearchTool"
        independent_aidp = class_name == "IndependentAidpSearchTool"
        effective_override = None if independent_aidp or (source == "langchain" and not shared_aidp) else override
        parameters = _merge_tool_params(record, effective_override)
        if class_name == "DeepSeekSearchTool":
            parameters.pop("localization", None)
            parameters.pop("max_content_chars", None)
            parameters["language"] = language
        if shared_aidp:
            parameters = shared_aidp_parameters(parameters)
        if independent_aidp and (not parameters.get("server_url") or not parameters.get("api_key")):
            raise ValidationError(
                "Independent AIDP search requires server_url and api_key in its tool configuration."
            )

        tool = ToolConfig(
            class_name=class_name, name=name, description=record.get("description"),
            description_zh=record.get("description_zh"), inputs=record.get("inputs"),
            output_type=record.get("output_type"), params=parameters, source=source, usage=record.get("usage"),
            origin_name=record.get("origin_name") if source == "mcp" else None,
        )
        if effective_override and source == "mcp":
            tool.metadata = {MCP_ARGUMENT_OVERRIDES: effective_override}
        elif effective_override and source == "local":
            canonical = LOCAL_SDK_CLASS_NAMES.get(class_name, name)
            key = (LOCAL_SEARCH_TUNING_METADATA
                   if effective_override.keys() <= LOCAL_SEARCH_TUNING_FIELDS.get(canonical, set())
                   else LOCAL_PARAMETER_OVERRIDES_METADATA)
            tool.metadata = {key: effective_override}
        if shared_aidp and (runtime_knowledge_tools is not None or scoped_knowledge):
            tool.metadata = {SCOPED_SHARED_AIDP_CATALOG_ID: record.get("tool_id")}

        if EvaluationAnalysisTool.for_class_name(class_name) is not None:
            if not prepare_analysis_tool(tool, tenant_id):
                raise ValidationError(f"Unsupported analysis tool configuration: {identifier}")
        elif class_name == "KnowledgeBaseSearchTool":
            paths = (override or {}).get("document_paths") or (overrides.get("knowledge_base_search") or {}).get("document_paths")
            if not prepare_knowledge_search(tool, user_id, tenant_id, paths):
                raise ValidationError(f"Unsupported knowledge search tool configuration: {identifier}")
            if record.get("tool_instance_id") and runtime_knowledge_tools is None:
                tool.metadata["prepared_knowledge_search"]["instance_id"] = record["tool_instance_id"]

        tools.append(tool)
    return tools


def prepare_bound_portable_tools(
    agent_id: int, version_no: int, *, tenant_id: str, user_id: str,
    agent_name: str | None, language: str,
) -> list[ToolConfig]:
    """Read and compile the enabled bindings for a native Agent version."""
    return compile_portable_tool_records(
        read_runtime_tool_records(agent_id, tenant_id, version_no),
        agent_id=agent_id, version_no=version_no, tenant_id=tenant_id, user_id=user_id,
        agent_name=agent_name, language=language,
    )
