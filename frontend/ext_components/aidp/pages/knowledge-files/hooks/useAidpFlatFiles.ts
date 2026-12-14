// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useQuery } from "@tanstack/react-query";

import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import type { AidpIngestedFileListResponse } from "@/ext_components/aidp/shared/types/management";
import type { FileTablePage } from "../components/AidpKnowledgeFilesPanel.types";
import { fileDeleteStatusCode } from "../utils/aidpKnowledgeDetailUtils";

// KnowledgeFiles reports delete states, unlike the folder API's ingest stages.
const FLAT_FILE_STAGES = ["INGESTED", "REMOVING", "REMOVE_FAILED"] as const;

const asTablePage = (page: AidpIngestedFileListResponse): FileTablePage => ({
  folders: [],
  total: page.total_count ?? page.value.length,
  totalReliable: Boolean(page.total_reliable),
  hasMore: page.has_more,
  files: page.value.map((file) => ({
    ...file,
    status: FLAT_FILE_STAGES[fileDeleteStatusCode(file.file_status)],
  })),
});

/** The released API lists the entire KB and also powers POC cross-folder search. */
export const useAidpFlatFiles = (
  id: string,
  page: number,
  pageSize: number,
  keyword: string,
  enabled: boolean,
  pollingPaused: boolean
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    queryKey: [
      ...scope.key,
      "ingested-file-search",
      id,
      { page, pageSize, keyword },
    ],
    queryFn: ({ signal }) =>
      aidpKnowledgeService.listIngestedFilePage(
        id,
        page,
        pageSize,
        keyword,
        signal
      ),
    enabled: scope.enabled && !!id && enabled,
    select: asTablePage,
    refetchInterval: pollingPaused || keyword ? false : 30_000,
    staleTime: 10_000,
    refetchOnMount: "always",
    refetchOnWindowFocus: pollingPaused ? false : "always",
    retry: false,
  });
};
