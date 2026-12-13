// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useCallback, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { trajectoryService } from "@/services/trajectoryService";
import type { RecordsRequest } from "@/types/trajectory";

export function useTrajectoryRecords(scope: string, params: RecordsRequest) {
  const [revision, setRevision] = useState(0);
  const result = useQuery({
    queryKey: ["trajectory-records", scope, params, revision],
    queryFn: ({ signal }) => trajectoryService.records(params, signal),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const refresh = useCallback(() => {
    setRevision((value) => value + 1);
  }, []);
  return { ...result, refresh };
}
