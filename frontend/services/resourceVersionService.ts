// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { getAuthHeaders } from "@/lib/auth";
import { API_ENDPOINTS, fetchWithErrorHandling } from "./api";

export type ResourceKind = "skill" | "tool";
export interface Release {
  id: number;
  number: number;
  parent: number | null;
  own: boolean;
  shared: boolean;
  disabled: boolean;
  managed: boolean;
  references?: number;
  created: string;
  evolved: boolean;
}

export interface ResourceBinding {
  kind: ResourceKind;
  resource_id: number;
  binding_id: number;
  draft_id: number | null;
  live_id: number | null;
  name: string;
  revision: string;
  versions: Release[];
}

export type ResourceFields = Record<
  string,
  string | Record<string, string | number>
>;
export interface Preview {
  before: ResourceFields;
  after: ResourceFields;
  issue: string | null;
  token: string;
  overrides: Record<string, number>;
}

export type Decision =
  | "share"
  | "withdraw"
  | "disable"
  | "enable"
  | "apply"
  | "preview";

export async function resourceRequest<T>(
  agent: number,
  selection?: {
    action: Decision;
    binding: ResourceBinding;
    version: Release;
    token?: string;
    adopt?: string[];
  }
): Promise<T> {
  const response = await fetchWithErrorHandling(
    API_ENDPOINTS.agent.versions.resources(agent),
    {
      method: selection ? "POST" : "GET",
      headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
      body: selection
        ? JSON.stringify({
            kind: selection.binding.kind,
            binding_id: selection.binding.binding_id,
            revision: selection.binding.revision,
            action: selection.action,
            version_id: selection.version.id,
            token: selection.token,
            adopt: selection.adopt,
          })
        : undefined,
    }
  );
  return response.json();
}
