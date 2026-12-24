// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export type ComponentId =
  | "prompt"
  | "skill_description"
  | "skill_content"
  | "skill_script"
  | "tool_description"
  | "tool_parameter_description"
  | "tool_config";
export interface Source {
  conversation_id: number;
  assistant_message_id: number;
  reply_revision: number;
  feedback_revision: number;
}
export interface ExecutionSource {
  conversation_id: number;
  trajectory_id: string;
}
export type TraceSource = Source | ExecutionSource;
export interface TraceSegment {
  feedback?: Pick<
    MatchedReply,
    "opinion_flag" | "has_comment" | "comment_preview"
  > &
    Partial<Pick<MatchedReply, "question_preview" | "answer_preview">>;
  models?: string[];
  duration_ms?: number | null;
  total_tokens?: number | null;
  trajectory_id: string;
  turn_no: number;
  agent_id: string | null;
  agent_version_no: number | null;
  status: string;
  started_at: string | null;
}
export type TraceSelection =
  | MatchedReply
  | (TraceSegment & { source: ExecutionSource });
export interface MatchedReply {
  segments?: TraceSegment[];
  source: Source;
  root_agent_id: string;
  agent_version_no?: number | null;
  started_at: string;
  question_preview: string;
  answer_preview: string;
  opinion_flag: "Y" | "N" | null;
  has_comment: boolean;
  comment_preview?: string;
  execution_count: number;
}
export interface TraceCase {
  source: Source;
  inputs: { query: string; attachment_refs?: string[]; context?: string };
  label: { answer: string; requirements?: string[] };
  session_id?: string;
  turn_order?: number;
}
export interface TraceDraft extends TraceCase {
  answer?: string;
  opinion_flag?: "Y" | "N" | null;
  comment?: string;
  agent_id?: number | null;
  agent_version_no?: number | null;
  duplicate?: boolean;
  excluded?: boolean;
}
export interface TraceReview {
  drafts: TraceDraft[];
  missing: { source: Source; reason: string }[];
}
export interface TaskTraceDraft extends Omit<
  TraceDraft,
  "source" | "excluded"
> {
  verified?: boolean;
  source: TraceSource;
  missing?: string[];
}
export interface TaskTracePreview {
  drafts: TaskTraceDraft[];
  missing: { source: TraceSource; reason: string }[];
}
export type EvolutionScope =
  | {
      scope_mode: "auto";
    }
  | { scope_mode: "custom"; components: ComponentId[] };
