# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read the catalog definitions and enabled configuration for Agent preparation."""

from copy import deepcopy

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.errors.exceptions import ValidationError
from sqlalchemy import select

from tools.local.catalog import (
    apply_local_tool_descriptions,
    get_local_tools_description_zh,
)
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.mcp_execution_records import ToolInfo, ToolInstance
from infrastructure.rdb.orm import as_dict


def merge_tool_definition(tool_info: dict, tool_dict: dict, *, describe_local_tools=get_local_tools_description_zh):
    """Merge instance parameters and SDK input localization into the catalog descriptor."""
    # add tool params
    tool_params = deepcopy(tool_dict["params"])
    for ele in tool_params:
        param_name = ele["name"]
        instance_value = (tool_info.get("params") or {}).get(param_name)
        # Only set default if instance value is not None
        # This prevents null values from being saved to database and returned as defaults
        if instance_value is not None:
            ele["default"] = instance_value
    tool_dict["params"] = tool_params

    # Merge SDK parameter and input localization; tool descriptions come from the database.
    tool_name = tool_dict.get("name")
    if tool_dict.get("source") == "local":
        local_tool_descriptions = describe_local_tools()
        if tool_name in local_tool_descriptions:
            sdk_info = local_tool_descriptions[tool_name]
            apply_local_tool_descriptions(tool_dict, sdk_info)

            # Merge params description_zh from SDK
            for param in tool_params:
                if not param.get("description_zh"):
                    for sdk_param in sdk_info.get("params", []):
                        if sdk_param.get("name") == param.get("name"):
                            param["description_zh"] = sdk_param.get("description_zh")
                            break
    tool_info.update(tool_dict)
    return tool_info


def read_agent_tools(agent_id: int, tenant_id: str, *, version_no: int = 0) -> list[dict]:
    """Read live definitions for tool instances enabled on the selected Agent version."""
    statement = select(ToolInstance, ToolInfo).outerjoin(
        ToolInfo, (ToolInfo.tool_id == ToolInstance.tool_id) & (ToolInfo.delete_flag != "Y"),
    ).where(
        ToolInstance.agent_id == agent_id,
        ToolInstance.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
        ToolInstance.version_no == version_no,
        ToolInstance.delete_flag != "Y",
        ToolInstance.enabled.is_(True),
    )
    with get_db_session() as session:
        tools = []
        for instance, definition in session.execute(statement):
            if definition is None:
                raise ValidationError(f"Enabled tool {instance.tool_id} has no active definition.")
            tools.append(merge_tool_definition(as_dict(instance), as_dict(definition)))
        return tools


def read_tool_definitions(tool_ids: list[int]) -> list[dict]:
    """Read definitions for tool IDs obtained from an authorized skill binding."""
    if not tool_ids:
        return []
    with get_db_session() as session:
        return [as_dict(row) for row in session.scalars(select(ToolInfo).where(
            ToolInfo.tool_id.in_(tool_ids), ToolInfo.delete_flag != "Y",
        ))]



def read_managed_knowledge_tool(tenant_id: str, class_name: str) -> dict | None:
    """Read the available managed retrieval tool from this tenant's catalog."""
    tool = ToolInfo
    statement = select(tool).where(
        tool.author == tenant_id, tool.class_name == class_name, tool.is_available.is_(True),
        tool.delete_flag != "Y",
    ).order_by(tool.tool_id).limit(1)
    with get_db_session() as session:
        row = session.scalar(statement)
        return as_dict(row) if row is not None else None
