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

export type AidpGraphTripleType = "terminology" | "alias";

export type AidpGraphTripleItem =
  | AidpGraphTerminologyTriple
  | AidpGraphAliasTriple;

export interface AidpGraphAliasChange {
  action: "reject" | "edit";
  items: { entity: string; standard: string; new_standard?: string }[];
}

export interface AidpGraphAddTriplesRequest {
  type: AidpGraphTripleType;
  items: AidpGraphTripleItem[];
  is_import?: boolean;
}

export interface AidpGraphTripleMutationResult {
  status?: string;
  message?: string;
  added_count?: number;
  deleted_count?: number;
  action?: string;
}

interface DirectedEdge {
  edge_id: string;
  relation: string | null;
}

export interface AidpGraphTerminologyRecord extends DirectedEdge {
  source: { term: string; term_code?: string | null };
  target: { term: string; term_code?: string | null };
  group_id?: string | null;
}

/** Ordinary graph fact; read-only in the current product scope. */
export interface AidpGraphOrdinaryTripleRecord extends DirectedEdge {
  source_type?: string;
  target_type?: string;
  weight?: number | null;
  source: string | null;
  target: string | null;
  chunk_ids: string[];
}

export interface AidpGraphMappingRecord extends DirectedEdge {
  standard_code?: string | null;
  group_id?: string | null;
  entity: string | null;
  standard: string | null;
  score: number | null;
}

export type TripleSheetGroup = "terminology" | "mappings";

export type TripleSheetExport = {
  group: TripleSheetGroup;
  language: "zh" | "en";
} & (
  | { scope: "all" | "template" }
  | { scope: "rows"; items: AidpGraphTripleItem[] }
);

export interface TripleSheetPreview {
  items: AidpGraphTripleItem[];
  lines: number[];
  errors: { code: string; line?: number; first?: number; field?: string }[];
  error_count: number;
}

export interface AidpGraphTriplePage {
  group: "ordinary" | "terminology" | "mappings";
  page: number;
  page_size: number;
}

/** One page of triples or alias mappings, never a full inventory. */
export interface AidpGraphTripleQueryResult {
  terminology: AidpGraphTerminologyRecord[];
  ordinary: AidpGraphOrdinaryTripleRecord[];
  mappings: AidpGraphMappingRecord[];
  total_edge_count?: number | null;
  has_more: boolean;
}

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
 * AIDP determines which types are returned. Totals cover the whole graph.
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

export type GraphFilterValue = string | number | boolean;
