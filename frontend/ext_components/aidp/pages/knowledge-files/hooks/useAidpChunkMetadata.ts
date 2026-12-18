// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useAidpMetadataFields } from "@/ext_components/aidp/shared/hooks/useAidpMetadataFields";

export interface AidpKbBindingInput {
  id?: number | string | null;
  type?: string | null;
  name?: string | null;
}

/** The parent page already has the KB binding. Only ontology bindings expose metadata and tags. */
export function useAidpChunkMetadata(binding?: AidpKbBindingInput | null) {
  const odId =
    binding?.type === "ontology" ? (binding.id?.toString() ?? null) : null;
  const fields = useAidpMetadataFields(odId);
  return {
    odId,
    metadataFields: fields.data?.value ?? [],
    retryMetadata: fields.isError ? fields.refetch : undefined,
  };
}
