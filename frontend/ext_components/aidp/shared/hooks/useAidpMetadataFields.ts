// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useQueries, useQuery } from "@tanstack/react-query";
import aidpOntologyService from "../services/aidpOntologyService";
import { useAidpQueryScope } from "./useAidpQueryScope";

function metadataQuery(
  key: readonly unknown[],
  domainId: string,
  enabled: boolean
) {
  return {
    queryKey: [...key, "ontology-metadata-fields", domainId],
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      aidpOntologyService.listMetadataFields(domainId, signal),
    enabled: enabled && !!domainId,
    staleTime: 0,
    refetchOnWindowFocus: false,
    retry: false,
  };
}

export function useAidpMetadataFields(
  domainId: string | null | undefined,
  options?: { refetchOnReconnect?: boolean }
) {
  const scope = useAidpQueryScope();
  return useQuery({
    ...metadataQuery(scope.key, domainId ?? "", scope.enabled),
    ...options,
  });
}

const builtInFields = new Set([
  "original_file_name",
  "uploader",
  "source",
  "upload_time",
  "last_update_time",
]);

/** A single FusionSearch condition must mean the same thing for every selected KB. */
export function useCommonMetadataFields(bindings: (string | undefined)[]) {
  const scope = useAidpQueryScope();
  const ids = bindings.every(Boolean)
    ? Array.from(new Set(bindings as string[]))
    : [];
  const results = useQueries({
    queries: ids.map((domain) =>
      metadataQuery(scope.key, domain, scope.enabled)
    ),
  });
  const failed = results.some((result) => result.isError);
  const loading = results.some((result) => result.isFetching);
  const fields =
    failed || loading
      ? []
      : (results[0]?.data?.value ?? []).filter(
          (field) =>
            field.field_name &&
            !builtInFields.has(field.field_name) &&
            ["string", "number", "date"].includes(field.field_type) &&
            results.every((result) =>
              result.data?.value.some(
                (item) =>
                  item.field_name === field.field_name &&
                  item.field_type === field.field_type
              )
            )
        );
  return { fields, failed, loading };
}
