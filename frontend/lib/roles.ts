// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import type { User } from "@/types/auth";
import { USER_ROLES } from "@/const/auth";

const ROLE_LABEL_KEYS = new Map<string, string>([
  [USER_ROLES.SU, "user.role.superAdmin"],
  [USER_ROLES.ADMIN, "user.role.admin"],
  [USER_ROLES.DEV, "user.role.dev"],
  [USER_ROLES.USER, "user.role.user"],
  [USER_ROLES.OPS, "user.role.ops"],
  [USER_ROLES.ASSET_OWNER, "user.role.assetOwner"],
]);

const BUILTIN_ROLES = new Set<string>(Object.values(USER_ROLES));

/** i18n key for a built-in role; custom roles have no built-in key. */
export function roleLabelKey(role: string): string | null {
  return ROLE_LABEL_KEYS.get(role) ?? null;
}

/** Display name: built-in label key handled by the caller, custom name from the API. */
export function roleDisplayName(
  role: string,
  roleNames?: Record<string, string>
): string | null {
  if (BUILTIN_ROLES.has(role)) return null;
  return roleNames?.[role] ?? role;
}

export function localizedRoleLabel(
  role: string,
  names: Record<string, string> | undefined,
  translate: (key: string) => string
): string {
  const key = roleLabelKey(role);
  return key ? translate(key) : (names?.[role] ?? role);
}

type RoleInput =
  Pick<User, "role" | "roles"> | readonly string[] | string | null | undefined;

/**
 * Prefer the authoritative array; custom role ids are kept as-is.
 * A present empty array never restores legacy grants. Unknown role ids are no
 * longer treated as "no role": the backend validates them.
 */
export function effectiveRoles(value: RoleInput): string[] {
  const raw =
    typeof value === "string"
      ? [value]
      : Array.isArray(value)
        ? value
        : value
          ? ((value as User).roles ?? [(value as User).role])
          : [];
  if (!raw.length) return [];
  const roles = [...new Set<string>(raw.filter(Boolean))];
  if (
    roles.length > 1 &&
    roles.some((role) => role === "SU" || role === "ASSET_OWNER")
  )
    return [];
  return roles;
}

/** Compatibility export; new business code uses the named helpers below. */
export function hasRole(
  value: RoleInput,
  ...roles: readonly string[]
): boolean {
  return effectiveRoles(value).some((role) => roles.includes(role));
}

export function isSuperAdmin(value: RoleInput): boolean {
  return hasRole(value, "SU");
}

export function isTenantAdmin(value: RoleInput): boolean {
  return hasRole(value, "ADMIN", "SU");
}

export function isOperationsOnly(value: RoleInput): boolean {
  const roles = effectiveRoles(value);
  return roles.length === 1 && roles[0] === "OPS";
}

export function isOperationsOrSuperAdmin(value: RoleInput): boolean {
  return hasRole(value, "OPS", "SU");
}

export function isAssetOwner(value: RoleInput): boolean {
  return hasRole(value, "ASSET_OWNER");
}

/** Whether the ordinary USER role is among the roles (personal-capacity entries). */
export function isOrdinaryUser(value: RoleInput): boolean {
  return hasRole(value, "USER");
}

export function isSuOrAssetOwner(value: RoleInput): boolean {
  return hasRole(value, "SU", "ASSET_OWNER");
}

export function canAccessTenant(
  value: RoleInput,
  ownTenantId: string | null | undefined,
  targetTenantId: string | null | undefined
): boolean {
  if (isSuperAdmin(value)) return true;
  return Boolean(ownTenantId) && ownTenantId === targetTenantId;
}
