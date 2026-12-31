// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { RoleSummary } from "@/services/roleService";

/** Upper bound of custom roles per tenant, enforced by the backend. */
export const MAX_CUSTOM_ROLES = 50;

export const ROLE_PAGE_SIZE_OPTIONS = [10, 20, 50];
export const USER_PICKER_PAGE_SIZE = 10;
export const MEMBER_PAGE_SIZE_OPTIONS = [10, 20, 50];

export const ROLE_NAME_MAX_LENGTH = 50;
export const ROLE_DESCRIPTION_MAX_LENGTH = 200;

/** How long a permission added by dependency stays highlighted. */

export const ROLE_COLUMN_KEYS = [
  "role_name",
  "description",
  "type",
  "user_count",
  "create_time",
  "update_time",
  "actions",
] as const;
export type RoleColumnKey = (typeof ROLE_COLUMN_KEYS)[number];

export const DEFAULT_ROLE_COLUMNS: RoleColumnKey[] = [...ROLE_COLUMN_KEYS];
export const REQUIRED_ROLE_COLUMNS: RoleColumnKey[] = ["role_name"];

export const ROLE_COLUMN_LABEL_KEYS: Record<RoleColumnKey, string> = {
  role_name: "tenantResources.roles.roleName",
  description: "tenantResources.roles.description",
  type: "tenantResources.roles.type",
  user_count: "tenantResources.roles.memberCountShort",
  create_time: "tenantResources.roles.createTime",
  update_time: "tenantResources.roles.updateTime",
  actions: "common.actions",
};

/**
 * Default column widths in px. Every header fits its Chinese label on one
 * line at 14px (characters x 14 + 32px cell padding + room for the sorter or
 * filter icon), and the timestamps fit without ellipsis.
 */
export const INITIAL_ROLE_COLUMN_WIDTHS: Record<RoleColumnKey, number> = {
  role_name: 220,
  description: 240,
  type: 100,
  user_count: 110,
  create_time: 170,
  update_time: 170,
  actions: 150,
};

/** Narrowest width the drag handle allows for each column. */
export const MIN_ROLE_COLUMN_WIDTHS: Record<RoleColumnKey, number> = {
  role_name: 140,
  description: 120,
  type: 88,
  user_count: 88,
  create_time: 120,
  update_time: 120,
  actions: 120,
};

/**
 * Menus every role can see. They are not part of the permission catalog, so
 * the preview lists them from this table.
 */
export const FIXED_PREVIEW_MENUS = [
  {
    key: "workbench",
    labelKey: "tenantResources.roles.previewFixed.workbench",
  },
  {
    key: "agent-chat",
    labelKey: "tenantResources.roles.previewFixed.agentChat",
  },
  {
    key: "auto-task",
    labelKey: "tenantResources.roles.previewFixed.autoTask",
  },
] as const;

export type RoleTypeFilter = "all" | "builtin" | "custom";
export type RoleSortField = "user_count" | "create_time" | "update_time";
export type RoleSortOrder = "asc" | "desc";

/** How the role drawer was opened. Built-in roles always open in view mode. */
export type RoleDrawerMode = "create" | "edit" | "view";

/** Server-side query state of the role list. */
export interface RoleListParams {
  page: number;
  pageSize: number;
  keyword: string;
  roleType: RoleTypeFilter;
  sortBy?: RoleSortField;
  sortOrder: RoleSortOrder;
}

export const INITIAL_ROLE_LIST_PARAMS: RoleListParams = {
  page: 1,
  pageSize: 10,
  keyword: "",
  roleType: "all",
  sortBy: undefined,
  sortOrder: "asc",
};

/** Unsaved state of the role being created or edited. */
export interface RoleDraft {
  name: string;
  description: string;
  permissions: Set<string>;
  /** Routes of the catalog menus the role can see. */
  menus: Set<string>;
  /**
   * Routes the administrator hid in the preview. Hiding a menu clears the
   * permissions of its page and locks the group, so a hidden menu never keeps
   * permissions the role cannot reach. Only set within one editing session;
   * the saved role stores the absence of the route and of the points.
   */
  hiddenMenus: Set<string>;
  /** Tab ids ("<page key>.<tab key>") hidden inside a visible menu. */
  hiddenTabs: Set<string>;
}

export function createEmptyDraft(): RoleDraft {
  return {
    name: "",
    description: "",
    permissions: new Set(),
    menus: new Set(),
    hiddenMenus: new Set(),
    hiddenTabs: new Set(),
  };
}

/** True when the role id follows the custom role pattern (R + digits). */
export function isCustomRoleId(roleId: string): boolean {
  return roleId.startsWith("R");
}

export function canEditRole(role: RoleSummary, readOnly: boolean): boolean {
  return !readOnly && !role.is_builtin;
}

export function canDeleteRole(role: RoleSummary, readOnly: boolean): boolean {
  return !readOnly && !role.is_builtin;
}

/**
 * DEV and USER are the built-in roles whose permission points are editable in
 * a copy; ADMIN and OPS only have system-managed functions.
 */
export function canCopyRole(role: RoleSummary, readOnly: boolean): boolean {
  return (
    !readOnly &&
    (!role.is_builtin || role.role_id === "DEV" || role.role_id === "USER")
  );
}
