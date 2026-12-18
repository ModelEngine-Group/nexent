# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Register backend-owned planning tools on the existing local MCP surface."""

from fastmcp import FastMCP

from tool_collection.mcp.plan_tools import (
    CreatePlanTool,
    UpdatePlanTool,
    create_plan,
    update_plan,
)

plan_mcp_service = FastMCP("plan")
plan_mcp_service.tool(
    create_plan, name="create_plan", description=CreatePlanTool.description, meta={"nexent_internal": True}
)
plan_mcp_service.tool(
    update_plan, name="update_plan", description=UpdatePlanTool.description, meta={"nexent_internal": True}
)
