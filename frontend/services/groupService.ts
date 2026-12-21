// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { API_ENDPOINTS, ApiError } from "./api";
import { fetchWithAuth } from "@/lib/auth";
import type { User } from "./userService";

// Types
export interface Group {
  group_id: number;
  group_name: string;
  group_description?: string;
  tenant_id?: string;
  created_by?: string;
  created_at?: string;
  updated_at?: string;
  user_count?: number;
  /** Distinct members of the group and all its descendants (backend roll-up). */
  subtree_user_count?: number;
  parent_group_id?: number | null;
  group_path?: string | null;
}

export interface CreateGroupRequest {
  group_name: string;
  group_description?: string;
  parent_group_id?: number | null;
  user_ids?: string[];
}

export interface UpdateGroupRequest {
  group_name?: string;
  group_description?: string;
}

export interface GroupListResponse {
  data: Group[];
  pagination?: {
    page: number;
    page_size: number;
    total: number;
    total_pages: number;
  };
  total?: number;
  message: string;
}

export interface GroupDetailResponse {
  data: Group;
  message: string;
}

export interface GroupMembersResponse {
  data: User[];
}

export interface CreateGroupResponse {
  data: Group;
  message: string;
}

export interface GroupTreeResponse {
  data: Group[];
  total: number;
  message: string;
}

export interface MoveGroupResponse {
  data: {
    group_id: number;
    parent_group_id: number | null;
    group_path: string | null;
    updated_count: number;
  };
  message: string;
}

export type GroupDeleteRejectionReason = "HAS_CHILDREN" | "HAS_MEMBERS";

/** Result of a cascade batch delete: every removed group and unbound membership. */
export interface BatchDeleteGroupsResult {
  deleted_group_ids: number[];
  deleted_count: number;
  unbound_member_count: number;
  requested_count: number;
}

/**
 * Authoritative server-side impact of a cascade delete (read-only preview).
 *
 * The server collects the whole active subtrees of the requested roots with
 * the same de-duplicated union the delete itself uses, so these numbers are
 * the actual deletion scope, not an estimate from a possibly stale local tree.
 */
export interface GroupDeleteImpact {
  /** De-duplicated active roots that would be deleted. */
  selected_count: number;
  /** Groups below the selected roots that would be deleted with them. */
  descendant_count: number;
  /** Active membership rows of the whole subtree, counted per binding. */
  member_binding_count: number;
  /**
   * Every group the cascade removes (roots included), in the same stable order
   * the delete reports. Older backends omit it; callers then fall back to the
   * counts. Comparing this set catches a scope change even when the counts coincide.
   */
  group_ids?: number[];
  /** Names of the selected roots, shallowest first. */
  group_names: string[];
  /** Up to 8 descendant names, shallowest first. */
  descendant_names: string[];
  /** Up to 5 member display names sampled from the subtree. */
  member_names: string[];
}

/**
 * Whether two previews describe the same deletion scope.
 *
 * The binding count must match, and — when both previews carry the group ID
 * list — the exact set of groups must match too: moving an empty child out and
 * another empty child in leaves the counts identical while the deletion set
 * differs, which the IDs catch and the counts cannot. Previews without the ID
 * list (older backends) fall back to the descendant count.
 */
export function isSameDeletionScope(
  a: GroupDeleteImpact,
  b: GroupDeleteImpact
): boolean {
  if (a.member_binding_count !== b.member_binding_count) return false;
  if (a.group_ids && b.group_ids) {
    const setA = new Set(a.group_ids);
    const setB = new Set(b.group_ids);
    if (setA.size !== setB.size) return false;
    for (const id of setA) {
      if (!setB.has(id)) return false;
    }
    return true;
  }
  return a.descendant_count === b.descendant_count;
}

/** Per-group outcome of a batch move; failures carry the backend reason. */
export interface BatchMoveGroupsResult {
  moved: { group_id: number; updated_count: number }[];
  failed: { group_id: number; reason: string }[];
  moved_count: number;
  failed_count: number;
}

/**
 * Structured delete rejection (HTTP 400) carrying the backend reason payload
 * so the UI can localize the message instead of parsing a detail string.
 *
 * `reason` keeps the historical primary-blocker rule (HAS_CHILDREN wins).
 * `childCount`/`memberCount`/`memberNames` carry the full picture when the
 * backend reports both blockers at once; older backends omit childCount.
 */
