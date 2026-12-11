// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export const RESOURCE_REPOSITORY_PERMISSION_ROUTE = "/resource-space";
export const RESOURCE_REPOSITORY_TABS = [
  "agent",
  "mcp",
  "skill",
  "review",
] as const;
export const RESOURCE_TYPES = ["agent", "mcp", "skill"] as const;
export const REPOSITORY_OWNERSHIP_FILTERS = [
  "all",
  "created",
  "others",
] as const;
export const REPOSITORY_DEPLOYMENT_FILTERS = [
  "all",
  "remote_link",
  "container",
  "api",
] as const;

export const RESOURCE_REPOSITORY_DETAIL_DRAWER_WIDTH = 800;
export const RESOURCE_REPOSITORY_EDIT_DRAWER_WIDTH = 1180;
