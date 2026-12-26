// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  MatchedReply,
  Source,
  TraceSegment,
  TraceSource,
} from "@/types/evolution";

export type TrajectoryFilterStatus =
  | "success"
  | "error"
  | "cancelled"
  | "not_captured"
  | "expired"
  | "unarchived";

export interface TrajectoryFilters {
  reply_status?: "success" | "error" | "cancelled" | "partial";
  agent_version_no?: number;
  opinion?: "Y" | "N" | "none";
  has_comment?: boolean;
  reply_started_from?: string;
  reply_started_to?: string;
  tenant_id?: string;
  target_user_id?: string;
  agent_id?: string;
  conversation_id?: string;
  id_query?: string;
  conversation_query?: string;
  model?: string[];
  status?: TrajectoryFilterStatus[];
  started_from?: string;
  started_to?: string;
}
export type DirectoryField =
  | "tenant_id"
  | "target_user_id"
  | "agent_id"
  | "conversation_id";
export type TrajectoryFacet =
  | "tenants"
  | "users"
  | "agents"
  | "conversations"
  | "models";
export interface DirectoryOption {
  id: string;
  name: string | null;
  tenant_id: string;
  tenant_name?: string;
}
export interface FacetPage {
  items: DirectoryOption[];
  next_cursor: string | null;
}
export interface Coverage {
  complete: boolean | null;
  reasons?: string[];
  scope?: string;
  missing_parent?: boolean;
  capture_gap?: boolean;
}
export interface Usage {
  input: number | null;
  output: number | null;
  total: number | null;
  complete: boolean;
  known?: { input: number; output: number; total: number };
}
export interface TrajectoryRecord {
  round_count?: number;
  execution_count?: number;
  matching_execution_count?: number;
  cleanup_reason?: string | null;
  tenant_id: string;
  tenant_name: string;
  user_id: string;
  user_name: string;
  conversation_id: string;
  conversation_title: string | null;
  trajectory_id: string | null;
  root_agent_id: string | null;
  root_agent_name: string | null;
  /** True when the root Agent was soft-deleted; the name is preserved. */
  root_agent_deleted?: boolean;
  matched_replies?: MatchedReply[];
  independent_executions?: TraceSegment[];
  matched_reply_count?: number;
  root_agent_version_no: number | null;
  root_agent_version_name: string | null;
  models: string[];
  status: "success" | "error" | "cancelled" | null;
  business_status: string | null;
  availability: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  usage: Usage | null;
  coverage: Coverage;
}
export interface Percentiles {
  p50_ms: number | null;
  p90_ms: number | null;
  p99_ms: number | null;
  sample_count: number;
}
export interface TrajectorySummary {
  scope_type?: "tenant" | "global";
  scope_id?: string;
  computed_at?: string | null;
  source_revision?: number;
  computed_revision?: number;
  execution_count?: number | null;
  conversation_count: number | null;
  duration: Percentiles & { mean_ms: number | null };
  conversation_duration?: Percentiles;
  ttft: Percentiles;
  complete: boolean;
  coverage: Coverage;
}
export interface RecordsPage {
  independent_execution_count?: number;
  matched_reply_count?: number;
  agent_version_options?: number[];
  as_of: string;
  items: TrajectoryRecord[];
  total: number;
  page: number;
  page_size: number;
  summary: TrajectorySummary;
}
export interface RecordsRequest extends Omit<
  TrajectoryFilters,
  "model" | "status"
> {
  model?: string | string[];
  status?: TrajectoryFilterStatus | TrajectoryFilterStatus[];
  include_replies?: boolean;
  include_legacy_feedback?: boolean;
  view?: "execution" | "conversation";
  page?: number;
  page_size?: number;
  sort_by?: "started_at" | "duration_ms" | "total_tokens";
  sort_order?: "asc" | "desc";
}
export interface ContentReference {
  availability: string;
  type?: string;
  text: string | null;
  preview?: string;
  complete: boolean;
  content_id: string | null;
  byte_count?: number;
  char_count?: number;
}
export interface ToolArgumentRejection {
  request_id?: string;
  reason: string;
  tool_name?: string;
  missing_fields?: string[];
}
export interface TrajectoryListState {
  scope: string;
  filters: TrajectoryFilters;
  advancedOpen?: boolean;
  expanded: string[];
  roundPages?: Record<string, number>;
  paging: { page: number; page_size: number };
  sorting: Pick<RecordsRequest, "sort_by" | "sort_order">;
  directoryLabels: Partial<Record<DirectoryField, string>>;
  search: string;
  chosen: { source: TraceSource; title?: string; startedAt?: string | null }[];
  scrollTop: number;
  scrollLeft: number;
}
export interface StepSearchTarget {
  agent_id: string;
  agent_version_no: number | null;
  tool_name: string;
}

export interface StepSearchOrigin {
  target: StepSearchTarget;
  startedAt: string | null;
}

export type StepBehavior =
  | "all"
  | "rejected"
  | "failed"
  | "recovered"
  | "repeated";
export interface StepSearchFilters extends StepSearchTarget {
  started_from: string;
  started_to: string;
  behavior: StepBehavior;
  page_size: number;
}
export type StepSearchRequest = StepSearchFilters & {
  cursor?: string;
  snapshot_id?: string;
};