export interface EvaluationParams {
  evaluation_set_id: number;
  primary_evaluator_id: number;
  required_evaluator_ids?: number[];
}
export interface StartValues extends Partial<EvaluationParams> {
  diagnosis?: { history_id: number; finding_ids: string[] };
  trace_sources?: DiagnosisSource[];
  issues?: {
    cause: string;
    expected: string;
    verification: string;
    evidence: StepReference[];
    counterevidence?: StepReference[];
  }[];
  cases?: PrivateCase[];
  matched_cases?: PrivateCase[];
  target_case_ids?: number[];
  title?: string;
  objective?: string;
  source_evaluation_id?: number;
  agent_id?: number;
  agent_version_no?: number;
  focus_case_ids?: number[];
  case_ids?: number[];
  max_rounds?: number;
  batch_size?: number;
  max_agent_runs?: number;
  scope_mode?: "auto" | "custom";
  components?: ComponentId[];
}
export interface ScopeOption {
  component: ComponentId;
  available: boolean;
  target_count: number;
  reason?: string;
  targets?: {
    binding_id: number;
    tool_id?: number;
    name?: string;
    skill_id?: number;
    field_path: string;
    value?: number | string;
    type?: string;
    min?: number;
    max?: number;
  }[];
}
export interface Preview {
  validation_missing?: string[];
  matched_rule?: string;
  editable_targets?: {
    component: ComponentId;
    field_path: string;
    binding_id?: number;
    name?: string;
    value?: string | number;
  }[];
  can_start: boolean;
  reasons: string[];
  case_count: number;
  source_case_count?: number | null;
  available_case_count: number;
  prefix_case_ids: number[];
  run_estimate: number;
  baseline_runs?: number;
  min_agent_runs?: number;
  component_options: ScopeOption[];
  resolved_components: ComponentId[];
  core: string;
  runtime_build: string;
  config_digest: string;
}
export interface Target {
  kind: "agent_version" | "workbench_mount";
  agent_id?: number;
  base_version?: number;
  binding_id?: number;
  conversation_id?: number;
  expected_version?: number;
  skill_id?: number;
}
export interface Release {
  resource_versions?: Array<{
    kind: "skill" | "tool";
    name: string;
    binding_id: number;
    version_no: number;
    previous_no?: number;
  }>;
  agent_version_no?: number;
  skill_id?: number;
  skill_ids?: number[];
  workbench_version?: number;
  reason?: string;
  published_at?: string;
  published_by?: string;
}
export interface OnlineRequest {
  source: Source;
  request_id: string;
  objective: string;
  action: "suggest" | "draft_skill";
  include_script: boolean;
}
export interface SkillValue {
  tags?: string[];
  files?: Record<string, string>;
  name: string;
  description: string;
  content: string;
}
export type FieldValue = string | number | boolean | null | SkillValue;
export interface Change {
  component: ComponentId | "new_skill";
  field_path: string;
  before?: FieldValue;
  after?: FieldValue;
  binding_id?: number;
  skill_id?: number;
  tool_id?: number;
  name?: string;
  restricted?: boolean;
  origin?: EvolutionAttempt;
}
export interface EvolutionAttempt {
  failure?: {
    case_id?: number;
    question?: string;
    step: string;
    total: number;
    completed: number;
    prefix?: boolean;
    turn?: number;
    execution_id?: string;
  };
  rule_warning?: string | null;
  attempt_id: number;
  attempt_no: number;
  parent_id?: number | null;
  candidate_id?: number;
  candidate_status?: string;
  operation?: string;
  discarded?: boolean;
  review_rejected?: boolean;
  phase: string;
  run_count?: number;
  result: string;
  reason?: string;
  report_ref?: string;
  report_evaluation_id?: number;
  planner?: "nexent_trace" | "jiuwen_rsi";
  generator?: "jiuwen_editor" | "nexent_field";
  diagnosis_category?: string;
  gaps?: { issue_id: string; reason: string }[];
  recommended_action?: string;
  target_ids?: number[];
  component?: Change["component"];
  field_path?: string;
  binding_id?: number;
  tool_id?: number;
  skill_id?: number;
  rationale?: string;
  expected_behavior?: string;
  diagnosis?: string;
  evidence?: unknown;
  actual_answer?: string;
  expected_answer?: string;
}
export interface StageSummary {
  process?: {
    evaluator_id: number;
    name: string;
    counts: Record<string, [number, number]>;
  }[];
  total?: number;
  passed?: number;
  before_passed?: number;
  after_passed?: number;
  score?: number;
  report_evaluation_id?: number;
  reason?: string;
  regressions?: number[];
  improvements?: number[];
}
export interface ExecutionEvidence {
  case_id: number;
  execution_id: string;
  effects?: {
    component: string;
    binding_id?: number;
    field_path: string;
    observed: boolean;
    skill_read?: boolean;
    script_calls?: { path: string; sha256: string; success: boolean }[];
    called?: boolean;
    values?: (number | boolean)[];
  }[];
}
export interface Validation extends StageSummary, Partial<EvaluationParams> {
  rule_warning?: string;
  stability?: StageSummary;
  baseline?: StageSummary;
  from_baseline?: StageSummary;
  case_changes?: {
    case_id: number;
    before?: number;
    after?: number;
    passed?: boolean;
  }[];
  destination?: Target;
  case_groups?: CaseGroups;
  missing_groups?: (keyof CaseGroups)[];
  target?: StageSummary;
  full?: StageSummary;
  joint?: StageSummary;
  target_ids?: number[];
  evidence?: ExecutionEvidence[];
}
export type CandidateAction =
  | "trial"
  | "revise"
  | "validate"
  | "approve"
  | "reject"
  | "publish";
export type TaskAction = "cancel" | "retry" | "draft" | "dismiss";
export interface EvolutionCandidate {
  candidate_id: number;
  task_id: number;
  attempt_id: number;
  parent_id?: number;
  status: string;
  operation?: string;
  content_digest: string;
  delta: Change;
  cumulative_diff: Change[];
  actions: CandidateAction[];
  reason?: string;
  can_publish?: boolean;
  validation?: Validation;
  target?: Target;
  approved_target?: Target;
  release?: Release;
  evidence_refs?: unknown;
}
export interface TaskRow {
  display_candidate_id?: number | null;
  latest_attempt_id?: number;
  latest_phase?: string;
  task_id: number;
  title: string;
  kind: "online" | "offline";
  trigger?: "auto" | "manual";
  agent_id?: number;
  agent_name?: string;
  agent_version_no?: number;
  scope_mode?: "auto" | "custom";
  resolved_components?: ComponentId[];
  source_summary?: Partial<Source> & {
    evaluation_set_id?: number;
    origin?: string;
    private_set?: boolean;
    source_evaluation_id?: number;
    evaluation_set_name?: string;
    workbench_version?: number;
  };
  suggestion?: {
    kind?: string;
    findings?: DiagnosisFinding[];
    title?: string;
    summary?: string;
    requirements?: string | string[];
  };
  created_at?: string;
  display_status: string;
  status: string;
  stop_reason?: string;
  candidate_count: number;
  selected_candidate_id?: number | null;
  approved_candidate_id?: number | null;
  candidate_status?: string;
  actions: TaskAction[];
  candidate_actions?: CandidateAction[];
  validation_summary?: Validation;
  release?: Release;
}
export interface EvolutionTask extends TaskRow {
  diagnosis?: StartValues["diagnosis"];
  trace_sources?: TraceSource[];
  validation_input?: CandidateInput;
  review_reason?: string;
  validation_missing?: string[];
  evaluation_scope?: {
    case_count: number;
    available_case_count: number | null;
    focus_case_count: number;
  };
  attempts: EvolutionAttempt[];
  base_version?: number;
  production_version?: number;
  max_rounds?: number;
  max_agent_runs?: number | null;
  consumed_runs?: number;
  objective?: string;
}
export interface TaskFilters {
  kind?: "online" | "offline";
  status?: string;
  display_status?: string;
  agent_id?: number;
  conversation_id?: number;
  keyword?: string;
  pending_only?: boolean;
  page?: number;
  page_size?: number;
}
export interface TaskList {
  items: TaskRow[];
  total: number;
  page: number;
  page_size: number;
  pending_count?: number;
}
export type CaseGroups = Record<
  "positive" | "varied_input" | "negative" | "regression",
  number[]
