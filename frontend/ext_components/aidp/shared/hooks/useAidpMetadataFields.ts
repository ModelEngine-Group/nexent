// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useQuery } from "@tanstack/react-query";
import aidpOntologyService from "../services/aidpOntologyService";
import { useAidpQueryScope } from "./useAidpQueryScope";

// An ontology has at most 20 fields. Share the full list across all its editors.
export function useAidpMetadataFields(
  domainId: string | null | undefined,
  options?: { refetchOnReconnect?: boolean }
) {
  const scope = useAidpQueryScope();
  return useQuery({
    queryKey: [...scope.key, "ontology-metadata-fields", domainId],
    queryFn: ({ signal }) =>
      aidpOntologyService.listMetadataFields(domainId!, signal),
    enabled: scope.enabled && !!domainId,
    staleTime: 0,
    refetchOnWindowFocus: false,
    retry: false,
    ...options,
  });
}
