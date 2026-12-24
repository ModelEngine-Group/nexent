// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export interface AidpKbDetail {
  kds_id: string;
  kds_name: string;
  description?: string;
  document_count?: number | null;
  /** Optional upstream count; not every AIDP detail response returns it. */
  chunk_count?: number | null;
  embedding_model?: string;
  is_multimodal?: boolean;
  caption_enable?: number | null;
  created_at?: string;
  updated_at?: string | null;
  permission?: "EDIT" | "READ_ONLY" | null;
  ingroup_permission?: "EDIT" | "READ_ONLY" | "PRIVATE";
  group_ids?: number[];
  resource_status?:
    | "ACTIVE"
    | "CREATING"
    | "DELETE_PENDING"
    | "ORPHANED"
    | "UNAVAILABLE";
  chunk_mode?: number | null;
  chunk_token_num?: number | null;
  chunk_overlap_num?: number | null;
  topk?: number | null;
  similarity?: number | null;
  vlm_model?: string | null;
  llm_model_name?: string | null;
  is_exist_graph?: boolean | null;
  graph_config?: string | Record<string, unknown> | null;
  /** Whether AIDP generates a per-file summary for this KB. */
  summary_enable?: boolean;
  /** AIDP LLM model_name used for summaries; empty when disabled/legacy. */
  summary_model?: string;
  /** Hidden mirror of summary_enable; explicit false means "not previewable". */
  summary_preview?: boolean;
  /** Sensitive word interception for files ingested after it is enabled. */
  sensitive_intercept_enable?: number | null;
  created_by?: string | null;
  creator_name?: string | null;
  creator_cas_username?: string | null;
  /** AIDP KDS detail binding state: ontology / jargon / none. */
  bind_lib_id?: number | string | null;
  bind_lib_type?: "ontology" | "jargon" | "none" | string | null;
  bind_lib_name?: string | null;
}

export interface AidpUploadTaskStage {
  /** Stage name reported by AIDP (for example ocr, chunker, embedding, vdb, graph). */
  stage_name?: string | null;
  progress_current?: number | string | null;
  progress_total?: number | string | null;
  /** AIDP-reported percentage. History can also supply a summary or stage counters. */
  stage_progress_percent?: number | string | null;
  /** AIDP stage state (for example COMPLETED, RUNNING, PENDING). */
  stage_status?: string | null;
  /** Epoch seconds; 0 means the stage has not started. */
  start_time?: number | string | null;
  /** Epoch seconds; 0 means the stage has not ended. */
  end_time?: number | string | null;
  first_start_time?: number | string | null;
}

type StageMetrics = string | Record<string, number | string | null> | null;

export interface AidpDocumentItem {
  file_uuid: string;
  file_ino_no: string;
  file_name: string;
  /** ``file_name`` plus ``file_type`` when the upstream list omits the suffix. */
  original_file_name?: string;
  file_size?: number | string;
  file_type?: string;
  created_at?: string;
  updated_at?: string;
  /** Ingested-file delete status: 0 = ingested, 1 = deleting, 2 = delete failed. */
  file_status?: number | null;
  /** Numeric code or uppercase stage name (history rows only). */
  status?: string | number | null;
  /** Terminal failure code reported by the history endpoint. */
  error_code?: string | number | null;
  /** Failure explanation fields reported by the history endpoint. */
  extraction_failure_reason?: string | null;
  reason?: string | null;
  stages?: AidpUploadTaskStage[] | null;
  stage_progresses?: StageMetrics;
  stage_durations?: StageMetrics;
  total_duration?: number | string | null;
  start_time?: number | string | null;
  finished_at?: number | string | null;
  first_upload_time?: number | null;
  [key: string]: unknown;
}

export interface AidpUploadTaskArchive {
  file_uuid?: string;
  file_name?: string;
  file_type?: string;
  file_size?: number;
  status?: string | number | null;
  extraction_failure_reason?: string | null;
  first_upload_time?: number | null;
  archived_at?: number | null;
  /** Stage name -> seconds, parsed from AIDP's JSON string. */
  stage_durations?: Record<string, number>;
  /** Stage name -> percentage, parsed from AIDP's JSON string. */
  stage_progresses?: Record<string, number>;
  /** Whole-file archive duration in seconds. */
  total_duration?: number | null;
  [key: string]: unknown;
}

/** One direct subfolder returned by the AIDP folder tree. */
export interface AidpFolderItem {
  folder_name: string;
  /** New AIDP folder tree: numeric id used by every folder route. */
  folder_id?: number;
  /** New AIDP folder tree: whether this folder has direct child folders. */
  has_child_folders?: boolean;
  [key: string]: unknown;
}

