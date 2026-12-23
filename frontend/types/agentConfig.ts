// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

// Agent Configuration Types
import type { Dispatch, SetStateAction } from "react";
import type { MyAgentRepositoryInfoItem } from "@/types/agentRepository";
import type { GrantDraft } from "./resourceGrant";

import { ChatMessageType } from "./chat";

export type AgentConfigUpdate = Partial<
  Pick<
    Agent,
    | "name"
    | "enable_context_manager"
    | "display_name"
    | "author"
    | "model"
    | "model_ids"
    | "max_step"
    | "requested_output_tokens"
    | "is_main_agent"
    | "provide_run_summary"
    | "allow_chat_metadata"
    | "allow_mcp_header_passthrough"
    | "enable_protocol_repair_retry"
    | "enable_memory"
    | "description"
    | "prompt"
    | "business_description"
    | "business_logic_model_id"
    | "business_logic_model_name"
    | "verification_config"
    | "grant"
    | "is_a2a"
    | "greeting_message"
    | "example_questions"
    | "model_params_override"
  >
>;

export interface AgentVerificationConfig {
  enabled: boolean;
  step_verification_enabled: boolean;
  final_verification_enabled: boolean;
  llm_verification_enabled?: boolean;
  max_final_rounds: number;
  strictness: "lenient" | "balanced" | "strict";
  fail_policy: "repair_then_controlled_summary" | "warn";
  pass_score?: number;
  critical_events: Array<
    | "tool_precheck"
    | "tool_result"
    | "retrieval"
    | "code_execution"
    | "handoff"
    | "final_answer"
  >;
  guardrail_config?: GuardrailConfig;
}

// Guardrail types

export type GuardrailSeverity = "block" | "mask" | "pass";

export interface GuardrailRule {
  /** Human-readable rule identifier */
  name: string;
  /** Regular expression in Python re syntax */
  pattern: string;
  /** Action when pattern matches */
  severity: GuardrailSeverity;
  /** Optional explanation shown in configuration UI */
  description?: string;
}

export interface GuardrailConfig {
  /** Master switch; when false the engine is not created */
  enabled: boolean;
  /** Ordered pattern rules; first match wins */
  rules: GuardrailRule[];
  /** Fallback severity when a matched rule has unknown severity */
  default_action: GuardrailSeverity;
}

export const DEFAULT_GUARDRAIL_RULES: GuardrailRule[] = [];

export const DEFAULT_GUARDRAIL_CONFIG: GuardrailConfig = {
  enabled: false,
  rules: [...DEFAULT_GUARDRAIL_RULES],
  default_action: "pass",
};

export const DEFAULT_AGENT_VERIFICATION_CONFIG: AgentVerificationConfig = {
  enabled: false,
  step_verification_enabled: true,
  final_verification_enabled: true,
  llm_verification_enabled: true,
  max_final_rounds: 2,
  strictness: "balanced",
  fail_policy: "repair_then_controlled_summary",
  pass_score: 0.75,
  critical_events: [
    "tool_precheck",
    "tool_result",
    "retrieval",
    "code_execution",
    "handoff",
    "final_answer",
  ],
  guardrail_config: { ...DEFAULT_GUARDRAIL_CONFIG },
};

// ========== Core Interfaces ==========

export interface PublishedAgent {
  id: string;
  knowledge_sources?: Agent["knowledge_sources"];
  agent_id: number;
  name: string;
  display_name?: string;
  description: string;
  author?: string;
  author_cas_username?: string | null;
  unavailable_reasons?: string[];
  model_ids?: number[];
  model_names?: string[];
  /** Single model name resolved from model_ids for display purposes */
  model_name?: string;
  is_available?: boolean;
  is_new?: boolean;
  group_ids?: string;
  permission?: "EDIT" | "READ_ONLY";
  current_version_no?: number;
  greeting_message?: string;
  example_questions?: string[];
  allow_chat_metadata?: boolean;
  allow_mcp_header_passthrough?: boolean;
  /** Agent-owned model inference snapshots used by the chat runtime. */
  model_params_override?: Record<string, ModelParamsOverrideEntry> | null;
  enable_protocol_repair_retry?: boolean;
  enable_memory?: boolean;
  icon_url?: string;
  tags?: string[];
}

