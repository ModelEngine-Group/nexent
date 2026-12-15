// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export interface AidpGraphParameter {
  param_key: string;
  param_name: string;
  param_value: string;
  param_desc: string;
  regexp: string;
  is_modifiable: boolean;
  template?: Record<string, string>;
}

export interface AidpGraphTemplate {
  value: AidpGraphParameter[];
}

/**
 * One graph node as normalized by the Nexent AIDP graph proxy.
 *
 * `id` is the stable node id AIDP uses for expansion; `properties` carries every
 * upstream attribute the proxy did not consume for identity. The exact set is
 * deployment-dependent and must be rendered as-is, never inferred.
 */
export interface AidpGraphNode {
  id: string;
  name: string;
  type: string;
  properties: Record<string, unknown>;
}

/** One directed graph edge; `id` is stable within one response. */
export interface AidpGraphEdge {
  id: string;
  source: string;
  target: string;
  relation: string;
  properties: Record<string, unknown>;
}

export interface AidpGraphSubgraph {
  nodes: AidpGraphNode[];
  edges: AidpGraphEdge[];
  /** Total edges before paging, when the upstream returns it. */
  total_edge_count?: number;
  /** Total rows for node/edge list queries, when requested. */
  total_count?: number | null;
}

/**
 * Whole-graph statistics read from AIDP.
 *
 * `node_statistics` / `edge_statistics` are top-k maps, not exhaustive type
 * lists; the UI must label them accordingly.
 */
export interface AidpGraphStatistics {
  total_node_count: number;
  total_edge_count: number;
  node_statistics: Record<string, number>;
  edge_statistics: Record<string, number>;
}

export interface AidpGraphNodeSearchResult {
  nodes: AidpGraphNode[];
  total_count?: number;
}

export interface AidpGraphTerminologyTriple {
  source: { term: string; term_code?: string };
  relation: string;
  target: { term: string; term_code?: string };
  group_id?: string;
}

export interface AidpGraphAliasTriple {
  source: { term: string; term_code?: string };
  target: { alias: string };
  group_id?: string;
}

export type AidpGraphAliasQuery = (
  | { entity: string; term?: string }
  | { entity?: string; term: string }
) & {
  confirmed?: boolean;
  limit_offset?: number;
  limit_count?: number;
};

export interface AidpGraphAliasQueryResult {
  mappings: AidpGraphMappingRecord[];
  total_count?: number;
}

export type AidpGraphTripleType = "terminology" | "alias";

export type AidpGraphTripleItem =
  | AidpGraphTerminologyTriple
  | AidpGraphAliasTriple;

export interface AidpGraphAliasChange {
  action: "confirm" | "reject" | "edit";
  items: { entity: string; standard: string; new_standard?: string }[];
}

export interface AidpGraphTripleMutationResult {
  status?: string;
  message?: string;
  added_count?: number;
  deleted_count?: number;
  action?: string;
}

/** Normalized terminology record from the 2026-11-18 AIDP sample. */
export interface AidpGraphTerminologyRecord {
  source: { term: string; term_code?: string | null };
  relation: string | null;
  target: { term: string; term_code?: string | null };
  group_id?: string | null;
  /** Upstream sample spelling; do not rename without contract confirmation. */
  is_terminoligy?: boolean | null;
  /** Temporary import status used by the 2026-12-01 UCD; not a confirmed AIDP field. */
  status?: "importing" | "imported" | "not_imported" | null;
}

/** Ordinary graph fact; read-only in the current product scope. */
export interface AidpGraphOrdinaryTripleRecord {
  source: string | null;
  relation: string | null;
  target: string | null;
  chunk_ids: string[];
  status?: "importing" | "imported" | "not_imported" | null;
}

/** Alias mapping record; new confirm_source wins over legacy confrim_source. */
export interface AidpGraphMappingRecord {
  /** Paired edges without a unique standard endpoint are read-only. */
  direction_known?: boolean;
  entity: string | null;
  relation: string | null;
  standard: string | null;
  score: number | null;
  is_confirmed: boolean | null;
  confirm_source?: string | null;
  confrim_source?: string | null;
  status?: "importing" | "imported" | "not_imported" | null;
}

export interface AidpGraphTriplePage {
  group: "ordinary" | "terminology" | "mappings";
  page: number;
  page_size: number;
  relation?: string | string[];
  lookup?: { term: string } | { entity: string };
}

export type GraphFilterValue = string | number | boolean;

/** One page of edges or directed alias records, never a full inventory. */
export interface AidpGraphTripleQueryResult {
  terminology: AidpGraphTerminologyRecord[];
  ordinary: AidpGraphOrdinaryTripleRecord[];
  mappings: AidpGraphMappingRecord[];
  counts?: {
    terminology?: number;
    ordinary?: number;
    mappings?: number;
  };
  pagination_supported?: boolean;
  total_edge_count?: number | null;
  total_count?: number;
  has_more?: boolean;
  source?: string;
}
