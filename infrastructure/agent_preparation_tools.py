# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve the portable tool catalog for an Agent's authorized configuration."""

from copy import deepcopy

from contracts.errors.exceptions import ValidationError

from infrastructure.knowledge_tool_parameters import knowledge_tool_name, storage_knowledge_params
from infrastructure.official_email_skill import EMAIL_OPERATIONS, validate_email_tool_parameters
from infrastructure.rdb.agent_tool_records import (
    read_agent_tools,
    read_tool_definitions,
)
from infrastructure.rdb.skill_execution_records import read_tool_skill_pairs
from infrastructure.resource_denylist import load_tool_denylist
from infrastructure.shared_tool_configuration import merge_shared_values
from infrastructure.skill_execution import merge_skill_tool_parameters
from infrastructure.workbench_skill_execution import workbench_tool_params


def merge_runtime_tool_records(
    explicit_tools: list[dict], bound_skill_pairs, read_definitions, *,
    use_snapshot_definitions: bool = False, shared_policy=None,
) -> list[dict]:
    """Merge enabled tools and skill dependencies with the original precedence rules."""
    explicit_tool_ids = {
        tool.get("tool_id")
        for tool in explicit_tools
        if tool.get("tool_id") is not None
    }

    dependencies: dict[int, list[tuple[str, dict, dict, set]]] = {}
    shared_mounts: dict[int, list[dict]] = {}
    for skill_instance, skill in bound_skill_pairs:
        if not skill:
            continue
        if use_snapshot_definitions and (shared := skill.get("shared_tool")):
            ids = [int(key) for key in shared["operations"]] if "operations" in shared else [shared["tool_id"]]
            for tool_id in ids:
                shared_mounts.setdefault(tool_id, []).append(skill)
            continue
        if skill_instance and skill_instance.get("uses_shared_tool_config"):
            tool_ids = skill.get("tool_ids") or []
            selected = skill_instance.get("selected_tool_ids")
            if selected is None and len(tool_ids) != 1 or (
                selected is not None and (not selected or len(selected) != len(set(selected))
                                          or not set(selected).issubset(tool_ids))
            ):
                raise ValidationError("Official Skill requires an enabled shared Tool binding")
            for tool_id in selected if selected is not None else tool_ids:
                matching = [tool for tool in explicit_tools if tool.get("tool_id") == tool_id]
                if len(matching) != 1:
                    raise ValidationError("Official Skill requires an enabled shared Tool binding")
                tool, = matching
                if (tool.get("source") != "local" or tool.get("is_available") is not True
                        or (skill.get("tenant_id") and skill["tenant_id"] != tool.get("author"))
                        or (shared_policy and (shared_policy.blocks_skill(skill.get("name"), skill.get("skill_id"))
                                               or shared_policy.blocks(tool.get("name"), tool_id)))):
                    raise ValidationError("Official Skill shared Tool is unavailable")
                merge_shared_values(tool, {}, {})
                if selected is not None:
                    if tool.get("name") not in EMAIL_OPERATIONS:
                        raise ValidationError("Unknown shared email operation")
                    validate_email_tool_parameters(tool, {})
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

    if shared_mounts:
        explicit_by_id = {}
        for tool in explicit_tools:
            tool_id = tool.get("tool_id")
            if tool_id in shared_mounts and tool_id in explicit_by_id:
                raise ValidationError("Ambiguous shared Tool binding")
            explicit_by_id[tool_id] = tool
        mounts = {}
        for tool_id, skills in shared_mounts.items():
            definition = next((tool for tool in skills[0]["tool_definitions"] if tool["tool_id"] == tool_id), None)
            if definition is None:
                raise ValidationError("Official Workbench Skill Tool definition is missing")
            base = explicit_by_id.get(tool_id)
            previous = ({parameter["name"]: parameter["default"] for parameter in base.get("params") or []
                         if parameter.get("default") is not None} if base is not None else None)
            values, changes = workbench_tool_params(definition, previous, skills)
            mounts[tool_id] = {
                **(base or definition),
                "params": [{**param, "default": values.get(param["name"], param.get("default"))}
                           for param in definition.get("params") or []],
                "workbench_temporary_fields": changes,
            }
        explicit_tools = [mounts.get(tool.get("tool_id"), tool) for tool in explicit_tools]
        explicit_tools.extend(tool for tool_id, tool in mounts.items() if tool_id not in explicit_tool_ids)

    implicit_tool_ids = set(dependencies) - shared_mounts.keys()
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
    pairs = read_tool_skill_pairs(agent_id, version_no, tenant_id)
    policy = load_tool_denylist(tenant_id) if any(instance.get("uses_shared_tool_config") for instance, _ in pairs) else None
    return merge_runtime_tool_records(
        read_agent_tools(agent_id, tenant_id, version_no=version_no), pairs, read_tool_definitions, shared_policy=policy,
    )


def merge_workbench_tool_records(explicit_tools: list[dict], skills: list[dict]) -> list[dict]:
    """Compile one frozen Workbench root's explicit bindings and Skill mounts."""
    definitions = [tool for skill in skills for tool in skill.get("tool_definitions") or []]
    return merge_runtime_tool_records(
        explicit_tools, ((None, skill) for skill in skills), lambda _: definitions, use_snapshot_definitions=True,
    )