export type AgentDiscoveryTab = "all" | "recent" | "favorites";

export interface AgentDiscoveryRequest {
  tab: AgentDiscoveryTab;
  page: number;
  pageSize: number;
  search?: string;
  agentIds?: readonly number[];
}

export interface AgentDiscoveryPage {
  items: PublishedAgent[];
  total: number;
}

export interface ModelParamsOverrideEntry {
  parameter_values?: Record<string, unknown>;
  context_window_tokens?: number;
  custom_overrides?: Record<string, unknown>;
  /** Historical fields accepted only while reading older Agent versions. */
  temperature?: number | null;
  top_p?: number | null;
  extra_params?: Record<string, unknown> | null;
}

export type CollaboratorCandidate = Pick<
  Agent,
  | "id"
  | "name"
  | "display_name"
  | "description"
  | "tags"
  | "current_version_no"
  | "version_name"
>;

export interface Agent {
  id: string;
  name: string;
  display_name?: string;
  description: string;
  tags?: string[];
  author?: string;
  author_cas_username?: string | null;
  /** Nexent user_id of the agent creator (owner). */
  created_by?: string | null;
  create_time?: string;
  update_time?: string;
  version_label?: string | null;
  version_create_time?: string | null;
  unavailable_reasons?: string[];
  model: string;
  model_ids?: number[];
  model_names?: string[]; // Model display names resolved from model_ids for list/detail responses
  max_step: number;
  requested_output_tokens?: number | null;
  /**
   * v2.6.0: Per-agent overrides for model inference params.
   * Shape: { "<model_id>": { temperature?: number|null, top_p?: number|null, extra_params?: Record<string, unknown>|null } }
   * NULL/undefined means inherit the model's default values.
   */
  model_params_override?: Record<string, ModelParamsOverrideEntry> | null;
  is_main_agent?: boolean;
  provide_run_summary: boolean;
  allow_chat_metadata?: boolean;
  allow_mcp_header_passthrough?: boolean;
  enable_protocol_repair_retry?: boolean;
  enable_memory?: boolean;
  enable_context_manager?: boolean;
  is_a2a?: boolean;
  verification_config?: AgentVerificationConfig;
  tools: Tool[];
  /** Configuration-only retrieval flags for the published version, including worker and Skill tools. */
  knowledge_sources?: { local: boolean; aidp: boolean };
  skills?: Skill[]; // Skills configured for this agent
  prompt?: string;
  business_description?: string;
  business_logic_model_name?: string;
  business_logic_model_id?: number;
  is_available?: boolean;
  /**
   * Frontend-only marker for a soft-deleted Agent placeholder used to open its
   * history read-only. Never set on Agents from the selectable list.
   */
  is_deleted?: boolean;
  is_new?: boolean;
  sub_agent_id_list?: number[];
  sub_agent_relations?: Array<{
    agent_id: number;
    agent_name?: string;
    version_no: number | null;
    version_name?: string;
    bound_version_no?: number | null;
    bound_version_name?: string | null;
    bound_version_available?: boolean;
    current_published_version_no?: number | null;
    current_published_version_name?: string | null;
  }>;
  external_sub_agent_id_list?: number[]; // External A2A agent IDs
  /** Summary of the group grants; the list shows it as group names. */
  group_ids?: number[];
  ingroup_permission?: "EDIT" | "READ_ONLY" | "PRIVATE";
  /**
   * Group grants being edited. Responses do not include it; read the stored
   * grants with `getResourceGrants` and send a change as `grant` of an update.
   */
  grant?: GrantDraft;
  /**
   * Per-agent permission returned by /agent/list.
   * EDIT: editable, READ_ONLY: read-only.
   */
  permission?: "EDIT" | "READ_ONLY";
  /** When true, system prompts were withheld (ASSET_OWNER agent viewed by non-ASSET_OWNER caller). */
  prompts_hidden?: boolean;
  current_version_no?: number;
  version_name?: string;
  is_a2a_server?: boolean;
  greeting_message?: string;
  example_questions?: string[];
  icon_url?: string;
  latest_review?: {
    review_id: string;
    status: "pending_review" | "approved" | "rejected";
  } | null;
  repository_info?: MyAgentRepositoryInfoItem[];
}

