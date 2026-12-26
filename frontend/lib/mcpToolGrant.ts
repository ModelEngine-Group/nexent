// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Tool } from "@/types/agentConfig";

/**
 * Whether the user holds no grant for the MCP service a tool belongs to.
 * The tool list sets it; such a tool cannot be added to an Agent.
 */
export const isMcpGrantMissing = (
  tool: Pick<Tool, "mcp_grant_missing">
): boolean => tool.mcp_grant_missing === true;

/**
 * The warning shown before a selected tool is removed when the user could not
 * add it again afterwards. `null` when the tool can simply be removed.
 */
export const getToolRemovalWarningKey = (tool: Tool): string | null => {
  if (tool.blocked_by_denylist) return "resourceDenylist.removeWarning";
  if (isMcpGrantMissing(tool)) return "toolPool.mcpGrantMissingRemoveWarning";
  return null;
};
