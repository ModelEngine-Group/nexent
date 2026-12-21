// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { getAuthHeaders } from "@/lib/auth";
import type {
  SandboxNetworkAllowlist,
  SandboxNetworkChange,
  SandboxNetworkStatus,
  SystemConfigurationChanges,
  SystemConfigurationListResponse,
  SystemConfigurationSaveResponse,
} from "@/types/systemConfiguration";
import { API_ENDPOINTS, fetchWithErrorHandling } from "./api";

export async function listSystemConfigurations(
  signal?: AbortSignal
): Promise<SystemConfigurationListResponse> {
  const response = await fetchWithErrorHandling(
    API_ENDPOINTS.systemConfigurations,
    {
      headers: getAuthHeaders(),
      signal,
    }
  );
  return response.json();
}

export async function saveSystemConfigurations(
  changes: SystemConfigurationChanges,
  signal?: AbortSignal
): Promise<SystemConfigurationSaveResponse> {
  const response = await fetchWithErrorHandling(
    API_ENDPOINTS.systemConfigurations,
    {
      method: "PATCH",
      headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify({ changes }),
      signal,
    }
  );
  return response.json();
}

export async function getSandboxNetworkAllowlist(
  page: number,
  pageSize: number,
  signal?: AbortSignal
): Promise<SandboxNetworkAllowlist> {
  const response = await fetchWithErrorHandling(
    `${API_ENDPOINTS.sandboxNetworkAllowlist}?page=${page}&page_size=${pageSize}`,
    { headers: getAuthHeaders(), signal }
  );
  return response.json();
}

export async function saveSandboxNetworkAllowlist(
  change: SandboxNetworkChange
): Promise<SandboxNetworkStatus> {
  const response = await fetchWithErrorHandling(
    API_ENDPOINTS.sandboxNetworkAllowlist,
    {
      method: "PUT",
      headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify(change),
    }
  );
  return response.json();
}
