// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { getAuthHeaders } from "@/lib/auth";
import { API_ENDPOINTS, fetchWithErrorHandling } from "./api";

export type ResourceKind = "skill" | "tool";
export interface Release {
  id: number;
  number: number;
  parent: number | null;
  own: boolean;
  disabled: boolean;
  created: string;
  evolved: boolean;
  manual?: boolean;
}

export interface ToolText {
  description: string;
  parameters: Record<string, string>;
  display_zh?: Record<string, string>;
  display_en?: Record<string, string>;
}

export interface ResourceBinding {
  tool_text?: ToolText;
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
  tool_text?: ToolText;
  before: ResourceFields;
  after: ResourceFields;
  issue: string | null;
  token: string;
  overrides: Record<string, number>;
}

export async function resourceRequest<T>(
  agent: number,
  selection?: {
    action: "preview" | "apply";
    binding: ResourceBinding;
    version: Release;
    token?: string;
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
          })
        : undefined,
    }
  );
  return response.json();
}

export interface SkillRelease {
  id: number;
  number: number;
  parent?: number;
  created: string;
  origin: "manual" | "initial" | "evolved";
  files: Record<string, string>;
}

export interface SkillPackage {
  description: string;
  content: string;
  files: import("@/types/skill").SkillFileContent[];
}

export async function skillHistory(id: number): Promise<SkillRelease[]>;
export async function skillHistory(
  id: number,
  version: number
): Promise<SkillPackage>;
export async function skillHistory(id: number, version?: number) {
  const response = await fetchWithErrorHandling(
    API_ENDPOINTS.skills.versions(id, version),
    { headers: getAuthHeaders() }
  );
  return response.json();
}
