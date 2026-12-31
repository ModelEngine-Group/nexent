// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import dayjs from "dayjs";

import { roleLabelKey } from "@/lib/roles";
import type {
  PermissionPage,
  PermissionPoint,
  RoleSummary,
} from "@/services/roleService";

import { ROLE_NAME_MAX_LENGTH } from "./roleConstants";

/** Translation function shape shared by the role helpers. */
export type RoleTranslate = (key: string) => string;

/** Translation key for the first role-name problem, or null when valid. */
export function roleNameErrorKey(name: string): string | null {
  const trimmed = name.trim();
  if (!trimmed) return "tenantResources.roles.nameRequired";
  if (/[\u0000-\u001f<>]/.test(trimmed)) {
    return "tenantResources.roles.nameInvalid";
  }
  // Count characters the way the backend's Python length check does, so an
  // emoji does not use two of the 50 slots.
  if (Array.from(trimmed).length > ROLE_NAME_MAX_LENGTH) {
    return "tenantResources.roles.nameTooLong";
  }
  return null;
}

/** Action segment of a permission point code ("kb:view" -> "view"). */
export function pointAction(code: string): string {
  const index = code.indexOf(":");
  return index >= 0 ? code.slice(index + 1) : code;
}

/** Resource segment of a permission point code ("kb:view" -> "kb"). */
export function pointResource(code: string): string {
  const index = code.indexOf(":");
  return index >= 0 ? code.slice(0, index) : code;
}

const BUILTIN_NAME_KEYS: Record<string, string> = {
  ADMIN: "tenantResources.roles.builtin.admin",
  DEV: "tenantResources.roles.builtin.dev",
  USER: "tenantResources.roles.builtin.user",
  OPS: "tenantResources.roles.builtin.ops",
};

/** Localized name of a role; custom roles keep the name stored on the server. */
export function displayRoleName(role: RoleSummary, t: RoleTranslate): string {
  if (!role.is_builtin) return role.role_name;
  const key = BUILTIN_NAME_KEYS[role.role_id];
  return key ? t(key) : role.role_name;
}

export function formatRoleTimestamp(value: string | undefined): string {
  if (!value) return "-";
  const parsed = dayjs(value);
  return parsed.isValid() ? parsed.format("YYYY-MM-DD HH:mm") : value;
}

/** Display name of a role id held by a user row. */
export function roleNameFor(
  role: string,
  names: Record<string, string> | undefined,
  roleOptions: RoleSummary[]
): string {
  const builtinKey = roleLabelKey(role);
  if (builtinKey) return builtinKey;
  return (
    names?.[role] ??
    roleOptions.find((option) => option.role_id === role)?.role_name ??
    role
  );
}

const ERROR_KEYS: Record<string, string> = {
  "A user must keep at least one role": "tenantResources.roles.lastRole",
  "Role name is required": "tenantResources.roles.nameRequired",
  "Role name is too long": "tenantResources.roles.nameTooLong",
  "Role name contains invalid characters": "tenantResources.roles.nameInvalid",
  "Role name already exists": "tenantResources.roles.nameExists",
  "Custom role limit reached": "tenantResources.roles.limitReached",
  "Role is in use and cannot be deleted": "tenantResources.roles.inUse",
  "Built-in roles cannot be deleted": "tenantResources.roles.builtinLocked",
  "Built-in roles cannot be edited": "tenantResources.roles.builtinLocked",
  "Users must belong to the tenant": "tenantResources.roles.userTenantMismatch",
  "Validation failed": "tenantResources.roles.validationFailed",
};

/** Map a backend error message to its localized text when one is known. */
export function localizeError(message: string, t: RoleTranslate): string {
  const key = ERROR_KEYS[message];
  return key ? t(key) : message;
}

export interface CatalogIndex {
  pointByCode: Map<string, PermissionPoint>;
  pageByResourceKey: Map<string, PermissionPage>;
  pageByRoute: Map<string, PermissionPage>;
}

/** Lookup maps derived from the permission catalog. */
export function buildCatalogIndex(catalog: PermissionPage[]): CatalogIndex {
  const pointByCode = new Map<string, PermissionPoint>();
  const pageByResourceKey = new Map<string, PermissionPage>();
  const pageByRoute = new Map<string, PermissionPage>();
  catalog.forEach((pageDef) => {
    pageByRoute.set(pageDef.route, pageDef);
    pageDef.resources.forEach((resource) => {
      pageByResourceKey.set(resource.key, pageDef);
      resource.points.forEach((point) => pointByCode.set(point.code, point));
    });
  });
  return { pointByCode, pageByResourceKey, pageByRoute };
}

/**
 * Add hard prerequisites transitively. Unknown points are ignored because
 * they are not selectable.
 */
export function withDependencies(
  source: Iterable<string>,
  pointByCode: Map<string, PermissionPoint>
): Set<string> {
  const result = new Set(source);
  let changed = true;
  while (changed) {
    changed = false;
    [...result].forEach((code) => {
      pointByCode.get(code)?.requires?.forEach((dependency) => {
        if (pointByCode.has(dependency) && !result.has(dependency)) {
          result.add(dependency);
          changed = true;
        }
      });
    });
  }
  return result;
}

/** A page opens a menu when any of its non-"use" points is selected. */
export function pageHasMenuPoint(
  pageDef: PermissionPage,
  permissions: Set<string>
): boolean {
  return pageDef.resources.some((resource) =>
    [...permissions].some(
      (permission) =>
        permission.startsWith(`${resource.key}:`) &&
        !permission.endsWith(":use")
    )
  );
}

/**
 * Resource keys a page tab governs, mirroring the live tab layout. Hiding the
 * tab locks these resources on the left and clears their permissions. A tab
 * with no catalog resources (roles, configuration) maps to an empty list.
 */
export function tabResourceKeys(pageKey: string, tabKey: string): string[] {
  if (pageKey === "repository") {
    if (tabKey === "review") {
      return ["agent_market", "mcp_market", "skill_market"];
    }
    if (tabKey === "mcp" || tabKey === "skill") {
      return [tabKey];
    }
    return [`${tabKey}_market`];
  }
  if (pageKey === "resource") {
    const byTab: Record<string, string[]> = {
      users: ["user"],
      groups: ["group"],
      models: ["model"],
      knowledge: ["kb"],
      agents: ["agent"],
      memory: ["mem.tenant"],
      mcp: ["mcp"],
      skills: ["skill"],
      tags: ["tag_library"],
      invitations: ["tenant.invite"],
      apiKeys: ["api_key"],
    };
    return byTab[tabKey] ?? [];
  }
  return [];
}

/** Tab id ("<page key>.<tab key>") that governs a resource, when any. */
export function tabIdForResource(
  pageKey: string,
  resourceKey: string
): string | null {
  if (pageKey === "repository") {
    if (resourceKey.endsWith("_market")) {
      return `${pageKey}.${resourceKey.slice(0, -"_market".length)}`;
    }
    return `${pageKey}.${resourceKey}`;
  }
  if (pageKey === "resource") {
    const byResource: Record<string, string> = {
      user: "users",
      group: "groups",
      model: "models",
      kb: "knowledge",
      agent: "agents",
      "mem.tenant": "memory",
      mcp: "mcp",
      skill: "skills",
      tag_library: "tags",
      "tenant.invite": "invitations",
      api_key: "apiKeys",
    };
    const tab = byResource[resourceKey];
    return tab ? `${pageKey}.${tab}` : null;
  }
  return null;
}