export class GroupDeleteRejectionError extends ApiError {
  constructor(
    public reason: GroupDeleteRejectionReason,
    message: string,
    public memberCount?: number,
    public memberNames?: string[],
    public childCount?: number
  ) {
    super(400, message);
    this.name = "GroupDeleteRejectionError";
  }
}

/**
 * Structured scope conflict (HTTP 409) raised when the cascade's collected
 * targets differ from the scope the caller confirmed. The dialog refreshes its
 * preview and asks for a fresh confirmation instead of treating this as a failure.
 */
export class GroupDeleteScopeChangedError extends ApiError {
  constructor(
    message: string,
    public groupIds?: number[],
    public memberBindingCount?: number
  ) {
    super(409, message);
    this.name = "GroupDeleteScopeChangedError";
  }
}

/**
 * Fetch the full group tree of a tenant as a flat list ordered by creation
 * time; each row carries parent_group_id, group_path, direct user_count and
 * the deduplicated subtree_user_count.
 */
export async function fetchGroupTree(tenantId: string): Promise<Group[]> {
  try {
    const response = await fetchWithAuth(API_ENDPOINTS.groups.tree, {
      method: "POST",
      body: JSON.stringify({ tenant_id: tenantId }),
    });

    const result: GroupTreeResponse = await response.json();
    return result.data || [];
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to fetch group tree");
  }
}

/**
 * Move a group under a new parent; explicit null moves it to top level.
 * The whole active subtree moves with it; permissions are unaffected.
 */
export async function moveGroup(
  groupId: number,
  parentGroupId: number | null
): Promise<MoveGroupResponse["data"]> {
  try {
    const response = await fetchWithAuth(API_ENDPOINTS.groups.move(groupId), {
      method: "PUT",
      body: JSON.stringify({ parent_group_id: parentGroupId }),
    });

    const result: MoveGroupResponse = await response.json();
    return result.data;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to move group");
  }
}

/**
 * List groups for a specific tenant with pagination
 * If page and pageSize are not provided, returns all groups
 */
export async function listGroups(
  tenantId: string,
  page?: number,
  pageSize?: number,
  search?: string
): Promise<{ groups: Group[]; total: number; totalPages?: number }> {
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
    if (search?.trim()) requestBody.search = search.trim();

    // Use backend's /groups/list endpoint with tenant_id in request body
    const response = await fetchWithAuth(API_ENDPOINTS.groups.list, {
      method: "POST",
      body: JSON.stringify(requestBody),
    });

    const result: GroupListResponse = await response.json();
    return {
      groups: result.data,
      total: result.pagination?.total || result.total || 0,
      totalPages: result.pagination?.total_pages,
    };
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to fetch groups");
  }
}

/**
 * Get group details by group ID
 */
export async function getGroup(groupId: number): Promise<Group> {
  try {
    const response = await fetchWithAuth(API_ENDPOINTS.groups.detail(groupId), {
      method: "GET",
    });

    const result: GroupDetailResponse = await response.json();
    return result.data;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to fetch group details");
  }
}

/**
 * Get group members
 */
export async function getGroupMembers(groupId: number): Promise<User[]> {
  try {
    const response = await fetchWithAuth(
      API_ENDPOINTS.groups.members(groupId),
      {
        method: "GET",
      }
    );

    const result: GroupMembersResponse = await response.json();
    return result.data || [];
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to fetch group members");
  }
}

/**
 * Create a new group in a tenant
 */
export async function createGroup(
  tenantId: string,
  payload: CreateGroupRequest
): Promise<Group> {
  try {
    const response = await fetchWithAuth(API_ENDPOINTS.groups.create, {
      method: "POST",
      body: JSON.stringify({
        tenant_id: tenantId,
        ...payload,
      }),
    });

    const result: CreateGroupResponse = await response.json();
    return result.data;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to create group");
  }
}

/**
 * Update group information
 */