export interface MatchedStep extends StepSearchTarget {
  trajectory_id: string;
  node_id: string;
  span_id: string;
  trace_id: string;
  step_order: number;
  started_at: string;
  duration_ms: number | null;
  node_kind: string;
  step_status: string;
  dispatched: boolean;
  same_target: boolean | null;
  parameters_changed: boolean | null;
  result_changed: boolean | null;
  recovered_by: string | null;
  error_code: string | null;
  evidence_complete: boolean;
}

export interface StepSearchHit extends TraceSegment {
  conversation_id: number;
  execution_status: string | null;
  capture_status: string | null;
  last_hit: string;
  opinion_flag: MatchedReply["opinion_flag"];
  reply_source: Source | null;
  reply_execution_count: number;
  steps: MatchedStep[];
}

export interface StepSearchPage {
  items: StepSearchHit[];
  execution_count: number;
  step_count: number;
  dispatch_count: number;
  reply_count: number;
  unlinked_execution_count: number;
  coverage: "partial" | "complete";
  next_cursor: string | null;
  snapshot_id: string;
}

export interface StepVerification {
  outcome: "passed" | "failed" | "unknown";
  reason: string;
}

export interface TrajectoryNode {
  search_target?: StepSearchTarget;
  business_status?: string;
  recovered_by?: string;
  truncated?: string[];
  parameters_changed?: boolean;
  result_changed?: boolean;
  trajectory_id?: string;
  round_no?: number;
  execution_root_id?: string;
  matches_filters?: boolean;
  id: string;
  parent_id: string | null;
  display_trace_id: string;
  kind: "agent" | "model" | "tool" | "phase" | string;
  name: string;
  status: string;
  failure_reason?: string;
  tool_argument_rejection?: ToolArgumentRejection;
  agent_version_no: number | null;
  agent_version_name: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  usage: Usage | null;
  ttft_ms: number | null;
  throughput: number | null;
  direct_child_count: number;
  model_call_count: number | null;
  tool_call_count: number | null;
  business_tool_call_count?: number | null;
  executor_call_count?: number | null;
  model: string | null;
  user: string;
  user_id: string;
  input: ContentReference;
  output: ContentReference;
  reasoning: ContentReference;
  raw?: ContentReference;
  attributes: Record<string, unknown>;
  source: { trace_id: string; span_id: string; export_seq: string };
}
export interface SnapshotPreparation {
  preparing: true;
  processed_bytes: number;
  total_bytes: number;
  resume_cursor: string;
  catchup_id?: string;
  catchup_bytes?: number;
}
export interface SnapshotPage {
  snapshot_id: string;
  conversation_id: string;
  trajectory_id: string;
  root_node_id: string | null;
  nodes: TrajectoryNode[];
  context_nodes: TrajectoryNode[];
  next_cursor: string | null;
  coverage: Coverage;
  scope: { kind: string; complete: boolean; aggregates: string };
}
export interface ContentChunk {
  text: string;
  offset: number;
  next_offset: number;
  complete: boolean;
  offset_unit: "utf8_bytes";
  byte_count: number;
  char_count: number;
}
export interface CleanupSchedule {
  tenant_id: string | null;
  cleanup_time: string;
  timezone: string;
  enabled: boolean;
  retention_days: number;
  all_tenants?: boolean;
  mixed?: boolean;
  tenant_count?: number;
}

export interface CleanupResult {
  cutoff_at: string;
  scanned_runs: number;
  deleted_runs: number;
  deleted_bytes: number;
  skipped_active: number;
  pending_runs: number;
  failed_runs: number;
  next_cursor: string | null;
  done: boolean;
}

export interface RoundInputPreview {
  trajectory_id: string;
  question_preview?: string | null;
  input_preview?: string | null;
}

export interface TrajectoryExecution {
  source?: Source;
  core_type?: "smolagents" | "jiuwen" | null;
  trajectory_id: string;
  round_no: number;
  turn_no: number;
  root_agent_id: string | null;
  root_agent_version_no: number | null;
  root_agent_version_name: string | null;
  business_status: string;
  availability: string;
  matches_filters: boolean;
}
export interface ConversationPage {
  snapshot_id: string;
  conversation_id: string;
  executions: TrajectoryExecution[];
  next_cursor: string | null;
  coverage: Coverage;
  availability: string;
  active_execution_count: number;
}

export interface ImportedTrajectory {
  row: TrajectoryRecord;
  coverage: Coverage;
  pages: {
    run: TrajectoryExecution;
    snapshot: SnapshotPage | null;
    directory?: never;
  }[];
}

export interface SavedTrajectoryRecord {
  import_id: string;
  filename: string;
  imported_at: string;
  size_bytes: number;
  row: TrajectoryRecord;
}

export interface SavedTrajectory {
  item: SavedTrajectoryRecord;
  trajectory: ImportedTrajectory;
}

export interface SavedTrajectoriesPage {
  items: SavedTrajectoryRecord[];
  total: number;
  page: number;
  page_size: number;
}

export interface SavedImportsSort {
  sort_by: "filename" | "imported_at";
  sort_order: "asc" | "desc";
}
