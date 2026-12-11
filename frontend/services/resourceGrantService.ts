// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fetchWithAuth } from "@/lib/auth";
import { API_ENDPOINTS } from "@/services/api";
import type {
  GrantConfig,
  GrantDraft,
  GrantPayload,
  GrantResourceType,
  GroupGrantResource,
} from "@/types/resourceGrant";

export function toGrantPayload({ scope, items }: GrantDraft): GrantPayload {
  return {
    scope,
    items: items.map(({ group_id, action }) => ({ group_id, action })),
  };
}

export const grantQueryKeys = {
  resource: (type: GrantResourceType, id?: string) => [
    "resource-grant",
    type,
    id,
  ],
  group: (tenantId?: string | null, groupId?: number) => [
    "grants-by-group",
    tenantId,
    groupId,
  ],
};

export async function getGrantConfig(
  type: GrantResourceType
): Promise<GrantConfig> {
  const response = await fetchWithAuth(API_ENDPOINTS.grants.config(type));
  return (await response.json()).data;
}

export async function getResourceGrants(
  type: GrantResourceType,
  id: string,
  tenantId?: string
): Promise<GrantDraft> {
  const response = await fetchWithAuth(API_ENDPOINTS.grants.list(type, id, tenantId));
  return (await response.json()).data;
}

export async function getGroupGrants(
  tenantId: string,
  groupId: number
): Promise<GroupGrantResource[]> {
  const response = await fetchWithAuth(
    API_ENDPOINTS.grants.byGroup(tenantId, groupId)
  );
  return (await response.json()).data;
}