/** A file row inside the AIDP folder tree. */
export interface AidpFolderFileItem {
  file_uuid?: string;
  file_name?: string;
  file_type?: string;
  file_size?: number | string;
  /** Folder/Files status (AIDP HistoryStatus): 0 nothing to do, 1 completed, 2 extracting, 3 failed, 4 uploading, 5 graph failed, 6 removing, 7 remove failed. */
  status?: string | number | null;
  /** Actual creation/upload time; never fall back to update_time for the UI. */
  created_at?: string | null;
  first_upload_time?: number | string | null;
  update_time?: number | string | null;
  updated_at?: string | null;
  [key: string]: unknown;
}

export interface AidpIngestedFileListResponse {
  value: AidpDocumentItem[];
  total_count: number;
  has_more: boolean;
  total_reliable: boolean;
}

export interface AidpFolderTreeFiles {
  page: number;
  page_size: number;
  total: number;
  value: AidpFolderFileItem[];
}

/** One level of the AIDP folder tree: direct folders + paginated files. */
export interface AidpFolderTreeResponse {
  folder_id?: number;
  folder_path: string;
  folders: AidpFolderItem[];
  files: AidpFolderTreeFiles;
}

export interface AidpFolderOperationResult {
  folder_path?: string;
  [key: string]: unknown;
}

export interface AidpFileMoveItem {
  file_uuid: string;
  file_path?: string;
  reason_zh?: string;
  reason_en?: string;
  message?: string;
}

export interface AidpFileMoveResponse {
  summary: {
    total: number;
    success: number;
    failed: number;
  };
  success_list: AidpFileMoveItem[];
  failed_list: AidpFileMoveItem[];
}

export interface AidpFileRenameResponse {
  file_path?: string;
  [key: string]: unknown;
}

export interface AidpUploadTaskStats {
  total: number;
  extracting: number;
  failed: number;
  success: number;
  queued: number;
}

export interface AidpUploadTaskListResponse {
  value: AidpDocumentItem[];
  total_count: number;
  has_more: boolean;
  /** Whether `total_count` is an exact upstream total; when false the
   * frontend should treat it as a lower bound and rely on `has_more`. */
  total_reliable: boolean;
  stats: AidpUploadTaskStats;
  retention_days: number;
}

export interface AidpUploadSuccessItem {
  file_uuid: string;
  file_name: string;
  file_type: string;
  file_size: number;
  file_ino_no: string;
  first_upload_time: number;
  /** New AIDP receipt: stable AIDP storage identity and final logical path. */
  storage_name?: string;
  file_path?: string;
  folder_id?: number;
  /** Directory relative to target_folder_path; empty for flat uploads. */
  relative_path?: string;
}

export interface AidpUploadFailedItem {
  file_name: string;
  reason_zh: string;
  reason_en: string;
  code?: string | number;
  file_uuid?: string;
  relative_path?: string;
}

export interface AidpUploadResponse {
  summary: {
    total: number;
    success: number;
    failed: number;
  };
  success_list: AidpUploadSuccessItem[];
  failed_list: AidpUploadFailedItem[];
}

export interface AidpDocumentOperationItem {
  file_uuid: string;
  code?: string | number;
  error_code?: string | number;
  message?: string;
  reason?: string;
  reason_zh?: string;
  reason_en?: string;
}

export interface AidpDocumentRemoveResponse {
  summary: {
    total: number;
    success: number;
    failed: number;
  };
  success_list: AidpDocumentOperationItem[];
  failed_list: AidpDocumentOperationItem[];
}

export interface AidpModelItem {
  /** Display / identifier used for the model (sent to AIDP as ``vlm_model``). */
  model_name: string;
  display_name?: string;
  model_type?: string;
  /** "llm", "embedding", etc. — informational only on the frontend. */
  service?: string;
  /**
   * Applicability scope: either the string "All", the literal
   * "KnowledgeBase", or an array containing any of those.
   */
  application?: string | string[];
  properties?: {
    description?: string;
    model_type?: string;
    [key: string]: unknown;
  };
  url?: string;
  api_key?: string;
  max_tokens?: number | null;
  temperature?: number | null;
  top_k?: number | null;
  top_p?: number | null;
}

export interface AidpModelListResponse {
  service: string;
  models: AidpModelItem[];
}

/**
 * Structured knowledge graph configuration. The backend validates these
 * fields and serializes them into the documented AIDP `graph_config` string,
 * so the frontend never hand-builds the JSON payload.
 */
