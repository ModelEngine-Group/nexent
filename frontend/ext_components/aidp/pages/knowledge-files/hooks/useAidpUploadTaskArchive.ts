// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useQuery } from "@tanstack/react-query";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import log from "@/lib/logger";

/**
 * Load one terminal upload task's AIDP archive for the task-detail panel.
 *
 * The archive is scoped to ``(knowledge base, file_uuid)`` like the task row,
 * so a late response for a previously opened file can never land on the
 * currently open detail. Running tasks keep this query disabled: AIDP has no
 * archive to serve until the file settles.
 */
export const useAidpUploadTaskArchive = (
  id: string,
  fileUuid: string | null | undefined,
  enabled: boolean
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    queryKey: [...scope.key, "upload-task-archive", id, fileUuid ?? ""],
    queryFn: async ({ signal }) => {
      try {
        return await aidpKnowledgeService.getUploadTaskArchive(
          id,
          fileUuid as string,
          signal
        );
      } catch (error) {
        if (!signal?.aborted)
          log.error("Failed to load AIDP upload task archive:", {
            id,
            fileUuid,
            error,
          });
        throw error;
      }
    },
    enabled: scope.enabled && !!id && !!fileUuid && enabled,
    retry: false,
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
  });
};
