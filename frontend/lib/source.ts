// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { JsonObject, SourceAttributes } from "@/types/source";

const knowledgeProviders: Record<string, string> = {
  knowledge_base_search: "Nexent",
  aidp_search: "AIDP",
  dify_search: "Dify",
  datamate_search: "DataMate",
  ragflow_search: "RAGFlow",
  idata_search: "iData",
  haotian_search: "Haotian",
  ind_aidp_search: "AIDP",
};

export function getSourceProvider(
  searchType?: string,
  toolSign?: string
): string | undefined {
  if (!searchType && ["j", "l"].includes(toolSign?.toLowerCase() ?? ""))
    return "AIDP";
  return searchType && Object.hasOwn(knowledgeProviders, searchType)
    ? knowledgeProviders[searchType]
    : undefined;
}

export function getSourceLabel(
  source: SourceAttributes & { sourceType?: string; url?: string },
  labels: {
    knowledgeBase: string;
    web: string;
    document: string;
    source: string;
  }
): string {
  const provider = getSourceProvider(source.searchType, source.toolSign);
  if (provider) return `${labels.knowledgeBase} · ${provider}`;
  if (source.sourceType === "document" || source.sourceType === "file")
    return labels.document;
  if (source.url) {
    try {
      return `${labels.web} · ${new URL(source.url).hostname.replace(/^www\./, "")}`;
    } catch {
      return labels.source;
    }
  }
  return labels.source;
}

export function getSourceAttributes(
  searchType: unknown,
  scoreDetails: unknown
): SourceAttributes {
  const details =
    scoreDetails && typeof scoreDetails === "object"
      ? (scoreDetails as Record<string, unknown>)
      : {};
  const { metadata, ...sourceReference } = details;
  return {
    searchType: typeof searchType === "string" ? searchType : undefined,
    sourceMetadata:
      metadata && typeof metadata === "object" && !Array.isArray(metadata)
        ? (metadata as JsonObject)
        : undefined,
    sourceReference,
  };
}

export function getAidpImageMarkerKey(
  url: string | undefined
): string | undefined {
  return url?.match(
    /\/__(?:aidp|knowledge)_image__\/([a-z]+\d+)(?:[?#].*)?$/i
  )?.[1];
}

export function isAidpSource(source: SourceAttributes): boolean {
  return getSourceProvider(source.searchType, source.toolSign) === "AIDP";
}

const AIDP_SYSTEM_METADATA = new Set(["file_uuid", "graph_id", "kds_id"]);

/** Keep the full source snapshot for file actions and history. */
export function getVisibleSourceMetadata(
  source: SourceAttributes
): JsonObject | undefined {
  const metadata = source.sourceMetadata;
  if (!metadata || !isAidpSource(source)) return metadata;
  return Object.fromEntries(
    Object.entries(metadata).filter(([key]) => !AIDP_SYSTEM_METADATA.has(key))
  );
}

export type AidpRetrievalMethod =
  | "vector_search"
  | "full_text_search"
  | "graph_search";

const AIDP_RETRIEVAL_METHOD_ORDER: readonly AidpRetrievalMethod[] = [
  "vector_search",
  "full_text_search",
  "graph_search",
];

export const AIDP_RETRIEVAL_METHOD_LABEL_KEYS: Record<
  AidpRetrievalMethod,
  string
> = {
  vector_search: "chat.sources.retrievalVector",
  full_text_search: "chat.sources.retrievalFullText",
  graph_search: "chat.sources.retrievalGraph",
};

function retrievalMethodsFromReference(value: unknown): unknown[] {
  if (Array.isArray(value)) return value;
  if (typeof value === "string") return [value];
  if (value && typeof value === "object") {
    const methods = (value as Record<string, unknown>).methods;
    if (Array.isArray(methods)) return methods;
    if (typeof methods === "string") return [methods];
  }
  return [];
}

/** Channels AIDP reports as actually having retrieved a source hit. */
export function getAidpRetrievalMethods(
  source: SourceAttributes
): AidpRetrievalMethod[] {
  if (!isAidpSource(source)) return [];
  const present = new Set(
    retrievalMethodsFromReference(source.sourceReference?.retrieval_source)
      .filter((item): item is string => typeof item === "string")
      .map((item) => item.trim().toLowerCase())
  );
  return AIDP_RETRIEVAL_METHOD_ORDER.filter((method) => present.has(method));
}
