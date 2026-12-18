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
  edge_id?: string;
  relation: string | null;
}

export interface AidpGraphTerminologyRecord extends DirectedEdge {
  can_delete?: boolean;
  source: { term: string; term_code?: string | null };
  target: { term: string; term_code?: string | null };
  group_id?: string | null;
  /** Upstream sample spelling; do not rename without contract confirmation. */
  is_terminoligy?: boolean | null;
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

/** Alias mapping record; new confirm_source wins over legacy confrim_source. */
export interface AidpGraphMappingRecord extends DirectedEdge {
  source?: string;
  target?: string;
  standard_code?: string | null;
  group_id?: string | null;
  /** False for incomplete rows that cannot safely identify a write target. */
  direction_known?: boolean;
  entity: string | null;
  standard: string | null;
  score: number | null;
  is_confirmed: boolean | null;
  confirm_source?: string | null;
  confrim_source?: string | null;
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
  relation?: string | string[];
  standard_name?: string;
  entity_name?: string;
}

/** One page of triples or alias mappings, never a full inventory. */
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
