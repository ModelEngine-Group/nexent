// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo } from "react";
import { useTranslation } from "react-i18next";

// Match exact built-in identifiers only. API requests and stored triples must
// keep the original relation, including the case of CHUNK_HOP.
export function useGraphRelationNames() {
  const { t } = useTranslation();
  return useMemo(() => {
    const names = new Map<string, string>([
      ["is_a", t("aidpKnowledge.graphRelationIsA")],
      ["text_conclude", t("aidpKnowledge.graphRelationTextConclude")],
      ["node_2_event", t("aidpKnowledge.graphRelationNodeToEvent")],
      ["event_2_chunk", t("aidpKnowledge.graphRelationEventToChunk")],
      ["synonym", t("aidpKnowledge.graphRelationSynonym")],
      ["CHUNK_HOP", t("aidpKnowledge.graphRelationChunkHop")],
      ["alias_of", t("aidpKnowledge.graphRelationAliasOf")],
      ["cite", t("aidpKnowledge.graphRelationCite")],
      ["implicit_cite", t("aidpKnowledge.graphRelationImplicitCite")],
      ["has_version", t("aidpKnowledge.graphRelationHasVersion")],
    ]);
    return {
      label: (raw: string) => names.get(raw) ?? raw,
      full: (raw: string) => {
        const label = names.get(raw);
        return label ? `${label} (${raw})` : raw;
      },
    };
  }, [t]);
}
