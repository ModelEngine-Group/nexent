// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useQuery } from "@tanstack/react-query";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import { isTaskRunning } from "@/ext_components/aidp/pages/knowledge-files/utils/aidpTaskProgress";
import log from "@/lib/logger";

/**
 * Upload-task history is separate from the ingested file list: it keeps rows
 * AIDP has not finished processing (or has failed), which is what makes the
 * status column and the retry action possible.
 *
 * Polling keeps running only while the tasks tab is visible and the upstream
 * work is not settled. The pipeline counters alone are not enough: AIDP's
 * ``waiting_record_count`` does not necessarily count a file that is already
 * ``UPLOADING``, so a visible running row also keeps the 10s refresh alive.
 */
export const useAidpUploadTasks = (
  id: string,
  page: number,
  pageSize: number,
  keyword: string,
  status: number,
  active: boolean,
  detailUuid?: string
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    queryKey: [
      ...scope.key,
      "upload-tasks",
      id,
      { page, pageSize, keyword, status },
    ],
    queryFn: async ({ signal }) => {
      try {
        return await aidpKnowledgeService.listUploadTasks(
          id,
          page,
          pageSize,
          keyword,
          status,
          signal
        );
      } catch (error) {
        if (!signal?.aborted)
          log.error("Failed to load AIDP upload tasks:", {
            id,
            page,
            status,
            error,
          });
        throw error;
      }
    },
    enabled: scope.enabled && !!id,
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
    refetchInterval: (query) => {
      if (!active) return false;
      const data = query.state.data;
      const detail =
        detailUuid && data?.value?.find((row) => row.file_uuid === detailUuid);
      if (detail && isTaskRunning(detail.status)) return 5_000;
      const stats = data?.stats;
      if (!stats) return 10_000;
      const runningRow = (data?.value ?? []).some((row) =>
        isTaskRunning(row.status)
      );
      return stats.extracting + stats.queued > 0 || runningRow ? 10_000 : false;
    },
    refetchIntervalInBackground: false,
    retry: false,
  });
};
