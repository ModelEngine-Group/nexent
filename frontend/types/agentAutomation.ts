// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export type ScheduleMode = "ONCE" | "RECURRING";
export type ScheduleRuleType = "AT" | "INTERVAL" | "CRON";
export type AutomationTaskStatus =
  | "DRAFT"
  | "ACTIVE"
  | "PAUSED"
  | "PAUSED_BY_SYSTEM"
  | "COMPLETED"
  | "DELETED";
export type AutomationTaskListStatus =
  | AutomationTaskStatus
  | "ENABLED"
  | "RUNNING";

export interface AgentAutomationPage<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface ScheduleTrigger {
  mode: ScheduleMode;
  rule_type: ScheduleRuleType;
  timezone: string;
  start_at: string;
  end_at?: string | null;
  cron_expr?: string | null;
  interval_seconds?: number | null;
  max_fire_count?: number | null;
}

export interface CapabilityBinding {
  type: string;
  name: string;
  display_name?: string;
  binding_ref: string;
  reason?: string;
  required?: boolean;
}

export interface AgentAutomationTask {
  task_id: number;
  tenant_id: string;
  user_id: string;
  conversation_id: number;
  agent_id: number;
  agent_name?: string;
  /** True when the bound Agent was soft-deleted; the name is preserved. */
  agent_deleted?: boolean;
  is_running?: boolean;
  agent_version_no?: number | null;
  title: string;
  instruction: string;
  status: AutomationTaskStatus;
  source: string;
  schedule_mode: ScheduleMode;
  schedule_rule_type: ScheduleRuleType;
  schedule_expr?: string | null;
  schedule_config: ScheduleTrigger;
  capability_requirements?: Record<string, unknown>;
  capability_bindings?: CapabilityBinding[];
  runtime_snapshot?: Record<string, unknown>;
  timezone: string;
  next_fire_at?: string | null;
  last_fire_at?: string | null;
  fire_count: number;
  last_run_status?: string | null;
  last_error?: string | null;
  consecutive_failures: number;
  timeout_seconds?: number;
}

export interface AgentAutomationRun {
  run_id: number;
  task_id: number;
  tenant_id: string;
  user_id: string;
  conversation_id: number;
  scheduled_fire_at: string;
  actual_fire_at?: string | null;
  trigger_type: string;
  status: string;
  generated_prompt?: string | null;
  user_message_id?: number | null;
  assistant_message_id?: number | null;
  started_at?: string | null;
  finished_at?: string | null;
  duration_ms?: number | null;
  error_code?: string | null;
  error_message?: string | null;
}

export interface AgentAutomationProposalData {
  ui_state?: "PREPARING";
  proposal_id?: number | null;
  expires_at?: string | null;
  conversation_id?: number | null;
  confidence?: number;
  intent_analysis_source?: "llm" | "rule" | "existing";
  task_content_source?: "llm" | "rule" | "existing";
  executable?: boolean;
  task?: {
    title?: string;
    instruction?: string;
    agent_id?: number;
    agent_name?: string;
    agent_version_no?: number | null;
    model_id?: number | null;
    tool_params?: Record<string, unknown> | null;
    schedule_trigger?: ScheduleTrigger;
  } | null;
  capability_resolution?: {
    executable?: boolean;
    matched_capabilities?: CapabilityBinding[];
    missing_capabilities?: CapabilityBinding[];
    agent_snapshot?: Record<string, unknown>;
  } | null;
  confirmed_task_id?: number;
}

export interface UpdateAutomationProposalPayload {
  title?: string;
  instruction?: string;
  schedule_trigger?: ScheduleTrigger;
}

export interface UpdateAutomationTaskPayload {
  title?: string;
  instruction?: string;
  agent_version_no?: number | null;
  model_id?: number | null;
  tool_params?: Record<string, unknown> | null;
  schedule_trigger: ScheduleTrigger;
  capability_bindings?: CapabilityBinding[];
  timeout_seconds?: number;
}
