# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve the portable tool catalog for an Agent's authorized configuration."""

from copy import deepcopy

from contracts.errors.exceptions import ValidationError

from infrastructure.knowledge_tool_parameters import knowledge_tool_name, storage_knowledge_params
from infrastructure.rdb.agent_tool_records import (
    read_agent_tools,
    read_tool_definitions,
)
from infrastructure.rdb.skill_execution_records import read_tool_skill_pairs
from infrastructure.skill_execution import merge_skill_tool_parameters


def merge_runtime_tool_records(
    explicit_tools: list[dict], bound_skill_pairs, read_definitions, *, use_snapshot_definitions: bool = False,
) -> list[dict]:
    """Merge enabled tools and skill dependencies with the original precedence rules."""
    explicit_tool_ids = {
        tool.get("tool_id")
        for tool in explicit_tools
        if tool.get("tool_id") is not None
    }

    dependencies: dict[int, list[tuple[str, dict, dict, set]]] = {}
    for skill_instance, skill in bound_skill_pairs:
        if not skill:
            continue
        defaults = skill.get("config_values") or {}
        instance = {} if use_snapshot_definitions else skill_instance.get("config_values") or {}
        skill_name = skill.get("name") or str(skill.get("skill_id"))
        for tool_id in skill.get("tool_ids") or []:
            if tool_id in explicit_tool_ids:
                continue
            runtime_definition = next(
                (
                    item
                    for item in skill.get("tool_definitions") or []
                    if item.get("tool_id") == tool_id
                ),
                {},
            )
            runtime_parameter_names = {
                param.get("name") for param in runtime_definition.get("params") or []
            }
            dependencies.setdefault(tool_id, []).append((skill_name, defaults, instance, runtime_parameter_names))

    implicit_tool_ids = set(dependencies)
    if not implicit_tool_ids:
        return explicit_tools

    implicit_definitions = read_definitions(sorted(implicit_tool_ids))
    definitions_by_id = {tool.get("tool_id"): tool for tool in implicit_definitions}
    missing_tool_ids = implicit_tool_ids - set(definitions_by_id)
    if missing_tool_ids:
        raise ValidationError(
            f"Enabled skills require missing tools: {sorted(missing_tool_ids)}"
        )

    implicit_tools = []
    for tool_id in sorted(implicit_tool_ids):
        tool = deepcopy(definitions_by_id[tool_id])
        if tool.get("is_available") is False:
            raise ValidationError(
                f"Enabled skills require unavailable tool '{tool.get('name') or tool_id}'."
            )
        canonical = knowledge_tool_name(tool.get("name"), tool.get("class_name")) if tool.get("source") == "local" else None
        contributions = []
        for skill_name, defaults, instance, parameter_names in dependencies[tool_id]:
            try:
                config = {
                    **storage_knowledge_params(canonical, defaults),
                    **storage_knowledge_params(canonical, instance),
                }
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            contributions.append((skill_name, {
                name: value for name, value in config.items()
                if not use_snapshot_definitions or name in parameter_names
            }))
        configured_values = merge_skill_tool_parameters(tool_id, contributions)
        for param in tool.get("params") or []:
            param_name = param.get("name")
            if param_name in configured_values:
                param["default"] = configured_values[param_name]
        implicit_tools.append(tool)

    return explicit_tools + implicit_tools


def read_runtime_tool_records(agent_id: int, tenant_id: str, version_no: int = 0) -> list[dict]:
    return merge_runtime_tool_records(
        read_agent_tools(agent_id, tenant_id, version_no=version_no),
        read_tool_skill_pairs(agent_id, version_no, tenant_id),
        read_tool_definitions,
    )
