// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { API_ENDPOINTS, ApiError } from "./api";
import { fetchWithAuth } from "@/lib/auth";

// Types
export interface User {
  id: string;
  username: string;
  display_name?: string;
  cas_username?: string | null;
  role: string;
  roles?: string[];
  role_names?: Record<string, string>;
  group_names?: string[];
  group_ids?: number[];
  email?: string;
  tenant_id?: string;
  created_at?: string;
  updated_at?: string;
}

export interface UpdateUserRequest {
  roles?: string[];
  role?: string;
}

export interface UserListResponse {
  data: User[];
  total?: number; // Root-level total for non-paginated responses
  pagination?: {
    page: number;
    page_size: number;
    total: number;
    total_pages: number;
  };
  message: string;
}

export interface UserDetailResponse {
  data: User;
  message: string;
}

export interface CreateUserResponse {
  data: User;
  message: string;
}

/**
 * List users for a specific tenant
 * If page and pageSize are not provided, returns all users
 */
export async function listUsers(
  tenantId: string | null,
  page?: number,
  pageSize?: number,
  filters?: { search?: string; roles?: string[]; groupIds?: number[] }
): Promise<{ users: User[]; total: number; totalPages?: number }> {
  if (!tenantId) return { users: [], total: 0 };

  try {
    const requestBody: any = {
      tenant_id: tenantId,
      sort_by: "created_at",
      sort_order: "desc",
    };

    // Only include pagination parameters if both are provided
    if (page !== undefined && pageSize !== undefined) {
      requestBody.page = page;
      requestBody.page_size = pageSize;
    }
    if (filters?.search?.trim()) requestBody.search = filters.search.trim();
    if (filters?.roles?.length) requestBody.roles = filters.roles;
    if (filters?.groupIds?.length) requestBody.group_ids = filters.groupIds;

    const response = await fetchWithAuth(API_ENDPOINTS.users.list, {
      method: "POST",
      body: JSON.stringify(requestBody),
    });

    const result: UserListResponse = await response.json();
    return {
      users: result.data,
      // Support both paginated (pagination.total) and non-paginated (root total) responses
      total: result.pagination?.total ?? result.total ?? 0,
      totalPages: result.pagination?.total_pages,
    };
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to fetch users");
  }
}

/**
 * Get user details by user ID
 */
export async function getUser(userId: string): Promise<User> {
  try {
    const response = await fetchWithAuth(API_ENDPOINTS.users.detail(userId), {
      method: "GET",
    });

    const result: UserDetailResponse = await response.json();
    return result.data;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to fetch user details");
  }
}

/**
 * Update user information
 */
export async function updateUser(
  userId: string,
  payload: UpdateUserRequest
): Promise<User> {
  try {
    const response = await fetchWithAuth(API_ENDPOINTS.users.update(userId), {
      method: "PUT",
      body: JSON.stringify(payload),
    });

    const result: UserDetailResponse = await response.json();
    return result.data;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to update user");
  }
}

/**
 * Delete a user (soft delete)
 */
export async function deleteUser(userId: string): Promise<void> {
  try {
    await fetchWithAuth(API_ENDPOINTS.users.delete(userId), {
      method: "DELETE",
    });
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to delete user");
  }
}

export interface AssignableRoles {
  grantable_roles: string[];
  revocable_roles: string[];
  locked_roles: string[];
  reasons: Record<string, string>;
}
export async function getAssignableRoles(
  userId: string
): Promise<AssignableRoles> {
  const response = await fetchWithAuth(
    API_ENDPOINTS.users.assignableRoles(userId)
  );
  return (await response.json()).data;
}

export interface UserDeletionPreview {
  user_count: number;
  personal_kb_owner_count: number | null;
  personal_kb_count: number | null;
  personal_knowledge_bases?:
    | {
        owner_id: string;
        knowledge_bases: { id: string; name: string }[];
      }[]
    | null;
}

export async function previewUserDeletion(
  tenantId: string,
  userIds: string[]
): Promise<UserDeletionPreview> {
  const response = await fetchWithAuth(API_ENDPOINTS.users.batchDeletePreview, {
    method: "POST",
    body: JSON.stringify({ tenant_id: tenantId, user_ids: userIds }),
  });
  return (await response.json()).data;
}

export async function deleteUsers(
  tenantId: string,
  userIds: string[]
): Promise<void> {
  await fetchWithAuth(API_ENDPOINTS.users.batchDelete, {
    method: "POST",
    body: JSON.stringify({ tenant_id: tenantId, user_ids: userIds }),
  });
}

export async function verifyPasswordReset(
  userId: string,
  password: string
): Promise<string> {
  const response = await fetchWithAuth(
    API_ENDPOINTS.users.passwordReset(userId, "verify"),
    {
      method: "POST",
      body: JSON.stringify({ password }),
    }
  );
  return (await response.json()).data.proof;
}

export async function generateResetPassword(
  userId: string,
  proof: string
): Promise<string> {
  const response = await fetchWithAuth(
    API_ENDPOINTS.users.passwordReset(userId, "generate"),
    {
      method: "POST",
      body: JSON.stringify({ proof }),
    }
  );
  return (await response.json()).data.password;
}

export async function resetUserPassword(
  userId: string,
  proof: string,
  password: string
): Promise<string> {
  const response = await fetchWithAuth(
    API_ENDPOINTS.users.passwordReset(userId),
    {
      method: "POST",
      body: JSON.stringify({ proof, password }),
    }
  );
  return (await response.json()).data.password;
}
