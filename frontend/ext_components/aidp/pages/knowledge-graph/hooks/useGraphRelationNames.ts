// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo } from "react";
import { useTranslation } from "react-i18next";

// Match exact built-in identifiers only. API requests and stored triples must
// keep the original relation, including the case of CHUNK_HOP.
export function useGraphRelationNames() {
  const { t } = useTranslation();
  return useMemo(() => {
    const names = new Map([
      [
        "text_conclude",
        {
          label: t("aidpKnowledge.graphRelationTextConclude"),
          description: t("aidpKnowledge.graphRelationTextConcludeHint"),
        },
      ],
      [
        "node_2_event",
        {
          label: t("aidpKnowledge.graphRelationNodeToEvent"),
          description: t("aidpKnowledge.graphRelationNodeToEventHint"),
        },
      ],
      [
        "event_2_chunk",
        {
          label: t("aidpKnowledge.graphRelationEventToChunk"),
          description: t("aidpKnowledge.graphRelationEventToChunkHint"),
        },
      ],
      [
        "synonym",
        {
          label: t("aidpKnowledge.graphRelationSynonym"),
          description: t("aidpKnowledge.graphRelationSynonymHint"),
        },
      ],
      [
        "CHUNK_HOP",
        {
          label: t("aidpKnowledge.graphRelationChunkHop"),
          description: t("aidpKnowledge.graphRelationChunkHopHint"),
        },
      ],
      [
        "alias_of",
        {
          label: t("aidpKnowledge.graphRelationAliasOf"),
          description: t("aidpKnowledge.graphRelationAliasOfHint"),
        },
      ],
      [
        "cite",
        {
          label: t("aidpKnowledge.graphRelationCite"),
          description: t("aidpKnowledge.graphRelationCiteHint"),
        },
      ],
      [
        "implicit_cite",
        {
          label: t("aidpKnowledge.graphRelationImplicitCite"),
          description: t("aidpKnowledge.graphRelationImplicitCiteHint"),
        },
      ],
      [
        "has_version",
        {
          label: t("aidpKnowledge.graphRelationHasVersion"),
          description: t("aidpKnowledge.graphRelationHasVersionHint"),
        },
      ],
    ]);
    // is_a is a display convention, not a reserved triple filter.
    const displayName = (raw: string) =>
      raw === "is_a"
        ? t("aidpKnowledge.graphRelationIsA")
        : names.get(raw)?.label;
    return {
      isBuiltin: (raw: string) => names.has(raw),
      label: (raw: string) => displayName(raw) ?? raw,
      description: (raw: string) => names.get(raw)?.description,
      full: (raw: string) => {
        const label = displayName(raw);
        return label ? `${label} (${raw})` : raw;
      },
    };
  }, [t]);
}
