// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/** One AIDP semantic chunk of an ingested file. */
export interface AidpChunk {
  /** AIDP chunk identifier; detail, edit and delete all address the chunk by it. */
  chunk_id: number;
  chunk_text: string;
  /** AIDP chunk type: text, table, image, caption or multimodal. */
  chunk_type: string;
  file_name: string;
  /** Image location from the list or detail response, omitted by chunk search. */
  file_url?: string;
  /** Source page numbers; the contract exposes no in-page coordinates. */
  page_ids: number[];
  /** System metadata AIDP derives while parsing (not shown in the page). */
  metadata: Record<string, unknown>;
  /** User-defined metadata from the bound ontology domain; default `{}`. */
  metadata_json?: Record<string, unknown>;
  /**
   * Ontology entity tags produced by AIDP's auto-tagging task. Only newer
   * AIDP builds return this field; treat it as optional and absent-as-empty.
   */
  tag?: string[];
  /** Only present when AIDP returns it; otherwise the detail shows "—". */
  updated_at?: string;
}

export interface AidpChunkDetail extends AidpChunk {
  /** POC-only dense file position. Never present on list items. */
  offset?: number;
}

export interface AidpStructureNode {
  node_id: string;
  parent_id: string | null;
  title: string;
  node_type: string | null;
  level: number | null;
  page_index: number | null;
  page_end_index: number | null;
  first_chunk_id: number | null;
  last_chunk_id: number | null;
  subtree_first_chunk_id: number | null;
  subtree_last_chunk_id: number | null;
}

export interface AidpFileStructure {
  page_available: boolean;
  nodes: AidpStructureNode[];
}

export interface AidpChunkListResponse {
  value: AidpChunk[];
  total_count: number;
  has_more: boolean;
  /** False when AIDP did not report a global total and it was derived. */
  total_reliable: boolean;
}

/** Body for adding a chunk: the contract accepts only these two fields. */
export interface AidpChunkCreatePayload {
  file_uuid: string;
  chunk_text: string;
}

/** Body for updating a chunk: text is the only writable field. */
export interface AidpChunkUpdatePayload {
  chunk_text: string;
}

/** AIDP answers a chunk creation with the new identifier. */
export interface AidpChunkCreateResponse {
  chunk_id: number;
}