export interface AidpGraphConfig {
  /** Graph extraction LLM model; nested in AIDP graph_config. */
  llm_model_name: string;
  /** Extraction domain. */
  domain: "医疗" | "金融" | "常规" | "法律法规";
  /** Sub-graph expansion hop count. */
  retrieve_subgraph_hop: string;
  /** Inverse of the "enable model thinking" switch. */
  no_think_mode: "是" | "否";
  /** Extraction prompt language. */
  prompt_language: "中文" | "英文";
  /** Editable extraction prompt, limited to 4096 characters. */
  prompt_text: string;
  /** Whether synonym merging is enabled. */
  synonym_merge_enable: "是" | "否";
  /** Whether semantic disambiguation is enabled. */
  disambiguation_enable: "是" | "否";
}

export interface AidpCreateKbPayload {
  name: string;
  description: string;
  embedding_model: string;
  /** AIDP requires chunk_token_num (int, > 0) and chunk_overlap_num (int, >= 0). */
  chunk_token_num?: number;
  chunk_overlap_num?: number;
  vlm_model?: string;
  is_personal?: number;
  topk?: number;
  similarity?: number;
  caption_enable?: number;
  /** Chunking mode: 0 = smart splitting, 1 = legal clauses. */
  chunk_mode?: number;
  /** Sensitive word interception for files ingested after it is enabled. */
  sensitive_intercept_enable?: number;
  /** Whether knowledge graph extraction is enabled for this knowledge base. */
  is_exist_graph?: boolean;
  /**
   * Graph configuration as a structured object. The backend validates it and
   * serializes it into the documented AIDP `graph_config` string.
   */
  graph_config?: AidpGraphConfig;
  /**
   * Nexent-side in-group permission. ``PRIVATE`` forces an empty
   * ``group_ids``; ``READ_ONLY`` / ``EDIT`` require a non-empty group list.
   * Never forwarded to AIDP — the backend writes it to
   * ``aidp_kb_permission_t``.
   */
  ingroup_permission?: "EDIT" | "READ_ONLY" | "PRIVATE";
  /** Group IDs granted the in-group permission. */
  group_ids?: number[];
  /** AIDP file summary configuration; same fields on create and update. */
  summary_enable?: boolean;
  summary_model?: string;
  summary_preview?: boolean;
}

/**
 * Partial knowledge graph configuration update. Carries native-typed values
 * for any subset of the editable fields; the backend merges them into the
 * stored AIDP `graph_config` string.
 */
export interface AidpGraphConfigUpdate {
  /** Graph extraction LLM model; nested in AIDP graph_config. */
  llm_model_name?: string;
  /** Sub-graph expansion hop count (1-3). */
  retrieve_subgraph_hop?: number;
  /** Inverse of the "enable model thinking" switch. */
  no_think_mode?: boolean;
  /** Whether synonym merging is enabled. */
  synonym_merge_enable?: boolean;
  /** Whether semantic disambiguation is enabled. */
  disambiguation_enable?: boolean;
}

/** Body for PUT /aidp-mgmt/knowledge-bases/{kds_id} (partial update, omit unchanged). */
export interface AidpUpdateKbPayload {
  name?: string;
  description?: string;
  chunk_mode?: number;
  chunk_token_num?: number;
  chunk_overlap_num?: number;
  topk?: number;
  /** Caption (VLM) generation toggle; 1 enabled, 0 disabled. */
  caption_enable?: number;
  /** VLM model identifier; required when caption_enable is 1. */
  vlm_model?: string;
  /** Sensitive word interception toggle; 1 enabled, 0 disabled. */
  sensitive_intercept_enable?: number;
  /** Disable the knowledge graph; permanent, cannot be re-enabled. */
  is_exist_graph?: boolean;
  /** Partial structured graph configuration update; merged into the stored AIDP config. */
  graph_config?: AidpGraphConfigUpdate;
  /** File summary switch; same field as on creation. */
  summary_enable?: boolean;
  /** AIDP LLM model_name; required when summary_enable is true. */
  summary_model?: string;
  /** Hidden mirror of summary_enable; the backend always forces it to match. */
  summary_preview?: boolean;
}

/** Body for PATCH /aidp-mgmt/aidp-permissions/{kds_id}. */
export interface AidpSetPermissionPayload {
  ingroup_permission: "EDIT" | "READ_ONLY" | "PRIVATE";
  group_ids?: number[];
  /** Only include metadata fields when their values have changed. */
  name?: string;
  description?: string;
  /** File summary switch; same field as on creation. */
  summary_enable?: boolean;
  /** AIDP LLM model_name; required when summary_enable is true. */
  summary_model?: string;
  /** Hidden mirror of summary_enable; the backend always forces it to match. */
  summary_preview?: boolean;
}

export interface AidpSaveSettingsResult {
  success: boolean;
  permissions_saved: boolean;
  metadata_status: "unchanged" | "updated" | "failed";
  metadata?: AidpKbDetail;
}