export interface Tool {
  config_source?: "tool";
  is_skill_dependency_only?: boolean;
  updated_by_cas_username?: string | null;
  id: string;
  name: string;
  origin_name?: string;
  description: string;
  description_zh?: string;
  source?: string;
  initParams: ToolParam[];
  is_available?: boolean;
  is_user_selectable?: boolean;
  blocked_by_denylist?: boolean;
  /**
   * The caller holds no grant for the MCP service this tool belongs to, so it
   * cannot be added to an Agent. Set by the tool list only; a tool already
   * selected on an Agent stays listed so that it can be removed.
   */
  mcp_grant_missing?: boolean;
  create_time?: string;
  usage?: string;
  inputs?: string;
  category?: string;
  labels?: string[];
  /** Captured MCP protocol title (annotations.title / title); display-only. */
  protocol_title?: string | null;
  /** Source-merged human-facing display text per locale; null fields fall back. */
  display_text?: ToolDisplayTextPack;
  /** Whether the current user may edit this tool's display text (service permission). */
  display_text_editable?: boolean;
  /**
   * Knowledge base display names associated with this tool.
   * This is populated when the tool (e.g., knowledge_base_search) has knowledge bases configured.
   * Used to pass knowledge base names to prompt generation without requiring database lookup.
   */
  display_names?: string[];
  /**
   * Reasons why this tool may be unavailable.
   * E.g., ["mcp_model_unavailable"] when the selected model has been deleted.
   */
  unavailable_reasons?: string[];
}

/** Resolved human-facing display text for one locale (source-merged single value). */
export interface ToolDisplayTextEntry {
  display_name?: string | null;
  display_description?: string | null;
}

/** Display text pack keyed by locale; absent locales/fields fall back to raw tool text. */
export interface ToolDisplayTextPack {
  zh?: ToolDisplayTextEntry;
  en?: ToolDisplayTextEntry;
}

export type ToolDisplayLocale = "zh" | "en";

/** Request payload for editing one locale of an MCP tool's display text. */
export interface ToolDisplayTextUpdateRequest {
  tool_id: number;
  locale: ToolDisplayLocale;
  display_name?: string | null;
  display_description?: string | null;
}

export interface ToolParam {
  configured?: boolean;
  name: string;
  type: "string" | "number" | "boolean" | "array" | "object" | "Optional";
  required: boolean;
  value?: any;
  description?: string;
  description_zh?: string;
  default?: string;
  depends_on?: string;
  /** Pydantic Field validation constraints (ge/le/gt/lt/...) persisted by the backend. */
  constraints?: ToolParamConstraints;
}

export interface ToolParamConstraints {
  ge?: number;
  gt?: number;
  le?: number;
  lt?: number;
  min_length?: number;
  max_length?: number;
  // multiple_of?: number;
}

