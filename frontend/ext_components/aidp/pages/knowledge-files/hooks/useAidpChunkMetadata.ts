// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { usePermission } from "@/hooks/permission/usePermission";
import { useQuery } from "@tanstack/react-query";

import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import type {
  AidpOntologyBinding,
  AidpOntologyMetadataField,
} from "@/ext_components/aidp/shared/types/ontology";

export interface AidpKbBindingInput {
  id?: number | string | null;
  type?: string | null;
  name?: string | null;
}

const bindingFromInput = (
  kdsId: string,
  input: AidpKbBindingInput | null
): AidpOntologyBinding | null => {
  if (!input || input.type !== "ontology" || input.id === null || input.id === undefined) {
    return null;
  }
  return {
    kds_id: kdsId,
    od_id: String(input.id),
    od_name: input.name ?? null,
  };
};

/**
 * Resolve a knowledge base's ontology binding.
 *
 * Chunk metadata fields and tag choices both come from the bound ontology
 * domain, so the chunk drawers only offer those editors while a binding
 * exists. Callers that already have the KB detail pass it in; otherwise this
 * reads the KB detail directly instead of scanning every ontology domain.
 */
export const useKbOntologyBinding = (
  kdsId: string,
  supplied?: AidpKbBindingInput | null
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    queryKey: [
      ...scope.key,
      "kb-ontology-binding",
      kdsId,
      supplied?.type ?? "load",
      supplied?.id ?? "",
    ],
    queryFn: async () => {
      if (supplied !== undefined) {
        return { binding: bindingFromInput(kdsId, supplied) };
      }
      const detail = await aidpKnowledgeService.getKb(kdsId);
      return {
        binding: bindingFromInput(kdsId, {
          id: detail.bind_lib_id,
          type: detail.bind_lib_type,
          name: detail.bind_lib_name,
        }),
      };
    },
    enabled: scope.enabled && !!kdsId,
    staleTime: 60_000,
    refetchOnWindowFocus: false,
    retry: false,
  });
};

/** Metadata field definitions of the bound ontology domain (up to 100). */
export const useOntologyMetadataSchema = (
  odId: number | string | null | undefined
) => {
  const scope = useAidpQueryScope();
  const { can } = usePermission();
  return useQuery<AidpOntologyMetadataField[]>({
    queryKey: [...scope.key, "ontology-metadata-schema", odId],
    queryFn: async ({ signal }) => {
      const response = await aidpOntologyService.listMetadataFields(
        String(odId),
        1,
        100,
        undefined,
        signal
      );
      return response.value;
    },
    enabled: scope.enabled && can("aidp_ontology:view") && odId !== null && odId !== undefined,
    staleTime: 60_000,
    refetchOnWindowFocus: false,
    retry: false,
  });
};

/** Entity display names usable as chunk tags (first page, up to 100). */
export const useOntologyEntityOptions = (
  odId: number | string | null | undefined
) => {
  const scope = useAidpQueryScope();
  const { can } = usePermission();
  return useQuery<string[]>({
    queryKey: [...scope.key, "ontology-entity-options", odId],
    queryFn: async ({ signal }) => {
      const response = await aidpOntologyService.listEntities(
        String(odId),
        1,
        100,
        undefined,
        "entity",
        signal
      );
      return Array.from(
        new Set(
          response.value
            .map((entity) => (entity.display_name || "").trim())
            .filter(Boolean)
        )
      );
    },
    enabled: scope.enabled && can("aidp_ontology:view") && odId !== null && odId !== undefined,
    staleTime: 60_000,
    refetchOnWindowFocus: false,
    retry: false,
  });
};
