// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { API_ENDPOINTS, ApiError } from "./api";
import { fetchWithAuth } from "@/lib/auth";

export interface RoleSummary {
  role_id: string;
  role_name: string;
  description?: string;
  is_builtin: boolean;
  user_count: number;
  create_time?: string;
  update_time?: string;
}

export interface RoleDetail extends RoleSummary {
  permissions: string[];
  menus: string[];
  hidden_tabs?: string[];
}

export interface PermissionPoint {
  code: string;
  name_zh: string;
  name_en: string;
  description_zh: string;
  description_en: string;
  requires?: string[];
}

export interface PermissionResource {
  key: string;
  name_zh: string;
  name_en: string;
  description_zh: string;
  description_en: string;
  points: PermissionPoint[];
}

export interface PermissionPage {
  key: string;
  name_zh: string;
  name_en: string;
  route: string;
  fixed: boolean;
  resources: PermissionResource[];
}

export interface RoleUser {
  user_id: string;
  email?: string;
  display_name?: string;
  cas_username?: string | null;
  tenant_id?: string;
  roles: string[];
  group_ids: number[];
  role_names?: Record<string, string>;
}

async function parse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new ApiError(
      response.status,
      body.detail || body.message || "Request failed"
    );
  }
  return response.json();
}

export async function listRoles(
  tenantId: string,
  options?: {
    search?: string;
    roleType?: "all" | "builtin" | "custom";
    page?: number;
    pageSize?: number;
    sortBy?: "user_count" | "create_time" | "update_time";
    sortOrder?: "asc" | "desc";
  }
): Promise<{ data: RoleSummary[]; total: number }> {
  const response = await fetchWithAuth(API_ENDPOINTS.role.list, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      tenant_id: tenantId,
      search: options?.search || undefined,
      role_type: options?.roleType || "all",
      page: options?.page,
      page_size: options?.pageSize,
      sort_by: options?.sortBy || undefined,
      sort_order: options?.sortOrder || "asc",
    }),
  });
  const body = await parse<{ data: RoleSummary[]; total: number }>(response);
  return { data: body.data, total: body.total };
}

export async function getRoleDetail(
  roleId: string,
  tenantId: string
): Promise<RoleDetail> {
  const response = await fetchWithAuth(
    `${API_ENDPOINTS.role.detail(roleId)}?tenant_id=${encodeURIComponent(tenantId)}`
  );
  const body = await parse<{ data: RoleDetail }>(response);
  return body.data;
}

export async function createRole(payload: {
  tenant_id: string;
  role_name: string;
  description?: string;
  permissions?: string[];
  menus?: string[];
  hidden_tabs?: string[];
  user_ids?: string[];
}): Promise<RoleDetail> {
  const response = await fetchWithAuth(API_ENDPOINTS.role.create, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await parse<{ data: RoleDetail }>(response);
  return body.data;
}

export async function updateRole(
  roleId: string,
  payload: {
    tenant_id: string;
    role_name?: string;
    description?: string;
    permissions?: string[];
    menus?: string[];
    hidden_tabs?: string[];
  }
): Promise<RoleDetail> {
  const response = await fetchWithAuth(API_ENDPOINTS.role.update(roleId), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await parse<{ data: RoleDetail }>(response);
  return body.data;
}

export async function deleteRole(
  roleId: string,
  tenantId: string
): Promise<void> {
  const response = await fetchWithAuth(
    `${API_ENDPOINTS.role.detail(roleId)}?tenant_id=${encodeURIComponent(tenantId)}`,
    { method: "DELETE" }
  );
  await parse<unknown>(response);
}

export async function getRoleUsers(
  roleId: string,
  tenantId: string,
  page = 1,
  pageSize = 50,
  groupIds: number[] = []
): Promise<{ data: RoleUser[]; total: number }> {
  const params = new URLSearchParams({
    tenant_id: tenantId,
    page: String(page),
    page_size: String(pageSize),
  });
  groupIds.forEach((id) => params.append("group_ids", String(id)));
  const response = await fetchWithAuth(
    `${API_ENDPOINTS.role.users(roleId)}?${params}`
  );
  const body = await parse<{ data: RoleUser[]; total: number }>(response);
  return { data: body.data, total: body.total };
}

export interface RoleUserBindResult {
  bound: string[];
  skipped: string[];
  failed: { user_id: string; message: string }[];
}

export async function bindRoleUsers(
  roleId: string,
  tenantId: string,
  userIds: string[]
): Promise<RoleUserBindResult> {
  const response = await fetchWithAuth(API_ENDPOINTS.role.users(roleId), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tenant_id: tenantId, user_ids: userIds }),
  });
  const body = await parse<{ data: RoleUserBindResult }>(response);
  return body.data;
}

export async function unbindRoleUser(
  roleId: string,
  tenantId: string,
  userId: string
): Promise<void> {
  const response = await fetchWithAuth(
    `${API_ENDPOINTS.role.users(roleId)}/${encodeURIComponent(userId)}?tenant_id=${encodeURIComponent(tenantId)}`,
    { method: "DELETE" }
  );
  await parse<unknown>(response);
}

export async function getRoleOptions(tenantId: string): Promise<RoleSummary[]> {
  const response = await fetchWithAuth(
    `${API_ENDPOINTS.role.options}?tenant_id=${encodeURIComponent(tenantId)}`
  );
  const body = await parse<{ data: RoleSummary[] }>(response);
  return body.data;
}

export interface PermissionAction {
  code: string;
  name_zh: string;
  name_en: string;
}

export async function getPermissionCatalog(): Promise<{
  pages: PermissionPage[];
  actions: PermissionAction[];
}> {
  const response = await fetchWithAuth(API_ENDPOINTS.permissionCatalog);
  const body = await parse<{
    pages: PermissionPage[];
    actions: PermissionAction[];
  }>(response);
  return { pages: body.pages, actions: body.actions ?? [] };
}
