// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo } from "react";
import { useTranslation } from "react-i18next";

// Match exact built-in identifiers only. API requests and stored triples must
// keep the original relation, including the case of CHUNK_HOP.
export function useGraphRelationNames() {
  const { t } = useTranslation();
  return useMemo(() => {
    const names = new Map<string, string>([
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
    // is_a is a display convention, not a reserved triple filter.
    const displayName = (raw: string) =>
      raw === "is_a" ? t("aidpKnowledge.graphRelationIsA") : names.get(raw);
    return {
      isBuiltin: (raw: string) => names.has(raw),
      label: (raw: string) => displayName(raw) ?? raw,
      full: (raw: string) => {
        const label = displayName(raw);
        return label ? `${label} (${raw})` : raw;
      },
    };
  }, [t]);
}