export interface AidpKnowledgeBaseItem {
  bind_lib_type?: string | null;
  bind_lib_id?: number | string | null;
  kds_id: string;
  kds_name: string;
  description?: string;
  document_count?: number;
  chunk_count?: number;
  /** Effective permission for the current user: "EDIT" / "READ_ONLY" / null. */
  permission?: "EDIT" | "READ_ONLY" | null;
  /** Group-level permission configured for the KB: "EDIT" / "READ_ONLY" / "PRIVATE". */
  ingroup_permission?: "EDIT" | "READ_ONLY" | "PRIVATE";
  /** Group IDs granted the in-group permission. Ignored when PRIVATE. */
  group_ids?: number[];
  /** Nexent user_id of the KB creator (owner). */
  created_by?: string;
  /** Lifecycle status; non-ACTIVE rows are still rendered but flagged. */
  resource_status?:
    | "ACTIVE"
    | "CREATING"
    | "DELETE_PENDING"
    | "ORPHANED"
    | "UNAVAILABLE";
  /** ISO-8601 creation timestamp from AIDP (normalized from ``create_time``). */
  created_at?: string;
  /** ISO-8601 last-modified timestamp from AIDP (normalized from ``update_time``). */
  updated_at?: string;
  /** Embedding model name configured for this KB in AIDP. */
  embedding_model?: string;
  /** Whether this AIDP knowledge base supports multimodal content. */
  is_multimodal?: boolean;
  /** Sensitive word interception for files ingested after it is enabled. */
  sensitive_intercept_enable?: number | null;
}

export interface AidpKnowledgeBaseListResponse {
  value: AidpKnowledgeBaseItem[];
  total_count?: number;
  next_link?: string | null;
  has_more?: boolean;
  /** Whether `total_count` comes from the AIDP Count API (true) or is a
   *  fallback estimate when Count fails (false). When false the frontend
   *  should treat the total as approximate and avoid displaying "共 N 条". */
  total_reliable?: boolean;
}

export interface SkillParam {
  constraints?: ToolParamConstraints;
  bindingToolId?: number;
  bindingToolName?: string;
  name: string;
  configured?: boolean;
  sensitive?: boolean;
  changed?: boolean;
  type: "string" | "number" | "boolean" | "array" | "object" | "Optional";
  required: boolean;
  value?: any;
  description_en?: string;
  description_zh?: string;
  depends_on?: string;
}

export type SharedSkillConfigEdits = Record<number, Record<string, unknown>>;

// ========== Data Interfaces ==========

export interface AgentConfigDataResponse {
  businessLogic: string;
  systemPrompt: string;
}

// Tool group interface
export interface ToolGroup {
  key: string;
  label: string;
  tools: Tool[];
  subGroups?: ToolSubGroup[];
}

// Tool sub-group interface for secondary grouping
export interface ToolSubGroup {
  key: string;
  label: string;
  tools: Tool[];
}

// Skill interface for skill management
export interface Skill {
  tool_id?: number;
  tool_name?: string;
  blocked_by_denylist?: boolean;
  config_source?: "tool";
  skill_id: number;
  tenant_id?: string;
  name: string;
  description: string;
  source: string;
  tags?: string[];
  content?: string;
  config_schemas?: SkillParam[] | null;
  config_values?: Record<string, any> | null;
  tool_ids?: number[];
  group_ids?: number[];
  ingroup_permission?: "EDIT" | "READ_ONLY" | "PRIVATE" | null;
  permission?: "EDIT" | "READ_ONLY";
  created_by?: string | null;
  updated_by?: string | null;
  update_time?: string;
  create_time?: string;
}

// Skill group interface for tab organization
export interface SkillGroup {
  key: string;
  label: string;
  skills: Skill[];
}

// Skill with installation status for tenant creation flow
export type SkillInstallStatus =
  "installable" | "installed" | "resource_missing";

export interface InstallableSkill {
  skill_id: number;
  name: string;
  description: string;
  source: string;
  status: SkillInstallStatus;
}

// Tree structure node type
export interface TreeNodeDatum {
  name: string;
  type?: string;
  color?: string;
  count?: string;
  children?: TreeNodeDatum[];
  depth?: number;
  attributes?: { toolType?: string };
}

// ========== Component Props Interfaces ==========