export async function updateGroup(
  groupId: number,
  payload: UpdateGroupRequest
): Promise<void> {
  try {
    await fetchWithAuth(API_ENDPOINTS.groups.update(groupId), {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to update group");
  }
}

/**
 * Delete a group. Structured 400 rejections (HAS_CHILDREN / HAS_MEMBERS) are
 * surfaced as GroupDeleteRejectionError with the backend payload preserved.
 */
export async function deleteGroup(groupId: number): Promise<void> {
  try {
    await fetchWithAuth(API_ENDPOINTS.groups.delete(groupId), {
      method: "DELETE",
    });
  } catch (error) {
    if (error instanceof ApiError) {
      const payload = error.payload;
      const reason = payload?.reason;
      if (reason === "HAS_CHILDREN" || reason === "HAS_MEMBERS") {
        throw new GroupDeleteRejectionError(
          reason,
          typeof payload?.message === "string"
            ? payload.message
            : error.message,
          typeof payload?.member_count === "number"
            ? payload.member_count
            : undefined,
          Array.isArray(payload?.member_names)
            ? payload.member_names.filter(
                (name): name is string => typeof name === "string"
              )
            : undefined,
          typeof payload?.child_count === "number"
            ? payload.child_count
            : undefined
        );
      }
      throw error;
    }
    throw new ApiError(500, "Failed to delete group");
  }
}

/**
 * Add user to group
 */
export async function addUserToGroup(
  groupId: number,
  userId: string
): Promise<void> {
  try {
    await fetchWithAuth(API_ENDPOINTS.groups.addMember(groupId), {
      method: "POST",
      body: JSON.stringify({ user_id: userId }),
    });
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to add user to group");
  }
}

/** One membership outcome of POST /groups/members/batch (1 user -> N groups). */
export interface AddUserToGroupsResultItem {
  group_id: number;
  user_id: string;
  group_user_id?: number;
  already_member?: boolean;
  /** Present instead of the membership fields when that one group failed. */
  error?: string;
  /** Present when the failure is a resource limit: its error code and details. */
  code?: string;
  details?: Record<string, unknown> | null;
}

/**
 * Add one user to several groups in a single call.
 *
 * The endpoint is user-centric (1 user -> N groups), so callers that selected
 * many users loop over this. Per-group failures are reported as `error` rows
 * rather than aborting the whole call, matching the backend's partial-success
 * semantics.
 */
export async function addUserToGroups(
  userId: string,
  groupIds: number[]
): Promise<AddUserToGroupsResultItem[]> {
  try {
    const response = await fetchWithAuth(API_ENDPOINTS.groups.batchAddMembers, {
      method: "POST",
      body: JSON.stringify({ user_id: userId, group_ids: groupIds }),
    });

    const result = await response.json();
    return result.data ?? [];
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to add user to groups");
  }
}

/**
 * Remove user from group
 */
export async function removeUserFromGroup(
  groupId: number,
  userId: string
): Promise<void> {
  try {
    await fetchWithAuth(API_ENDPOINTS.groups.removeMember(groupId, userId), {
      method: "DELETE",
    });
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to remove user from group");
  }
}

/** Optional confirmed scope sent with a cascade delete so the server can refuse a changed scope. */
export interface BatchDeleteGroupsOptions {
  /** The whole subtree group IDs (roots included) the caller confirmed. */
  expectedGroupIds?: number[];
  /** The member binding count the caller confirmed. */
  expectedMemberBindingCount?: number;
}

/**
 * Delete several groups at once, cascading into their whole active subtrees.
 *
 * Unlike the single-group delete this never rejects a group for still having
 * children or members: the caller explicitly asked for a cascade, so
 * descendants are removed and their memberships unbound in one transaction.
 * The response lists every removed group so the UI can state exactly what went.
 *
 * When the caller passes the scope it confirmed, the server re-validates it
 * under the tenant lock; a changed scope surfaces as GroupDeleteScopeChangedError
 * (HTTP 409) so the dialog can refresh and re-confirm rather than fail.
 */
export async function batchDeleteGroups(
  groupIds: number[],
  options?: BatchDeleteGroupsOptions
): Promise<BatchDeleteGroupsResult> {
  try {
    const body: Record<string, unknown> = { group_ids: groupIds };
    if (options?.expectedGroupIds !== undefined) {
      body.expected_group_ids = options.expectedGroupIds;
    }
    if (options?.expectedMemberBindingCount !== undefined) {
      body.expected_member_binding_count = options.expectedMemberBindingCount;
    }
    const response = await fetchWithAuth(API_ENDPOINTS.groups.batchDelete, {
      method: "POST",
      body: JSON.stringify(body),
    });

    const result = await response.json();
    return result.data;
  } catch (error) {
    if (error instanceof ApiError) {
      const payload = error.payload;
      if (payload?.reason === "SCOPE_CHANGED") {
        throw new GroupDeleteScopeChangedError(
          typeof payload?.message === "string"
            ? payload.message
            : error.message,
          Array.isArray(payload?.group_ids)
            ? payload.group_ids.filter(
                (id): id is number => typeof id === "number"
              )
            : undefined,
          typeof payload?.member_binding_count === "number"
            ? payload.member_binding_count
            : undefined
        );
      }
      throw error;
    }
    throw new ApiError(500, "Failed to delete groups");
  }
}

/**
 * Preview the cascade impact of deleting several groups without deleting.
 *
 * Read-only and authoritative: the server counts the whole active subtrees
 * and their member bindings. Confirmation dialogs use it on open and again
 * immediately before executing, so a stale local tree never understates the
 * scope an administrator confirms.
 */
export async function previewGroupsDeletion(
  groupIds: number[]
): Promise<GroupDeleteImpact> {
  try {
    const response = await fetchWithAuth(API_ENDPOINTS.groups.deleteImpact, {
      method: "POST",
      body: JSON.stringify({ group_ids: groupIds }),
    });

    const result = await response.json();
    return result.data;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to preview group deletion impact");
  }
}

/**
 * Move several groups under one new parent; explicit null moves them to top
 * level. Groups that the backend rejects are reported in `failed` instead of
 * aborting the whole batch.
 */
export async function batchMoveGroups(
  groupIds: number[],
  parentGroupId: number | null
): Promise<BatchMoveGroupsResult> {
  try {
    const response = await fetchWithAuth(API_ENDPOINTS.groups.batchMove, {
      method: "PUT",
      body: JSON.stringify({
        group_ids: groupIds,
        parent_group_id: parentGroupId,
      }),
    });

    const result = await response.json();
    return result.data;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to move groups");
  }
}

/**
 * Update group members by setting the exact list of users.
 *
 * This replaces the whole member list of the group. It must not be used to
 * remove a selection: the callers only know the members they saw earlier, so
 * a member added since then would be removed and one removed since then
 * added back. Use removeGroupMembers for that.
 */
export async function updateGroupMembers(
  groupId: number,
  userIds: string[]
): Promise<{
  added_count: number;
  removed_count: number;
  total_members: number;
}> {
  try {
    const response = await fetchWithAuth(
      API_ENDPOINTS.groups.members(groupId),
      {
        method: "PUT",
        body: JSON.stringify({ user_ids: userIds }),
      }
    );

    const result = await response.json();
    return result.data;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to update group members");
  }
}

/** Result of removing several selected members from one group. */
export interface BatchRemoveGroupMembersResult {
  group_id: number;
  /** Memberships that ended. A selected user who was no longer a member is not counted. */
  removed_count: number;
  /** Distinct users the request named. */
  requested_count: number;
}

/**
 * Remove the selected members from a group in a single call.
 *
 * Only the selected user IDs are sent, so the members of the group that the
 * caller did not select are neither read nor changed by this request.
 */
export async function removeGroupMembers(
  groupId: number,
  userIds: string[]
): Promise<BatchRemoveGroupMembersResult> {
  try {
    const response = await fetchWithAuth(
      API_ENDPOINTS.groups.batchRemoveMembers(groupId),
      {
        method: "POST",
        body: JSON.stringify({ user_ids: userIds }),
      }
    );

    const result = await response.json();
    return result.data;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to remove group members");
  }
}

/**
 * Get tenant's default group ID
 */
export async function getTenantDefaultGroupId(
  tenantId: string
): Promise<number | null> {
  try {
    const response = await fetchWithAuth(
      API_ENDPOINTS.groups.default(tenantId),
      {
        method: "GET",
      }
    );

    const result = await response.json();
    return result.data?.default_group_id || null;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(500, "Failed to get tenant default group");
  }
}