>;
export interface PrivateCase {
  set_ref?: { evaluation_set_id: number; evaluation_set_case_id: number };
  inputs: TraceCase["inputs"];
  label: { answer?: string; requirements?: string[] };
  review: "human_verified";
  is_target: boolean;
  source?: TraceSource;
  session_id?: string;
  turn_order?: number;
}
export interface CandidateInput extends Partial<EvaluationParams> {
  cases?: PrivateCase[];
  target?: Target;
  release_note?: string;
  reason?: string;
  value?: FieldValue;
  case_groups?: CaseGroups;
  matched_cases?: PrivateCase[];
  target_case_ids?: number[];
}
export interface ReportInput {
  status: string;
  agent_evaluation_id: number;
  agent_id: number;
  agent_version_no: number;
  evaluation_set_id: number | null;
  evaluator_config?: { evaluator_ids?: number[]; no_set_mode?: boolean };
}
export interface EvolutionSource {
  task_id: number;
  candidate_id: number;
}

export type DiagnosisSource =
  | TraceSource
  | { agent_evaluation_id: number; agent_evaluation_case_id: number };
export interface DiagnosisRequest {
  sources: DiagnosisSource[];
  mode: "auto" | "deep";
  objective: string;
}
export interface StepReference {
  agent_id?: number | string | null;
  agent_version_no?: number | null;
  agent_evaluation_id?: number;
  agent_evaluation_case_id?: number;
  conversation_id?: number;
  trajectory_id?: string;
  node_id?: string;
  span_id?: string;
  trace_id?: string;
  name?: string;
  business_status?: string;
  recovered_by?: string;
}
export interface DiagnosisFilters {
  since?: string;
  until?: string;
  agent?: string;
  source?: string;
  result?: string;
  keyword?: string;
}
export interface DiagnosisHistoryRow {
  job_status?: "queued" | "running";
  processed?: number;
  total?: number;
  history_id: number;
  create_time: string;
  title?: string;
  agents?: string[];
  unavailable?: boolean;
  summary: Record<string, number>;
}
export interface DiagnosisFinding {
  agent_id?: number;
  agent_version_no?: number;
  blocked?: "manual" | "readOnly" | "versionRequired";
  id: string;
  phenomenon: string;
  impact: string;
  cause: string;
  alternative: string;
  expected: string;
  expected_answer?: string;
  verification: string;
  suggestion?: string;
  owner?: string;
  missing: string[];
  evidence: StepReference[];
  counterevidence: StepReference[];
}
export interface DiagnosisReport {
  job_status?: "queued" | "running" | "completed" | "failed";
  processed?: number;
  create_time?: string;
  title?: string;
  agents?: string[];
  evaluation?: ReportInput;
  tasks?: Record<
    string,
    { task_id: number; status: string; published_version?: number }[]
  >;
  history_id?: number;
  method: "trace_agent" | "jiuwen_rsi";
  counts: Record<string, number>;
  model_calls?: number;
  groups: {
    agent_id?: string | number | null;
    agent_version_no?: number | null;
    cause: string;
    affected: number;
    failed?: number;
    insufficient_evidence?: number;
    finding_ids: string[];
  }[];
  items: {
    source: DiagnosisSource;
    evaluation_set_case_id?: number;
    question?: string;
    answer?: string;
    reference?: string;
    feedback?: string;
    user_expectation?: string;
    agent_name?: string;
    title?: string;
    status:
      | "running"
      | "findings"
      | "no_findings"
      | "insufficient_evidence"
      | "failed";
    model_calls?: number;
    statistics?: Record<string, number | null>;
    process?: {
      execution_id: string;
      steps: {
        order: number;
        name: string;
        success?: boolean;
        parameters_changed?: boolean;
        result_changed?: boolean;
      }[];
    };
    findings: DiagnosisFinding[];
    missing: string[];
    segments: {
      trajectory_id: string;
      agent_id?: string;
      agent_version_no?: number;
      complete: boolean;
    }[];
  }[];
}