// Main component props interface for AgentSetupOrchestrator
export interface AgentSetupOrchestratorProps {
  businessLogic: string;
  setBusinessLogic: (value: string) => void;
  businessLogicError?: boolean;
  selectedTools: Tool[];
  setSelectedTools: Dispatch<SetStateAction<Tool[]>>;
  isCreatingNewAgent: boolean;
  setIsCreatingNewAgent: (value: boolean) => void;
  mainAgentModel: string | null;
  setMainAgentModel: (value: string | null) => void;
  mainAgentModelId: number | null;
  setMainAgentModelId: (value: number | null) => void;
  mainAgentMaxStep: number;
  setMainAgentMaxStep: (value: number) => void;
  businessLogicModel: string | null;
  setBusinessLogicModel: (value: string | null) => void;
  businessLogicModelId: number | null;
  setBusinessLogicModelId: (value: number | null) => void;
  tools: Tool[];
  subAgentList?: Agent[];
  loadingAgents?: boolean;
  mainAgentId: string | null;
  setMainAgentId: (value: string | null) => void;
  setSubAgentList: (agents: Agent[]) => void;
  enabledAgentIds: number[];
  setEnabledAgentIds: (ids: number[]) => void;
  onEditingStateChange?: (isEditing: boolean, agent: any) => void;
  onToolsRefresh: (showSuccessMessage?: boolean) => void | Promise<any>;
  agentName?: string;
  setAgentName?: (value: string) => void;
  agentDescription?: string;
  setAgentDescription?: (value: string) => void;
  agentDisplayName?: string;
  setAgentDisplayName?: (value: string) => void;
  agentAuthor?: string;
  setAgentAuthor?: (value: string) => void;
  onDebug?: () => void;
  getCurrentAgentId?: () => number | undefined;
  onExportAgent?: () => void;
  onDeleteAgent?: () => void;
  editingAgent?: any;
  onExitCreation?: () => void;
  isEmbeddingConfigured?: boolean;
  /** notify parent about unsaved state changes */
  onUnsavedChange?: (dirty: boolean) => void;
  /** register a save-all handler for parent to invoke */
  registerSaveHandler?: (handler: () => Promise<void>) => void;
  /** register a reload handler for parent to invoke */
  registerReloadHandler?: (handler: () => Promise<void>) => void;
}

// SubAgentPool component props interface
export interface SubAgentPoolProps {
  onEditAgent: (agent: Agent) => void;
  onCreateNewAgent: () => void;
  onImportAgent: () => void;
  onExitEditMode?: () => void;
  subAgentList?: Agent[];
  loadingAgents?: boolean;
  isImporting?: boolean;
  editingAgent?: Agent | null;
  isCreatingNewAgent?: boolean;
  onCopyAgent?: (agent: Agent) => void;
  onExportAgent?: (agent: Agent) => void;
  onDeleteAgent?: (agent: Agent) => void;
}

// ToolPool component props interface
export interface ToolPoolProps {
  selectedTools: Tool[];
  onSelectTool: (tool: Tool, isSelected: boolean) => void;
  onToolConfigSave?: (tool: Tool) => void;
  tools?: Tool[];
  loadingTools?: boolean;
  mainAgentId?: string | null;
  localIsGenerating?: boolean;
  onToolsRefresh?: (showSuccessMessage?: boolean) => void | Promise<any>;
  isEditingMode?: boolean;
  isEmbeddingConfigured?: boolean;
  agentUnavailableReasons?: string[];
  toolConfigDrafts?: Record<string, ToolParam[]>;
}

// Simple prompt editor props interface
export interface SimplePromptEditorProps {
  value: string;
  onChange: (value: string) => void;
  height?: string | number;
  bordered?: boolean;
}

// CollaborativeAgentDisplay component props interface
export interface CollaborativeAgentDisplayProps {
  availableAgents: Agent[];
  selectedAgentIds: number[];
  parentAgentId?: number;
  onAgentIdsChange: (newAgentIds: number[]) => void;
  isEditingMode: boolean;
  isGeneratingAgent: boolean;
  className?: string;
  style?: React.CSSProperties;
}

