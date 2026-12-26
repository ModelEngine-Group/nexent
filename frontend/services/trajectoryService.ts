// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { API_ENDPOINTS, fetchWithErrorHandling } from "@/services/api";
import { readPreparedTrajectory } from "@/services/trajectoryPreparation";
import type {
  ImportedTrajectory,
  SavedTrajectory,
  SavedTrajectoriesPage,
  SavedImportsSort,
  CleanupResult,
  CleanupSchedule,
  ConversationPage,
  ContentChunk,
  FacetPage,
  RecordsPage,
  RoundInputPreview,
  RecordsRequest,
  SnapshotPage,
  StepSearchPage,
  StepSearchRequest,
  SnapshotPreparation,
  TrajectoryFacet,
  TrajectoryFilters,
  TrajectoryRecord,
} from "@/types/trajectory";

function queryUrl(endpoint: string, params: object): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    for (const item of Array.isArray(value) ? value : [value]) {
      if (item !== undefined && item !== null && item !== "")
        search.append(key, String(item));
    }
  }
  return `${endpoint}?${search}`;
}

async function read<T>(url: string, signal?: AbortSignal): Promise<T> {
  const response = await fetchWithErrorHandling(url, {
    signal,
    cache: "no-store",
  });
  return (await response.json()).data as T;
}

export const trajectoryService = {
  async searchSteps(
    params: StepSearchRequest,
    signal?: AbortSignal
  ): Promise<StepSearchPage> {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.trajectory.searchSteps,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(params),
        signal,
        cache: "no-store",
      }
    );
    return (await response.json()).data as StepSearchPage;
  },
  savedImports: (
    page: number,
    pageSize: number,
    signal?: AbortSignal,
    sorting?: SavedImportsSort
  ) =>
    read<SavedTrajectoriesPage>(
      queryUrl(API_ENDPOINTS.trajectory.imports, {
        page,
        page_size: pageSize,
        ...sorting,
      }),
      signal
    ),
  savedImport: (id: string, signal?: AbortSignal) =>
    read<SavedTrajectory>(API_ENDPOINTS.trajectory.savedImport(id), signal),
  async saveImport(file: File, signal?: AbortSignal): Promise<SavedTrajectory> {
    const body = new FormData();
    body.append("file", file);
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.trajectory.imports,
      {
        method: "POST",
        body,
        signal,
        cache: "no-store",
      }
    );
    return (await response.json()).data as SavedTrajectory;
  },
  async deleteImport(
    id: string,
    signal?: AbortSignal
  ): Promise<{ deleted: boolean }> {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.trajectory.savedImport(id),
      {
        method: "DELETE",
        signal,
        cache: "no-store",
      }
    );
    return (await response.json()).data as { deleted: boolean };
  },
  async exportArchive(
    row: TrajectoryRecord,
    signal?: AbortSignal
  ): Promise<Blob> {
    const response = await fetchWithErrorHandling(
      queryUrl(API_ENDPOINTS.trajectory.exportArchive(row.conversation_id), {
        tenant_id: row.tenant_id,
        target_user_id: row.user_id,
      }),
      { method: "POST", signal, cache: "no-store" }
    );
    return response.blob();
  },
  async importArchive(
    file: File,
    signal?: AbortSignal
  ): Promise<ImportedTrajectory> {
    const body = new FormData();
    body.append("file", file);
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.trajectory.importArchive,
      {
        method: "POST",
        body,
        signal,
        cache: "no-store",
      }
    );
    return (await response.json()).data as ImportedTrajectory;
  },
  cleanupSchedule: (
    tenantId?: string,
    signal?: AbortSignal,
    allTenants = false
  ) =>
    read<CleanupSchedule>(
      queryUrl(API_ENDPOINTS.trajectory.cleanupSchedule, {
        ...(allTenants ? { all_tenants: true } : { tenant_id: tenantId }),
      }),
      signal
    ),
  async saveCleanupSchedule(
    tenantId: string | undefined,
    policy: Pick<CleanupSchedule, "enabled" | "retention_days">,
    signal?: AbortSignal,
    allTenants = false
  ): Promise<CleanupSchedule> {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.trajectory.cleanupSchedule,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...(allTenants ? { all_tenants: true } : { tenant_id: tenantId }),
          enabled: policy.enabled,
          retention_days: policy.retention_days,
        }),
        signal,
        cache: "no-store",
      }
    );
    return (await response.json()).data as CleanupSchedule;
  },
  records: (params: RecordsRequest, signal?: AbortSignal) =>
    read<RecordsPage>(
      queryUrl(API_ENDPOINTS.trajectory.records, params),
      signal
    ),
  facets: (
    facet: TrajectoryFacet,
    filters: TrajectoryFilters,
    search: string,
    cursor?: string,
    signal?: AbortSignal
  ) =>
    read<FacetPage>(
      queryUrl(API_ENDPOINTS.trajectory.records, {
        ...filters,
        facet,
        search,
        cursor,
        limit: 20,
      }),
      signal
    ),
  roundInputs: (row: TrajectoryRecord, ids: string[], signal?: AbortSignal) =>
    read<{ items: RoundInputPreview[] }>(
      queryUrl(API_ENDPOINTS.trajectory.conversation(row.conversation_id), {
        tenant_id: row.tenant_id,
        target_user_id: row.user_id,
        include: "round_inputs",
        trajectory_ids: ids,
      }),
      signal
    ),
  conversation: (
    row: TrajectoryRecord,
    params: {
      cursor?: string;
      snapshot_id?: string;
      limit?: number;
    },
    signal?: AbortSignal
  ) =>
    read<ConversationPage>(
      queryUrl(API_ENDPOINTS.trajectory.conversation(row.conversation_id), {
        tenant_id: row.tenant_id,
        target_user_id: row.user_id,
        ...params,
      }),
      signal
    ),
  snapshot: (
    row: Pick<TrajectoryRecord, "conversation_id" | "trajectory_id"> &
      Partial<Pick<TrajectoryRecord, "tenant_id" | "user_id">>,
    params: {
      snapshot_id?: string;
      cursor?: string;
      node_id?: string;
      resume_cursor?: string;
    },
    signal?: AbortSignal
  ) =>
    read<SnapshotPage | SnapshotPreparation>(
      queryUrl(API_ENDPOINTS.trajectory.snapshot(row.conversation_id), {
        tenant_id: row.tenant_id,
        target_user_id: row.user_id,
        trajectory_id: row.trajectory_id,
        limit: 500,
        progressive: true,
        ...params,
      }),
      signal
    ),
  content: (
    conversationId: string,
    contentId: string,
    offset: number,
    signal?: AbortSignal
  ) =>
    readPreparedTrajectory(
      (resumeCursor) =>
        read<ContentChunk | SnapshotPreparation>(
          queryUrl(
            API_ENDPOINTS.trajectory.content(conversationId, contentId),
            {
              offset,
              limit: 65536,
              progressive: true,
              resume_cursor: resumeCursor,
            }
          ),
          signal
        ),
      signal
    ),
  async cleanup(
    beforeDays: number,
    cursor?: string,
    signal?: AbortSignal,
    tenantId?: string
  ): Promise<CleanupResult> {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.trajectory.cleanup,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          before_days: beforeDays,
          ...(tenantId ? { tenant_id: tenantId } : {}),
          ...(cursor ? { cursor } : {}),
        }),
        signal,
        cache: "no-store",
      }
    );
    return (await response.json()).data as CleanupResult;
  },
};