// ToolConfigModal component props interface

// ExpandEditModal component props interface
export interface ExpandEditModalProps {
  open: boolean;
  title: string;
  content: string;
  index: number;
  onClose: () => void;
  onSave: (content: string) => void;
}

// AgentDebugging component props interface
export interface AgentDebuggingProps {
  onAskQuestion: (question: string) => void;
  onStop: () => void;
  isStreaming: boolean;
  messages: ChatMessageType[];
}

// DebugConfig component props interface
export interface DebugConfigProps {
  agentId?: number; // Make agentId an optional prop
}

// McpConfigModal component props interface
export interface McpConfigModalProps {
  visible: boolean;
  onCancel: () => void;
  onBeforeMcpDelete?: () => void | Promise<void>;
  onMcpDeleted?: () => void | Promise<void>;
}

// ========== Agent Call Relationship Interfaces ==========

// Agent call relationship related types
export interface AgentCallRelationshipTool {
  tool_id: string;
  name: string;
  type: string;
}

export interface AgentCallRelationshipSubAgent {
  agent_id: string;
  name: string;
  tools: AgentCallRelationshipTool[];
  sub_agents: AgentCallRelationshipSubAgent[];
  depth?: number;
}

export interface AgentCallRelationship {
  agent_id: string;
  name: string;
  tools: AgentCallRelationshipTool[];
  sub_agents: AgentCallRelationshipSubAgent[];
}

export interface AgentCallRelationshipModalProps {
  visible: boolean;
  onClose: () => void;
  agentId: number;
  agentName: string;
}

// Agent call relationship tree node data
export interface AgentCallRelationshipTreeNodeDatum {
  name: string;
  type?: string;
  color?: string;
  count?: string;
  children?: AgentCallRelationshipTreeNodeDatum[];
  depth?: number;
  attributes?: { toolType?: string };
}

// ========== Layout and Configuration Interfaces ==========

// Layout configuration interface
export interface LayoutConfig {
  CARD_HEADER_PADDING: string;
  CARD_BODY_PADDING: string;
  DRAWER_WIDTH: string;
}

// ========== Event Interfaces ==========

// Custom event types for agent configuration
export interface AgentConfigCustomEvent extends CustomEvent {
  detail: AgentConfigDataResponse;
}

// Agent refresh event
export interface AgentRefreshEvent extends CustomEvent {
  detail: any;
}

// ========== MCP Interfaces ==========

// MCP server interface definition
export interface McpServer {
  service_name: string;
  description?: string | null;
  tags?: string[];
  mcp_url: string;
  status: boolean;
  enabled: boolean;
  remote_mcp_server_name?: string;
  remote_mcp_server?: string;
  authorization_token?: string | null;
  custom_headers?: Record<string, string> | null;
  mcp_id: number;
  /**
   * Per-item permission returned by /mcp/list.
   * EDIT: editable, READ_ONLY: read-only.
   */
  permission?: "EDIT" | "READ_ONLY";
  group_ids?: string;
}

// MCP tool interface definition
export interface McpTool {
  name: string;
  description: string;
  parameters?: any;
  /** Tool registry id; absent when the scanned tool is not yet persisted. */
  tool_id?: number | null;
  /** Source-merged human-facing display text per locale. */
  display_text?: ToolDisplayTextPack;
  /** Whether the current user may edit this tool's display text. */
  display_text_editable?: boolean;
}

// MCP container interface definition
export interface McpContainer {
  container_id: string;
  name?: string;
  status?: string;
  mcp_url?: string;
  host_port?: number;
  /**
   * Per-item permission returned by /mcp/containers.
   * EDIT: editable, READ_ONLY: read-only.
   */
  permission?: "EDIT" | "READ_ONLY";
}
