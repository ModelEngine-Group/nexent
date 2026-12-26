// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { attachSandboxExecution } from "@/lib/sandboxExecution";
import {
  collectTrace,
  type RetrievalTrace,
} from "@/ext_components/aidp/pages/knowledge-graph/utils/traceGraph";
import { createPlanStore } from "@/lib/planStore";
import type { PlanData } from "@/types/planning";
import { isPlanningEnabled, parseReviewPlan } from "@/lib/planning";
import type { ReviewPlan } from "@/types/planning";

import type { SkillDraftMetadata } from "@/lib/skillDraftMetadata";
import i18next from "i18next";
import { recordNl2AgentState } from "./nl2agent-state-history";
import { describeConversationRunError } from "@/lib/conversationRunError";
import { formatStepLimitWarning } from "@/lib/stepLimitWarning";
import {
  hasRootExecutionError,
  messageExecutionStatus,
} from "@/lib/messageExecutionState";
import { buildHistoricalMessageTiming } from "@/lib/messageTiming";
import { parseTurnMetricsEvent, type TurnMetrics } from "@/lib/turnMetrics";
import {
  persistModelDrafts,
  snapshotModelDrafts,
  acknowledgeModelDrafts,
  bindModelDrafts,
  waitForConversationPreferenceSaves,
} from "@/lib/conversationModelDrafts";
import { firstTurnErrorMessage } from "@/lib/conversationRunError";
import type { TurnModelControls } from "@/features/model-controls/turnControls";
import { rejectModelSelection } from "@/features/model-controls/rejectedSelection";

import type {
  ChatModelAdapter,
  ChatModelRunOptions,
  ChatModelRunResult,
  CompleteAttachment,
  ThreadMessage,
} from "@assistant-ui/react";

import { conversationService } from "@/services/conversationService";
import { clearCachedAssignmentsByResource } from "@/services/tagAssignmentCache";
import { createWorkbenchAgentDraft } from "@/features/workbench/agentCreationDraft";
import { ApiError } from "@/services/api";
import { STATUS_CODES } from "@/const/auth";
import { notifyWorkbenchConfigResolved } from "@/features/workbench/runtimeEvents";
import log from "@/lib/logger";
import { safeUUID } from "@/lib/utils";
import {
  acknowledgeConversationUser,
  getConversationRetryTarget,
} from "@/lib/conversationRetry";
import { completeTrailingToolCalls } from "@/lib/toolCallStatus";
import type { SourceAttributes } from "@/types/source";
import { getAidpImageMarkerKey, getSourceAttributes } from "@/lib/source";
import {
  getKnowledgeSourceAttributes,
  knowledgeImageRequest,
  knowledgeReferenceKey,
  parseKnowledgePictures,
} from "@/lib/knowledgeReference";
import {
  appendClarificationPart,
  isClarificationFallback,
  isHumanInteractionEvent,
  parseClarification,
  renderQuestionText,
} from "@/lib/clarification";
import { stripAnsiControlSequences } from "@/lib/ansi";
import { createReasoningAccumulator } from "@/lib/reasoningAccumulator";
import { createFinalAnswerProjection } from "@/lib/finalAnswerProjection";
import { parseAutomationProposal } from "@/features/agentAutomation/parseProposal";
import { publishAutomationConfirmation } from "@/features/agentAutomation/confirmationEvent";
import { unwrapFinalAnswer } from "@/lib/finalAnswerEnvelope";
import type { SkillParam, ToolParam, ToolDisplayTextPack } from "@/types/agentConfig";
import type {
  ClarificationResponse,
  HumanInteractionEvent,
} from "@/types/clarification";
import { extractMinioFiles } from "../utils/history-attachments";
import { fromMessageAnnotationWireItems } from "../utils/message-annotations";
import type { ArtifactAttachmentLike } from "../utils/conversation-artifacts";

// Backend SSE chunk format
interface ImageMetadata {
  source_file?: string;
  image_url?: string;
}

function parseImageMetadata(value: unknown): ImageMetadata | null {
  if (typeof value !== "string") return null;

  try {
    const metadata = JSON.parse(value) as ImageMetadata;
    return typeof metadata.image_url === "string" ? metadata : null;
  } catch {
    return null;
  }
}

function getRetrievalHighlightTerms(scoreDetails: unknown): string[] {
  if (!scoreDetails || typeof scoreDetails !== "object") return [];
  const terms = (scoreDetails as { retrieval_highlight_terms?: unknown })
    .retrieval_highlight_terms;
  return Array.isArray(terms)
    ? terms.filter((term): term is string => typeof term === "string")
    : [];
}

// Backend SSE chunk format
interface SseChunk extends Partial<SkillDraftMetadata> {
  type: string;
  content: string;
  error_code?: string;
  request_id?: string | null;
  replayUnavailable?: boolean;
  unit_index?: number;
  // Unique ID shared by a tool call and its side-channel output.
  tool_call_id?: string;
  provider_call_id?: string | null;
  is_error?: boolean;
  execution_status?: "completed" | "failed" | "stopped";
  role?: string;
  tool_name?: string;
  tool_arguments?: string | Record<string, unknown>;
  // Optional sub-agent metadata surfaced alongside ``subagent_start`` /
  // ``subagent_end`` boundaries so the frontend can render the nested card
  // without re-parsing the JSON payload.
  agent_id?: number | string;
  agent_name?: string;
  depth?: number;
  // Stable identifier produced at the SDK layer for each sub-agent invocation.
  // It travels on every chunk emitted while that sub-agent is running so the
  // frontend can route streaming content to the matching card even when
  // sibling sub-agents execute in parallel.
  invocation_id?: string;
  attempt_id?: string;
  step_id?: string;
  answer_phase?: "delta" | "complete";
  answer_preview?: boolean;
  reclassify_step?: boolean;
  phase?: "begin" | "rollback" | "commit";
  attempt?: number;
  path?: string;
  block_id?: string;
  origin_type?: string;
  sequence?: number;
  is_new_file?: boolean;
  paths?: string[];
}

export type Nl2SkillStreamEvent = SseChunk;

export interface Nl2SkillFileCardData {
  path: string;
  content: string;
  kind: "markdown" | "code" | "generic";
  language?: "python" | "bash";
  isStreaming: boolean;
}

export interface Nl2aToolRecommendation {
  tool_id: number;
  name: string;
  origin_name?: string | null;
  description: string;
  source: "mcp";
  usage: string;
  labels: string[];
  inputs: Record<string, unknown>;
  score: number;
  display_text?: ToolDisplayTextPack;
}

export type Nl2AgentCardActionSubtype =
  | "requirement_clarification"
  | "suggested_resource_installation"
  | "installed_resource_binding"
  | "requirement_resources"
  | "prompt_generation";

export interface Nl2aPromptGenerationPayload {
  subtype: "prompt_generation";
  agent_id: number;
  conversation_id: string;
  run_id: string;
  card_id: string;
  prompt_revision: string;
  proposed_prompt: string;
  status: "pending" | "applied" | "cancelled";
}

export interface Nl2AgentCardAction {
  card_id?: string;
  type: "nl2agent_card_action";
  subtype: Nl2AgentCardActionSubtype;
  agent_id: number;
  action: string;
  result: Record<string, unknown>;
}

export type Nl2AgentDraftField =
  | "name"
  | "display_name"
  | "description"
  | "enable_protocol_repair_retry"
  | "model_ids"
  | "related_agents"
  | "group_ids"
  | "ingroup_permission"
  | "is_main_agent"
  | "is_a2a"
  | "tags"
  | "verification_config"
  | "max_steps"
  | "provide_run_summary"
  | "allow_chat_metadata"
  | Nl2aPromptField;

export type Nl2AgentStateEvent =
  | {
      event: "resource_retrieval_progress";
      agent_id: number;
      run_id: string;
      sequence: number;
      stage:
        | "preparing_embeddings"
        | "computing_similarity"
        | "verifying_capabilities"
        | "fallback_to_text"
        | "searching_text"
        | "searching_hybrid";
      completed?: number;
      total?: number;
    }
  | {
      event: "agent_draft_fields_saved";
      agent_id: number;
      updated_fields: Nl2AgentDraftField[];
    }
  | {
      event: "prompt_generation_failed";
      agent_id: number;
      failed_fields: Nl2aPromptField[];
    }
  | {
      event: "agent_generation_completed";
      agent_id: number;
    };

export interface Nl2aRequirementClarificationOption {
  option_id: string;
  label: string;
}

export interface Nl2aRequirementClarificationQuestion {
  question_id: string;
  question_type: "single_choice" | "multiple_choice" | "text";
  title: string;
  required: boolean;
  options: Nl2aRequirementClarificationOption[];
  allow_other: boolean;
  other_input_expanded: boolean;
}

export interface Nl2aRequirementClarificationPayload {
  card_id?: string;
  subtype: "requirement_clarification";
  agent_id: number;
  questions: Nl2aRequirementClarificationQuestion[];
}

interface Nl2aCoverageResource {
  candidate_ref: string;
  name: string;
  resource_type?: "tool" | "skill" | "mcp_server";
  source?: string;
  retrieval_score?: number;
  user_confirmed?: boolean;
  installation_status?: "installed" | "disabled";
}

export interface Nl2aResourceRequirement {
  requirement_id: string;
  query: string;
  required: boolean;
  search_queries?: { zh: string; en: string };
  coverage_status: "covered" | "installable" | "uncovered";
  covered_resources: Nl2aCoverageResource[];
  installable_resources: Nl2aCoverageResource[];
}

export interface Nl2aResourceCardIdentity {
  protocol_version: 2;
  conversation_id: string;
  run_id: string;
  card_id: string;
  state_version: number;
  requirements: Nl2aResourceRequirement[];
}

export interface Nl2aUnifiedResourcesPayload extends Nl2aResourceCardIdentity {
  subtype: "requirement_resources";
  agent_id: number;
  purpose: "recommend" | "bind" | "generate";
  previous_card_id?: string;
  resources: Nl2aRecommendedResource[];
}

export type Nl2aLocalMcpRecommendationPayload =
  | {
      subtype: "local_mcp_recommendation";
      status: "success";
      recommendation_count: number;
      recommendations: Nl2aToolRecommendation[];
    }
  | {
      subtype: "local_mcp_recommendation";
      status: "error";
      code: "invalid_keywords" | "tool_search_failed";
      retryable: true;
    };

export interface Nl2aAgentDraftPayload {
  subtype: "agent_draft";
  name: string;
  display_name: string;
  description: string;
  prompt: string;
  greeting_message: string;
  example_questions: string[];
}

export interface Nl2aSuggestedResourceInstallationPayload {
  card_id?: string;
  subtype: "suggested_resource_installation";
  agent_id: number;
  resources: Nl2aInstallableResource[];
}

export interface Nl2aInstalledResourceBindingPayload {
  card_id?: string;
  subtype: "installed_resource_binding";
  agent_id: number;
  resources: Nl2aRecommendedResource[];
  protocol_version?: 2;
  requirements?: Nl2aResourceRequirement[];
  state_version?: number;
}

export interface Nl2aResourceCandidate {
  candidate_ref: string;
  resource_type: "tool" | "skill" | "mcp_server";
  source:
    | "LOCAL_TOOL"
    | "MCP_TOOL"
    | "INSTALLED_SKILL"
    | "NEXENT_OFFICIAL_SKILL"
    | "TENANT_SKILL_REPOSITORY"
    | "TENANT_MCP_REPOSITORY";
  name: string;
  description: string;
  requirement_ids: string[];
  score: number;
  email_operations?: ("get_email" | "send_email")[];
}

export type Nl2aInstallationFormKind =
  | "SKILL_CONFIG"
  | "MCP_REMOTE"
  | "MCP_CONTAINER";

export interface Nl2aResourceInstallationOption {
  option_id: string;
  label: string;
  form_kind: Nl2aInstallationFormKind;
  config: Record<string, unknown> | SkillParam[];
}

export interface Nl2aInstallableResource {
  candidate: Nl2aResourceCandidate & {
    resource_type: "skill" | "mcp_server";
  };
  recommendation: "recommended" | "optional";
  form_kind: Nl2aInstallationFormKind;
  config: Record<string, unknown> | SkillParam[];
  installation_options: Nl2aResourceInstallationOption[];
  default_option_id: string;
}

export interface Nl2aKnowledgeRecommendation {
  id: string;
  binding_value: string;
  name: string;
  score: number;
}

export type Nl2aRecommendedResource =
  | {
      candidate: Nl2aResourceCandidate & { resource_type: "tool" };
      recommendation: "recommended" | "optional";
      is_bound: boolean;
      has_config?: boolean;
      configuration_revision?: string;
      readiness?: "ready" | "not_ready" | "unbound";
      knowledge_recommendations?: Nl2aKnowledgeRecommendation[];
      knowledge_bound_values?: string[];
      form_kind: "TOOL_CONFIG";
      config: ToolParam[];
    }
  | {
      candidate: Nl2aResourceCandidate & { resource_type: "skill" };
      recommendation: "recommended" | "optional";
      is_bound: boolean;
      has_config?: boolean;
      configuration_revision?: string;
      readiness?: "ready" | "not_ready" | "unbound";
      knowledge_recommendations?: Nl2aKnowledgeRecommendation[];
      knowledge_bound_values?: string[];
      form_kind: "SKILL_CONFIG";
      config: SkillParam[];
    };

export type Nl2aPromptField =
  | "prompt"
  | "greeting_message"
  | "example_questions";

export type Nl2aPayload =
  | Nl2aPromptGenerationPayload
  | Nl2aRequirementClarificationPayload
  | Nl2aLocalMcpRecommendationPayload
  | Nl2aAgentDraftPayload
  | Nl2aUnifiedResourcesPayload
  | Nl2aSuggestedResourceInstallationPayload
  | Nl2aInstalledResourceBindingPayload;

const nl2aPayloadSubtypes = {
  agent_draft: true,
  installed_resource_binding: true,
  local_mcp_recommendation: true,
  prompt_generation: true,
  requirement_clarification: true,
  requirement_resources: true,
  suggested_resource_installation: true,
} satisfies Record<Nl2aPayload["subtype"], true>;

export interface Nl2aMessage {
  type: "nl2a";
  tool_name?: string;
  content: Nl2aPayload;
}

export type PersistedReplay =
  | { state: "active" }
  | { state: "terminal"; result: ChatModelRunResult };

interface NexentRunConfig {
  modelPreferenceScope?: string;
  confirmModelSelection?: (id: number, modelId: number | undefined) => Promise<void>;
  threadId?: string;
  onServerConversationId?: (
    serverId: string,
    initialQuestion?: string,
    titleManaged?: boolean
  ) => void;
  onGenerationStopped?: (conversationId: number) => void;
  onStopUnconfirmed?: () => void;
  loadPersistedReplay?: () => Promise<PersistedReplay | undefined>;
  resumePreviouslyActive?: boolean;
  onRunId?: (runId: string) => void;
  onRunSubmitting?: () => void;
  onRunStarted?: () => void;
  firstSubmission?: {
    begin: (body: string, text: string, threadId?: string) => string;
    acknowledged: (id: string, conversationId: string, titleManaged?: boolean, confirmDraft?: () => void) => void;
    continued?: (conversationId: string) => void;
    rejected: (id: string) => void;
  };
  onMessageSubmitted?: (text: string, afterUserId: number) => void;
  onMessageRejected?: (text: string) => void;
  onNl2AgentCardResult?: (card: Nl2aMessage | null) => void;
  onMessageAccepted?: (submittedText: string) => void;
  onRunRejected?: (error: unknown, message?: ThreadMessage) => void;
  // Structured reply annotations for the outgoing message; set when the
  // composer keeps the library-managed send (in-flight attachment uploads).
  messageAnnotations?: unknown;
  resume?: boolean;
  resumeMessageId?: number;
  agentId?: number | string;
  agentVersionNo?: number;
  enablePlan?: boolean;
  planStore?: ReturnType<typeof createPlanStore>;
  runtimeMode?: "nl2agent" | "nl2skill" | "agent-debug";
  knowledgeScope?: import("@/types/knowledgeScope").ConversationKnowledgeScope;
  onKnowledgeScopeResolved?: (
    resolution: import("@/types/knowledgeScope").KnowledgeScopeResolution
  ) => void;
  draftSnapshot?: Record<string, unknown>;
  getDraftSnapshot?: () => Record<string, unknown>;
  language?: "zh" | "en";
  onNl2SkillEvent?: (event: Nl2SkillStreamEvent) => void;
  onNl2AgentState?: (event: Nl2AgentStateEvent) => void;
  persistCreationHistory?: boolean;
  creationTarget?: import("@/types/conversation").ConversationTarget;
  retry_message_index?: number;
  retry_user_message_id?: number;
  creationWorkbenchConfig?: import("@/features/workbench").WorkbenchSessionConfig;
  resolveAgentCreationConfirmation?: (query: string) => number | undefined;
  autoCreateAgentDraft?: boolean;
  agentAuthor?: string;
  onNl2AgentDraftCreated?: (draft: {
    agentId: number;
    displayName: string;
  }) => void | Promise<void>;
  onNl2AgentStopped?: (agentId: number) => void;
  modelId?: number;
  turnModelControls?: TurnModelControls;
  runtimeMetadata?: Record<string, unknown>;
  runtimeMetadataVersion?: number;
  onRuntimeMetadataSent?: (version?: number) => void;
  automationEntry?: boolean;
  workbenchConfig?: import("@/features/workbench").WorkbenchSessionConfig;
  workbenchConfigVersion?: number;
  onWorkbenchConfigVersion?: (version: number) => void;
  onWorkbenchConfigConflict?: (query: string) => Promise<void>;
}

function notifyKnowledgeScopeResolved(
  content: unknown,
  callback: NexentRunConfig["onKnowledgeScopeResolved"]
): void {
  if (!callback) return;
  try {
    const resolution =
      typeof content === "string" ? JSON.parse(content) : content;
    if (
      resolution &&
      typeof resolution === "object" &&
      Array.isArray((resolution as { warnings?: unknown }).warnings)
    ) {
      callback(
        resolution as import("@/types/knowledgeScope").KnowledgeScopeResolution
      );
    }
  } catch (error) {
    log.warn(
      "[ChatModelAdapter] Failed to parse knowledge_scope_resolved:",
      error
    );
  }
}

// assistant-ui valid part types referenced by this adapter
type AssistantPartType = "text" | "reasoning" | "tool-call" | "source";

// Sub-agent metadata stamped onto reasoning / tool-call / source parts while
// the parent agent has invoked a managed sub-agent. The metadata is the
// bridge between the flat SSE stream and the assistant-ui GroupedParts tree
// in ``thread.tsx``: ``groupBy`` reads ``metadata.subagentId`` +
// ``metadata.runId`` to cluster nested parts inside a
// ``group-subagent-<id>-<runId>`` header (rendered as a collapsible card).
export interface SubAgentPartMetadata {
  subagentId: number | string;
  runId: string;
  agentName: string;
  invocationName?: string;
  depth: number;
  task?: string;
  isRunning?: boolean;
}

interface SubAgentStartPayload {
  agent_id?: number | string | null;
  agent_name?: string;
  task?: string;
  invocation_id?: string;
  invocation_name?: string;
}

interface SubAgentEndPayload {
  status?: "completed" | "failed" | "stopped";
  agent_id?: number | string | null;
  agent_name?: string;
  invocation_id?: string;
  invocation_name?: string;
}

function parseSubAgentStart(content: string): SubAgentStartPayload {
  if (!content) return {};
  try {
    const parsed = JSON.parse(content);
    if (parsed && typeof parsed === "object")
      return parsed as SubAgentStartPayload;
  } catch {
    // Backwards-compat: legacy SUBAGENT_START chunks carried plain task text.
  }
  return { task: content };
}

function parseSubAgentEnd(content: string): SubAgentEndPayload {
  if (!content) return {};
  try {
    const parsed = JSON.parse(content);
    if (parsed && typeof parsed === "object")
      return parsed as SubAgentEndPayload;
  } catch {
    // Fall through to empty payload.
  }
  return {};
}

// Per-step token count data (parsed from the backend `token_count` chunk).
// Exported so `conversation-thread-list-adapter` can build the same shape from
// persisted `token_count` units when restoring a historical conversation, and
// `token-usage.tsx` can consume it via message metadata.
export interface StepTokenCount {
  stepNumber: number;
  duration: number;
  inputKnown?: boolean;
  outputKnown?: boolean;
  stepInputTokens: number;
  stepOutputTokens: number;
  totalOutputTokens: number;
  estimatedContextTokens: number;
  tokenThreshold: number | null;
  contextWindowTokens: number | null;
}

/**
 * Parsed ReAct self-verification payload from a backend `verification` SSE chunk.
 * All fields mirror the backend VerificationResult.to_payload() shape.
 */
export interface VerificationContent {
  phase: string;
  event: string;
  round: number;
  severity: string;
  score: number;
  failed_criteria: string[];
  repair_instruction: string;
  user_visible_note: string;
  message: string;
  passed: boolean;
}

export interface VerificationPanelPart {
  type: "verification-panel";
  results: VerificationContent[];
  completed: boolean;
}

/**
 * Parses a backend `token_count` payload into a `StepTokenCount` entry.
 * Returns null when the payload is malformed so callers can skip silently.
 */
export function parseStepTokenCount(content: string): StepTokenCount | null {
  try {
    const data = JSON.parse(content) as {
      step_number?: number;
      duration?: number;
      step_input_tokens?: number;
      step_output_tokens?: number;
      total_output_tokens?: number;
      estimated_context_tokens?: number;
      token_threshold?: number | null;
      context_window_tokens?: number | null;
    };
    return {
      stepNumber: data.step_number ?? 0,
      duration: data.duration ?? 0,
      inputKnown: typeof data.step_input_tokens === "number",
      outputKnown: typeof data.step_output_tokens === "number",
      stepInputTokens: data.step_input_tokens ?? 0,
      stepOutputTokens: data.step_output_tokens ?? 0,
      totalOutputTokens: data.total_output_tokens ?? 0,
      estimatedContextTokens: data.estimated_context_tokens ?? 0,
      tokenThreshold: data.token_threshold ?? null,
      contextWindowTokens: data.context_window_tokens ?? null,
    };
  } catch {
    return null;
  }
}

// Extended reasoning part with status for grouping support
interface ReasoningPart {
  type: "reasoning";
  text: string;
  status: { type: "running" | "done" };
}

/**
 * Creates a reasoning part with status for proper grouping by assistant-ui.
 * ``metadata`` is an optional escape hatch: assistant-ui's ``ReasoningPart``
 * type does not declare a metadata field, but we attach one so the
 * ``MessagePrimitive.GroupedParts`` ``groupBy`` callback can route the part
 * into the right sub-agent cluster.
 */
function makeReasoningPart(
  text: string,
  isRunning: boolean,
  metadata?: SubAgentPartMetadata
): ReasoningPart {
  const part: ReasoningPart = {
    type: "reasoning",
    text,
    status: { type: isRunning ? "running" : "done" },
  };
  if (metadata) {
    // ``ReasoningPart`` does not expose ``metadata``; the runtime tolerates
    // the extra field, and the renderer reads it via a typed cast.
    (part as ReasoningPart & { metadata?: SubAgentPartMetadata }).metadata =
      metadata;
  }
  return part;
}

interface FileUpload {
  file_name?: string;
  name?: string;
  object_name?: string;
  preview_url?: string;
  url?: string;
  presigned_url?: string;
  download_url?: string;
  mime_type?: string;
  type?: string;
  file_size?: number;
  file_size_bytes?: number;
  size?: number;
}

/**
 * Extracts plain text from assistant-ui ThreadMessage content parts.
 */
function extractTextContent(messages: readonly ThreadMessage[]): string {
  return messages
    .map((msg) => {
      const parts = msg.content;
      if (!parts || parts.length === 0) return "";

      return parts
        .map((part) => {
          if (part.type === "text") return part.text ?? "";
          if (part.type === "image") return "[image]";
          if (part.type === "data" && part.name === "clarification") {
            const form = parseClarification(
              (part.data as { form?: unknown })?.form
            );
            if (form) return renderQuestionText(form);
          }
          return "";
        })
        .join("");
    })
    .join("\n");
}

function parseFileAttachments(
  content: string
): Omit<ArtifactAttachmentLike, "id">[] {
  try {
    const payload = JSON.parse(content) as {
      file_uploads?: FileUpload[];
      skill_file_uploads?: FileUpload[];
    };
    const fileUploads = Array.isArray(payload.file_uploads)
      ? payload.file_uploads
      : payload.skill_file_uploads;
    if (!Array.isArray(fileUploads)) return [];

    return fileUploads.map((file) => {
      const name = file.file_name || file.name || "Generated file";
      const contentType =
        file.mime_type || file.type || "application/octet-stream";
      const url = file.preview_url || file.presigned_url || file.url;

      return {
        status: { type: "complete" as const },
        type: "file" as const,
        name,
        contentType,
        content: url
          ? [
              {
                type: "file" as const,
                filename: name,
                data: url,
                mimeType: contentType,
              },
            ]
          : [],
        object_name: file.object_name,
        preview_url: file.preview_url || file.presigned_url,
        download_url: file.download_url,
        url: file.url,
        presigned_url: file.presigned_url,
        size: file.file_size ?? file.file_size_bytes ?? file.size,
      };
    });
  } catch (error) {
    log.warn("[ChatModelAdapter] Failed to parse file_uploads:", error);
    return [];
  }
}

/**
 * Parses one SSE line `data: {...}` into an SseChunk object.
 * Returns null for non-data lines or malformed JSON.
 */
function parseSseChunk(line: string): SseChunk | HumanInteractionEvent | null {
  if (!line.startsWith("data: ")) return null;
  const jsonStr = line.slice(6).trim();
  if (!jsonStr) return null;
  try {
    const parsed = JSON.parse(jsonStr) as Record<string, unknown>;
    if (
      parsed.type === "error" &&
      parsed.code === "MODEL_SAMPLING_CONFIG_INVALID"
    ) {
      parsed.content = i18next.t("workbench.controls.providerRejected", {
        defaultValue:
          "The model provider rejected temperature or Top P. Restore defaults or change these settings.",
      });
    }
    if (parsed.type === "error" && typeof parsed.code === "string") {
      parsed.content = firstTurnErrorMessage(parsed.code) ?? parsed.content;
    }
    if (
      parsed.type === "error" &&
      parsed.code === "THREAD_POOL_CAPACITY_FULL"
    ) {
      parsed.content = i18next.t(
        parsed.retryable === true
          ? "chat.threadPoolCapacityFull"
          : "chat.threadPoolCapacityTerminated"
      );
    }
    if (
      parsed.type === "error" &&
      parsed.code === "THREAD_POOL_QUEUE_TIMEOUT"
    ) {
      parsed.content = i18next.t(
        parsed.retryable === true
          ? "chat.threadPoolQueueTimeout"
          : "chat.threadPoolQueueTerminated"
      );
    }
    if (
      parsed.type === "error" &&
      parsed.code === "AGENTOS_REDIS_ASYNC_CONNECTION_UNAVAILABLE"
    ) {
      parsed.content = i18next.t("chat.redisAsyncConnectionUnavailable");
    }
    if (typeof parsed.type === "string") {
      // Preview and confirmation share one answer slot, separate from reasoning.
      if (
        parsed.type === "model_output_thinking" &&
        parsed.answer_preview === true &&
        parsed.answer_phase === "delta"
      ) {
        parsed.type = "final_answer";
      }
      if (parsed.type === "max_steps_reached") {
        parsed.content = formatStepLimitWarning(parsed.content);
      } else if (typeof parsed.content === "string") {
        parsed.content = stripAnsiControlSequences(parsed.content);
      }
      return parsed as unknown as SseChunk | HumanInteractionEvent;
    }
    if (typeof parsed.status === "string") {
      return {
        type: "status",
        content: parsed.status,
        replayUnavailable: parsed.replay_unavailable === true,
      };
    }
    return null;
  } catch {
    return null;
  }
}

/**
 * Maps a backend chunk type to an assistant-ui part type.
 * Returns null for types that should be handled internally (not rendered).
 *
 * Backend chunk types from /agent/run SSE stream:
 *
 * | Backend Type                  | Mapped to    | Description                        |
 * |-------------------------------|--------------|------------------------------------|
 * | model_output_thinking         | reasoning    | Model thinking content (streamed)  |
 * | model_output_deep_thinking    | reasoning    | Model deep thinking content         |
 * | model_output_code             | reasoning    | Model code output (streamed)        |
 * | step_count                   | text         | Current execution step number       |
 * | parse                         | execution-code | Parsed executable code             |
 * | execution_logs                | (attach)     | Attached to preceding tool result  |
 * | nl2a                          | (metadata)   | NL2Agent structured output         |
 * | agent_new_run                 | text         | Agent basic information            |
 * | agent_finish                 | text         | Sub-agent run completion marker    |
 * | subagent_start               | subagent     | Opens a nested sub-agent card      |
 * | subagent_end                 | subagent     | Closes the most recent nested card |
 * | final_answer                 | text         | Final summary answer               |
 * | warning                       | text         | Recoverable step issue             |
 * | error                         | text         | Terminal error message             |
 * | search_content               | text         | Search results content             |
 * | picture_web                  | text         | Web search image references        |
 * | card                         | text         | Card-rendered content              |
 * | tool                         | tool-call    | Tool invocation                    |
 * | memory_search                | data         | Legacy memory status               |
 * | max_steps_reached            | text         | Max steps limit reached            |
 * | verification                  | text         | ReAct self-verification status     |
 * | files                        | (attachment) | File upload completion             |
 * | token_count                  | (internal)   | Token usage data for timing        |
 * | conversation_created          | (skipped)    | Internal event, not surfaced       |
 * | status                       | (skipped)    | Internal status, not surfaced       |
 * | search_content_placeholder   | (skipped)    | Internal placeholder, not surfaced  |
 */
export function isReasoningChunkType(type: string): boolean {
  return (
    type === "reasoning" ||
    type === "model_output_thinking" ||
    type === "model_thinking_output" ||
    type === "model_output_deep_thinking" ||
    type === "model_output_code"
  );
}

function mapChunkType(type: string): AssistantPartType | null {
  if (isReasoningChunkType(type)) return "reasoning";

  switch (type) {
    case "tool-call":
    case "tool":
      return "tool-call";
    case "final_answer":
    case "model_output":
    case "agent_run_info":
    case "user_input":
    case "agent_finish":
    case "max_steps_reached":
    case "verification":
    case "warning":
    case "error":
      return "text";
    case "search_content":
    case "picture_web":
      return "source";
    case "subagent_start":
    case "subagent_end":
      // Sub-agent boundaries are handled explicitly above before mapChunkType
      // runs. Falling through here would push them as plain text parts.
      return null;
    case "conversation_created":
    case "knowledge_scope_resolved":
    case "other":
    case "agent_new_run":
    case "token_count":
    case "step_count":
    case "parse":
    case "card":
    case "nl2a":
    case "nl2a_state":
    case "files":
    case "skill_files": // Backward compatibility during rolling upgrades
    case "plan":
    case "plan_step_update":
    case "execution_logs":
      return null;
    default:
      return null;
  }
}

/**
 * Builds an assistant-ui tool-call part from an SSE chunk. The `toolName`
 * comes from `tool_name` (falling back to `role`); arguments come from
 * `tool_arguments` (which may be either a string or a JSON object) and
 * fall back to raw `content`.
 */
export function buildToolCallPart(chunk: SseChunk): any {
  const toolCallId = `tool-${Date.now()}-${Math.random()
    .toString(36)
    .slice(2, 8)}`;
  const toolName = chunk.tool_name || chunk.role || "tool";
  // `tool_arguments` may arrive as either a JSON object (the common case
  // for MCP tools such as exa_search) or a pre-stringified string. We
  // normalize both forms so the ToolFallback UI can render the value
  // directly.
  const rawArgs = chunk.tool_arguments ?? chunk.content;
  const argsText = formatToolArguments(rawArgs);
  return {
    type: "tool-call" as const,
    toolCallId,
    toolName,
    args: {},
    argsText,
    unit_index: chunk.unit_index,
    tool_call_id: chunk.tool_call_id,
    invocation_id: chunk.invocation_id,
    provider_call_id: chunk.provider_call_id,
  };
}

export function buildExecutionCodePart(chunk: SseChunk): any {
  return {
    type: "data" as const,
    name: "execution-code",
    data: {
      code: chunk.content,
      language: "python",
    },
    unit_index: chunk.unit_index,
  };
}

/**
 * Normalizes a tool-arguments payload for display. Plain strings are
 * passed through; objects are pretty-printed as JSON so the UI shows the
 * readable parameter set (e.g. `query: "..."`) instead of `[object Object]`.
 */
function formatToolArguments(raw: unknown): string {
  if (raw === undefined || raw === null) return "";
  if (typeof raw === "string") return raw;
  try {
    return JSON.stringify(raw, null, 2);
  } catch {
    return String(raw);
  }
}

/**
 * Appends a tool-call to `contentParts`. We always push a standalone
 * tool-call part; assistant-ui's `MessagePrimitive.GroupedParts` will
 * cluster consecutive tool-calls into a `group-tool` block for the
 * shared `ToolGroupRoot` / `ToolGroupTrigger` / `ToolGroupContent`
 * rendering defined in `thread.tsx`.
 */
function appendToolCallPart(contentParts: any[], toolCallPart: any): any {
  contentParts.push(toolCallPart);
  return toolCallPart;
}

/**
 * Parses an NL2Agent SSE chunk into frontend message metadata.
 */
export function parseNl2aMessage(chunk: SseChunk): Nl2aMessage | null {
  try {
    const content = JSON.parse(chunk.content) as Nl2aPayload;
    if (!Object.hasOwn(nl2aPayloadSubtypes, content?.subtype)) return null;
    if (content.subtype === "prompt_generation") {
      if (
        !Number.isSafeInteger(content.agent_id) ||
        content.agent_id <= 0 ||
        typeof content.card_id !== "string" ||
        !content.card_id ||
        typeof content.prompt_revision !== "string" ||
        !content.prompt_revision ||
        typeof content.conversation_id !== "string" ||
        !content.conversation_id ||
        typeof content.run_id !== "string" ||
        !content.run_id ||
        typeof content.proposed_prompt !== "string" ||
        !content.proposed_prompt.trim() ||
        !["pending", "applied", "cancelled"].includes(content.status)
      )
        return null;
      return { type: "nl2a", content };
    }
    if ("protocol_version" in content && content.protocol_version === 2) {
      if (
        !Number.isSafeInteger(content.agent_id) ||
        content.agent_id <= 0 ||
        !content.card_id ||
        !Number.isSafeInteger(content.state_version) ||
        !Array.isArray(content.requirements) ||
        content.requirements.some(
          (row) =>
            !row.requirement_id ||
            typeof row.query !== "string" ||
            typeof row.required !== "boolean" ||
            !["covered", "installable", "uncovered"].includes(
              row.coverage_status
            ) ||
            !Array.isArray(row.covered_resources) ||
            !Array.isArray(row.installable_resources)
        )
      )
        return null;
    }
    if (content.subtype === "requirement_clarification") {
      if (
        !Number.isInteger(content.agent_id) ||
        content.agent_id <= 0 ||
        "protocol_version" in content ||
        !Array.isArray(content.questions) ||
        content.questions.length === 0 ||
        content.questions.length > 5
      ) {
        log.warn("[ChatModelAdapter] Ignored invalid clarification payload");
        return null;
      }
    }
    if (
      content.subtype === "requirement_resources" &&
      (content.protocol_version !== 2 ||
        !["recommend", "bind", "generate"].includes(content.purpose) ||
        typeof content.conversation_id !== "string" ||
        !content.conversation_id ||
        typeof content.run_id !== "string" ||
        !content.run_id ||
        (content.previous_card_id !== undefined &&
          typeof content.previous_card_id !== "string") ||
        !Array.isArray(content.resources) ||
        content.resources.some(
          (resource) =>
            (resource.readiness !== undefined &&
              !["ready", "not_ready", "unbound"].includes(
                resource.readiness
              )) ||
            !Array.isArray(resource.config) ||
            resource.config.length !== 0
        ))
    )
      return null;
    if (
      content.subtype === "installed_resource_binding" ||
      content.subtype === "requirement_resources"
    ) {
      if (
        !Number.isInteger(content.agent_id) ||
        content.agent_id <= 0 ||
        !Array.isArray(content.resources) ||
        (content.protocol_version !== 2 && content.resources.length > 12) ||
        content.resources.some(
          (resource) =>
            !resource?.candidate?.candidate_ref ||
            !["tool", "skill"].includes(resource.candidate.resource_type) ||
            !["recommended", "optional"].includes(resource.recommendation) ||
            typeof resource.is_bound !== "boolean" ||
            (resource.knowledge_bound_values !== undefined &&
              (!Array.isArray(resource.knowledge_bound_values) ||
                resource.knowledge_bound_values.some(
                  (value) => typeof value !== "string"
                ))) ||
            (resource.knowledge_recommendations !== undefined &&
              (!Array.isArray(resource.knowledge_recommendations) ||
                resource.knowledge_recommendations.length > 5 ||
                resource.knowledge_recommendations.some(
                  (kb) =>
                    !kb ||
                    typeof kb.id !== "string" ||
                    typeof kb.binding_value !== "string" ||
                    typeof kb.name !== "string"
                ))) ||
            !Array.isArray(resource.config)
        )
      ) {
        log.warn("[ChatModelAdapter] Ignored invalid binding-card payload");
        return null;
      }
    }
    if (content.subtype === "suggested_resource_installation") {
      if (
        !Number.isInteger(content.agent_id) ||
        content.agent_id <= 0 ||
        !Array.isArray(content.resources) ||
        content.resources.length === 0 ||
        content.resources.length > 12 ||
        content.resources.some(
          (resource) =>
            !resource?.candidate?.candidate_ref ||
            !["skill", "mcp_server"].includes(
              resource.candidate.resource_type
            ) ||
            !Array.isArray(resource.installation_options) ||
            resource.installation_options.length === 0 ||
            !resource.default_option_id ||
            !resource.installation_options.some(
              (option) => option.option_id === resource.default_option_id
            )
        )
      ) {
        log.warn(
          "[ChatModelAdapter] Ignored invalid installation-card payload"
        );
        return null;
      }
    }
    return {
      type: "nl2a",
      tool_name: chunk.tool_name,
      content,
    };
  } catch (error) {
    log.warn("[ChatModelAdapter] Failed to parse nl2a content:", error);
    return null;
  }
}

export function parseNl2AgentState(content: string): Nl2AgentStateEvent | null {
  try {
    const parsed = JSON.parse(content) as Record<string, unknown>;
    if (!Number.isInteger(parsed.agent_id) || Number(parsed.agent_id) <= 0) {
      return null;
    }
    if (parsed.event === "resource_retrieval_progress") {
      const allowed = new Set([
        "event",
        "agent_id",
        "run_id",
        "sequence",
        "stage",
        "completed",
        "total",
      ]);
      const stages = new Set([
        "preparing_embeddings",
        "computing_similarity",
        "verifying_capabilities",
        "fallback_to_text",
        "searching_text",
        "searching_hybrid",
      ]);
      if (
        Object.keys(parsed).some((key) => !allowed.has(key)) ||
        typeof parsed.run_id !== "string" ||
        !parsed.run_id ||
        parsed.run_id.length > 100 ||
        !Number.isSafeInteger(parsed.sequence) ||
        Number(parsed.sequence) < 1 ||
        !stages.has(String(parsed.stage))
      )
        return null;
      if (
        (parsed.completed !== undefined || parsed.total !== undefined) &&
        (!Number.isSafeInteger(parsed.completed) ||
          !Number.isSafeInteger(parsed.total) ||
          Number(parsed.total) <= 0 ||
          Number(parsed.completed) < 0 ||
          Number(parsed.completed) > Number(parsed.total))
      )
        return null;
      return parsed as unknown as Nl2AgentStateEvent;
    }
    const promptFields = new Set<Nl2aPromptField>([
      "prompt",
      "greeting_message",
      "example_questions",
    ]);
    if (parsed.event === "agent_generation_completed") {
      return Object.keys(parsed).length === 2
        ? (parsed as unknown as Nl2AgentStateEvent)
        : null;
    }
    if (parsed.event === "prompt_generation_failed") {
      if (
        Object.keys(parsed).length !== 3 ||
        !Array.isArray(parsed.failed_fields) ||
        parsed.failed_fields.length === 0 ||
        parsed.failed_fields.some(
          (field) =>
            typeof field !== "string" ||
            !promptFields.has(field as Nl2aPromptField)
        ) ||
        new Set(parsed.failed_fields).size !== parsed.failed_fields.length
      ) {
        return null;
      }
      return parsed as unknown as Nl2AgentStateEvent;
    }

    const draftFields = new Set<Nl2AgentDraftField>([
      "name",
      "display_name",
      "description",
      "enable_protocol_repair_retry",
      "model_ids",
      "related_agents",
      "group_ids",
      "ingroup_permission",
      "is_main_agent",
      "is_a2a",
      "tags",
      "verification_config",
      "max_steps",
      "provide_run_summary",
      "allow_chat_metadata",
      ...promptFields,
    ]);
    if (
      parsed.event !== "agent_draft_fields_saved" ||
      Object.keys(parsed).length !== 3 ||
      !Array.isArray(parsed.updated_fields) ||
      parsed.updated_fields.length === 0 ||
      parsed.updated_fields.some(
        (field) =>
          typeof field !== "string" ||
          !draftFields.has(field as Nl2AgentDraftField)
      ) ||
      new Set(parsed.updated_fields).size !== parsed.updated_fields.length
    ) {
      return null;
    }
    return parsed as unknown as Nl2AgentStateEvent;
  } catch {
    return null;
  }
}

/**
 * Attaches an `execution_logs` chunk to its originating tool call.
 *
 * Matching uses the stable `tool_call_id` emitted at the actual invocation
 * boundary. Legacy payloads without an ID attach to the most recent tool call.
 */
export function attachExecutionLogsToTool(
  contentParts: any[],
  chunk: SseChunk
): boolean {
  const targetToolCall = findMostRecentToolCall(
    contentParts,
    chunk.tool_call_id
  );
  if (!targetToolCall) return false;

  // Do not fall back when an ID is present but cannot be matched. That could
  // attach a parallel tool call's logs to the wrong result.
  if (
    chunk.tool_call_id !== undefined &&
    targetToolCall.tool_call_id !== chunk.tool_call_id
  ) {
    return false;
  }

  targetToolCall.result = (targetToolCall.result ?? "") + chunk.content;
  if (chunk.is_error) {
    targetToolCall.isError = true;
    targetToolCall.status = {
      type: "incomplete",
      reason: "error",
      error: chunk.content,
    };
  }
  return true;
}

/**
 * Attaches a search source to its originating tool call.
 */
export function attachSearchContentToTool(
  contentParts: any[],
  item: SourceAttributes & {
    url: string;
    title: string;
    text?: string;
    sourceType?: string;
    publishedDate?: string;
    filename?: string;
    sourceFile?: string;
    downloadUrl?: string;
    objectName?: string;
    citeIndex?: number;
    toolSign?: string;
    isImage?: boolean;
    imageKey?: string;
    retrievalHighlightTerms?: string[];
  },
  toolCallId: string | undefined = undefined
): boolean {
  // Images are rendered from the authenticated PICTURE_WEB source in the
  // answer and sources panel. Attaching SEARCH_CONTENT image metadata here
  // would render the same image again inside the tool call, and relative AIDP
  // ViewImage paths would be resolved against the current locale route.
  if (item.isImage) return false;

  const targetToolCall = findMostRecentToolCall(contentParts, toolCallId);
  if (!targetToolCall) return false;
  if (!targetToolCall.searchContent) {
    targetToolCall.searchContent = [];
  }
  if (item.url || item.sourceFile || item.filename || item.title) {
    targetToolCall.searchContent.push(item);
  }
  return true;
}

/**
 * Finds the tool call identified by `toolCallId`, or the most recent call
 * when an incomplete payload has no correlation ID.
 */
function findMostRecentToolCall(
  contentParts: any[],
  toolCallId: string | undefined = undefined
): any {
  if (toolCallId !== undefined) {
    for (let i = contentParts.length - 1; i >= 0; i--) {
      const part = contentParts[i];
      if (part?.type !== "tool-call") continue;
      if (part.tool_call_id === toolCallId) return part;
    }
  }
  for (let i = contentParts.length - 1; i >= 0; i--) {
    const part = contentParts[i];
    if (part?.type !== "tool-call") continue;
    return part;
  }
  return null;
}

// Global registry for search sources by message ID (used by MarkdownText for [[b1]] rendering)
// Keyed by messageId (from message.id in the stream), value is SearchSource[]
export interface SearchSource extends SourceAttributes {
  citeIndex: number;
  url: string;
  title: string;
  text?: string;
  sourceType?: string;
  searchType?: string;
  publishedDate?: string;
  toolSign?: string;
  filename?: string;
  sourceFile?: string;
  downloadUrl?: string;
  objectName?: string;
  isImage?: boolean;
  imageKey?: string;
  retrievalHighlightTerms?: string[];
}
export const searchSourcesRegistry = new Map<string, SearchSource[]>();

// Maps the safe marker embedded in persisted answer markdown (for example
// /__aidp_image__/j2) to the authenticated image URL received separately via
// PICTURE_WEB. Real AIDP URLs are never exposed to the model.
export const searchImagesRegistry = new Map<
  string,
  Map<string, SearchSource>
>();

const SEARCH_IMAGE_MARKER_PATTERN =
  /\/__(?:aidp|knowledge)_image__\/([a-z]+\d+)/gi;
const MARKDOWN_IMAGE_URL_PATTERN =
  /!\[[^\]]*\]\(\s*<?([^>\s)]+)>?(?:\s+["'][^)]*["'])?\s*\)/g;

export function extractSearchImageKeys(texts: readonly string[]): string[] {
  const keys: string[] = [];
  const seen = new Set<string>();
  for (const text of texts) {
    SEARCH_IMAGE_MARKER_PATTERN.lastIndex = 0;
    for (const match of text.matchAll(SEARCH_IMAGE_MARKER_PATTERN)) {
      const key = match[1];
      if (!seen.has(key)) {
        seen.add(key);
        keys.push(key);
      }
    }
  }
  return keys;
}

export function extractMarkdownImageUrls(texts: readonly string[]): string[] {
  const urls: string[] = [];
  const seen = new Set<string>();
  for (const text of texts) {
    MARKDOWN_IMAGE_URL_PATTERN.lastIndex = 0;
    for (const match of text.matchAll(MARKDOWN_IMAGE_URL_PATTERN)) {
      const url = match[1];
      if (!seen.has(url)) {
        seen.add(url);
        urls.push(url);
      }
    }
  }
  return urls;
}

export const INDEPENDENT_AIDP_THUMBNAIL_PART = "ind-aidp-thumbnail";

export function buildSearchThumbnailParts(
  images: readonly Pick<SearchSource, "url" | "imageKey" | "fileRef" | "imageRef" | "legacyImageRef">[],
  answerTexts: readonly string[]
) {
  const displayedUrls = new Set(extractMarkdownImageUrls(answerTexts));
  const inlineImageKeys = new Set(
    [...displayedUrls].map(getAidpImageMarkerKey)
  );
  const parts: (
    | { type: "image"; image: string }
    | { type: "text"; text: string }
    | { type: "data"; name: typeof INDEPENDENT_AIDP_THUMBNAIL_PART; data: string }
  )[] = [];

  for (const { url, imageKey } of images) {
    if (imageKey && inlineImageKeys.has(imageKey)) {
      displayedUrls.add(url);
    }
  }

  for (const image of images) {
    const { url, imageKey } = image;
    if (imageKey && knowledgeImageRequest(image)) {
      if (!inlineImageKeys.has(imageKey)) {
        parts.push({ type: "text", text: `\n\n![${imageKey}](/__knowledge_image__/${imageKey})` });
        inlineImageKeys.add(imageKey);
      }
      continue;
    }
    if (displayedUrls.has(url)) continue;
    displayedUrls.add(url);
    // assistant-ui drops relative URLs in native image parts during history import.
    parts.push(
      url.startsWith("/api/ind-aidp/images/")
        ? { type: "data", name: INDEPENDENT_AIDP_THUMBNAIL_PART, data: url }
        : { type: "image", image: url }
    );
  }

  return parts;
}

// Conversation-level search sources registry for historical messages.
// Keyed by the assistant-ui messageId so the lookup matches the
// `s.message.id` selector used by `markdown-text.tsx`. Populated by
// `RemoteConversationHistoryAdapter.load()` when restoring a conversation.
export const conversationSourcesRegistry = new Map<string, SearchSource[]>();

// Assistant-generated files are rendered outside message attachments because
// assistant-ui only permits attachments on user messages.
export const skillFileUploadsRegistry = new Map<string, CompleteAttachment[]>();

// Global registry for step token counts (populated during streaming, consumed by UI)
export const stepTokenCounts: StepTokenCount[] = [];

export type { PlanData, PlanStep } from "@/types/planning";
export const planRegistry = createPlanStore();

export function parsePlan(content: string): PlanData | null {
  try {
    const payload = JSON.parse(content) as {
      plan_id?: string;
      title?: string;
      steps?: Array<{
        id?: string | number;
        title?: string;
        description?: string;
        status?: string;
      }>;
    };
    if (!Array.isArray(payload.steps)) return null;
    return {
      planId: payload.plan_id,
      title: payload.title || "Plan",
      steps: payload.steps.map((step) => ({
        id: String(step.id ?? ""),
        title: step.title || String(step.id ?? ""),
        description: step.description,
        status: step.status || "pending",
      })),
    };
  } catch {
    return null;
  }
}

export function parsePlanStepUpdate(
  content: string
): { stepId: string; status: string } | null {
  try {
    const payload = JSON.parse(content) as {
      step_id?: string | number;
      status?: string;
    };
    if (payload.step_id === undefined || !payload.status) return null;
    return { stepId: String(payload.step_id), status: payload.status };
  } catch {
    return null;
  }
}

/**
 * Parses the inner JSON payload of a backend `verification` SSE chunk.
 * Returns null for unparseable content so callers skip silently.
 */
export function parseVerification(chunk: {
  content: string;
}): VerificationContent | null {
  try {
    const data = JSON.parse(chunk.content);
    return {
      phase: String(data.phase || "start"),
      event: String(data.event || "unknown"),
      round: Number(data.round || 0),
      severity: String(data.severity || "info"),
      score: Number(data.score ?? 1.0),
      failed_criteria: Array.isArray(data.failed_criteria)
        ? data.failed_criteria.map(String)
        : [],
      repair_instruction: String(data.repair_instruction ?? ""),
      user_visible_note: String(data.user_visible_note ?? ""),
      message: String(data.message ?? ""),
      passed: Boolean(data.passed ?? false),
    };
  } catch {
    log.warn(
      "[ChatModelAdapter] Failed to parse verification content:",
      chunk.content
    );
    return null;
  }
}

/**
 * Mutates ``metadata.isRunning = false`` on every message part carrying the
 * given ``runId``. Called from the ``subagent_end`` handler so the rendered
 * collapsible card flips from its running indicator to a finished state
 * without needing a separate per-message registry.
 */
export function markSubAgentRunFinished(
  parts: any[],
  runId: string,
  executionStatus?: "completed" | "failed" | "stopped"
): void {
  for (const part of parts) {
    if (part && part.metadata && part.metadata.runId === runId) {
      part.metadata.isRunning = false;
      if (executionStatus) part.metadata.executionStatus = executionStatus;
    }
  }
}

/**
 * Collects interleaved parts for each sub-agent invocation into one stable
 * contiguous segment. The first occurrence of an invocation determines the
 * segment position; the original order inside that invocation is preserved.
 */
export function collapseSubAgentParts(parts: any[]): any[] {
  const groupedParts = new Map<string, any[]>();
  const emittedRuns = new Set<string>();
  const collapsed: any[] = [];

  for (const part of parts) {
    const runId = part?.metadata?.runId;
    if (!runId) {
      collapsed.push(part);
      continue;
    }

    let group = groupedParts.get(runId);
    if (!group) {
      group = [];
      groupedParts.set(runId, group);
    }
    group.push(part);

    if (emittedRuns.has(runId)) continue;
    emittedRuns.add(runId);
    collapsed.push(group);
  }

  return collapsed.flat();
}

/**
 * Lookup helper exported for the conversation thread list adapter so the
 * historical message loader can use the same shape when reconstructing
 * sub-agent runs from persisted units.
 */
export function makeSubAgentMetadata(input: {
  subagentId: number | string;
  runId: string;
  agentName: string;
  depth: number;
  task?: string;
  isRunning?: boolean;
}): SubAgentPartMetadata {
  return {
    subagentId: input.subagentId,
    runId: input.runId,
    agentName: input.agentName,
    depth: input.depth,
    task: input.task,
    isRunning: input.isRunning ?? true,
  };
}

/**
 * Append a parsed `StepTokenCount` to the global streaming registry.
 */
export function pushStepTokenCount(step: StepTokenCount): void {
  stepTokenCounts.push(step);
}

/**
 * Clear per-turn timing while retaining the conversation's latest plan.
 * Conversation switches restore or clear the plan in the history adapter;
 * a later plan event replaces it when a new planning turn creates a plan.
 */
export function clearStepTokenCounts(): void {
  stepTokenCounts.length = 0;
}

/**
 * Remote ChatModelAdapter for Nexent backend agent streaming.

/**
 * Parse and build timing metadata from backend token_count chunk.
 * Stores usage in the owning message and preserves the compatibility registry.
 */
function buildTimingFromTokenCount(
  chunk: SseChunk,
  counts: Map<string, StepTokenCount>
): ReturnType<typeof buildTimingResult> | null {
  const content = chunk.content;
  const parsed = parseStepTokenCount(content);
  if (!parsed) {
    log.warn("[ChatModelAdapter] Failed to parse token_count:", content);
    return null;
  }

  const identity =
    chunk.unit_index !== undefined
      ? `unit:${chunk.unit_index}`
      : parsed.stepNumber > 0
        ? `${chunk.invocation_id ?? ""}:${parsed.stepNumber}`
        : `event:${counts.size}`;
  counts.set(identity, parsed);
  clearStepTokenCounts();
  counts.forEach(pushStepTokenCount);
  const timing = buildHistoricalMessageTiming([...counts.values()]);
  return timing
    ? { metadata: { timing: { ...timing, firstTokenTime: undefined } } }
    : null;
}

/**
 * Remote ChatModelAdapter for Nexent backend agent streaming.
 *
 * Responsibilities:
 * - Build AgentRequest payload from assistant-ui messages
 * - Stream SSE chunks from `/api/agent/run` into ChatModelRunResult
 * - Support resume mode when a thread already has a conversationId
 * - Honor abortSignal for cancellation
 *
 * SSE Protocol:
 *   Backend sends `data: {"type": "...", "content": "..."}` chunks.
 *   Each parsed chunk is yielded as a separate ChatModelRunResult update.
 *   Internal status/resume events are skipped (no UI surface).
 */
const stoppingThreads = new Map<string, { done: Promise<void>; deadline?: AbortSignal }>();
const STOP_SETTLE_MS = 10_000;

// Stop acknowledges cancellation before the runtime releases the conversation.
// Only a send immediately following a stop needs to check the last turn.
async function waitForStoppedTurn(threadId: string, signal: AbortSignal) {
  try {
    while (!signal.aborted) {
      const last = await conversationService.getById(threadId, { turnLimit: 1, signal });
      if (!last.streaming_message) return;
      await new Promise((resolve) => setTimeout(resolve, 1_000));
    }
  } catch (error) {
    // The normal submission conflict check remains authoritative.
    if (!signal.aborted) log.warn("[ChatModelAdapter] Could not verify stopped turn", error);
  }
}

export const remoteChatModelAdapter: ChatModelAdapter = {
  async *run({
    messages,
    abortSignal,
    context,
    runConfig,
    unstable_threadId,
  }: ChatModelRunOptions): AsyncGenerator<ChatModelRunResult, void> {
    // Clear step token counts from previous runs
    clearStepTokenCounts();

    // The page layer resolves remote thread metadata to the backend conversation ID.
    // It also injects `onServerConversationId` so we can report back the id
    // the backend auto-creates (via the `conversation_id` response header)
    // when this is the first message in a brand-new thread.
    const custom = runConfig?.custom as NexentRunConfig | undefined;
    const planStore = custom?.planStore ?? planRegistry;
    const planGeneration = planStore.reserve();
    const isNl2Agent = custom?.runtimeMode === "nl2agent";
    const isNl2Skill = custom?.runtimeMode === "nl2skill";
    const isAgentDebug = custom?.runtimeMode === "agent-debug";
    const isEphemeralRuntime = isNl2Agent || isNl2Skill || isAgentDebug;
    const serverThreadId = custom?.threadId;
    const numericServerThreadId = Number(serverThreadId);
    const hasServerConversationId =
      Number.isInteger(numericServerThreadId) && numericServerThreadId > 0;
    const onServerConversationId = custom?.onServerConversationId;
    const onRunId = custom?.onRunId;
    const isResume = !isAgentDebug && custom?.resume === true;
    const loadPersistedReplay = async () => {
      if (!isResume || abortSignal.aborted) return;
      try {
        const result = await custom?.loadPersistedReplay?.();
        return abortSignal.aborted ? undefined : result;
      } catch (error) {
        log.warn("[ChatModelAdapter] Persisted replay unavailable", error);
      }
    };
    const awaitingReplay = (
      result: ChatModelRunResult = {}
    ): ChatModelRunResult => ({
      ...result,
      // A finished local subscription must not be promoted to a completed turn.
      status: { type: "incomplete", reason: "other" },
      metadata: {
        ...result.metadata,
        custom: { ...result.metadata?.custom, awaitingReplay: true },
      },
    });
    // Freeze the controls before draft creation or other asynchronous work.
    const creationConfig = custom?.creationWorkbenchConfig
      ? structuredClone(custom.creationWorkbenchConfig)
      : undefined;
    const creatorTurn = custom?.turnModelControls ?? undefined;
    const preferenceScope = custom?.modelPreferenceScope ?? unstable_threadId;
    const draftSnapshot = preferenceScope && !isResume && (!hasServerConversationId || isAgentDebug)
      ? snapshotModelDrafts(preferenceScope)
      : undefined;
    let nl2AgentId =
      typeof custom?.agentId === "string"
        ? Number(custom.agentId)
        : custom?.agentId;

    // Extract user query: last user message text
    let lastUserIndex = -1;
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === "user") {
        lastUserIndex = i;
        break;
      }
    }

    const visibleQuery =
      lastUserIndex >= 0 ? extractTextContent([messages[lastUserIndex]]) : "";
    const lastUserCustom =
      isNl2Agent && lastUserIndex >= 0
        ? (messages[lastUserIndex].metadata?.custom as
            | {
                nl2agentCardAction?: Nl2AgentCardAction;
              }
            | undefined)
        : undefined;
    const structuredNl2AgentInput = lastUserCustom?.nl2agentCardAction;
    const query = structuredNl2AgentInput
      ? JSON.stringify(structuredNl2AgentInput)
      : visibleQuery;

    // Reply annotations: prefer the structured metadata on the outgoing user
    // message (manual append path and retries); fall back to the runConfig
    // channel used when in-flight uploads keep the library submission flow
    // in charge of the append. Resolved before the empty-query guard because
    // an annotation-only send (quoted reply, no typed text) carries an empty
    // query; the backend merges the quotes into the model-facing text.
    const messageAnnotations = fromMessageAnnotationWireItems(
      lastUserIndex >= 0
        ? (
            messages[lastUserIndex].metadata?.custom as
              | { annotations?: unknown }
              | undefined
          )?.annotations
        : undefined
    );
    const annotations = messageAnnotations.length
      ? messageAnnotations
      : fromMessageAnnotationWireItems(custom?.messageAnnotations);

    if (!isResume && !query && !annotations.length) {
      log.warn("[ChatModelAdapter] No user query found in messages");
      return;
    }
    if (isResume && !serverThreadId) {
      log.warn("[ChatModelAdapter] Cannot resume without a conversation ID");
      return;
    }
    if (
      isNl2Agent &&
      (!Number.isInteger(nl2AgentId) || Number(nl2AgentId) <= 0) &&
      custom?.autoCreateAgentDraft
    ) {
      const draft = await createWorkbenchAgentDraft(custom.agentAuthor || "");
      nl2AgentId = draft.agentId;
      await custom.onNl2AgentDraftCreated?.(draft);
    }
    if (
      isNl2Agent &&
      (!Number.isInteger(nl2AgentId) || Number(nl2AgentId) <= 0)
    ) {
      log.warn("[ChatModelAdapter] NL2Agent requires an editable Agent ID");
      return;
    }
    if (
      structuredNl2AgentInput &&
      structuredNl2AgentInput.agent_id !== nl2AgentId
    ) {
      log.warn("[ChatModelAdapter] Ignored mismatched NL2Agent action ID");
      return;
    }

    // Build history: all messages before the last user message
    const historyMessages =
      !isResume && lastUserIndex > 0 ? messages.slice(0, lastUserIndex) : [];
    const history = historyMessages.map((msg) => {
      const customMetadata = isNl2Agent
        ? (msg.metadata?.custom as
            | { nl2agentCardAction?: Nl2AgentCardAction }
            | undefined)
        : undefined;
      const historicalCard =
        isNl2Agent && msg.role === "assistant"
          ? (msg.metadata?.custom as { nl2a?: Nl2aMessage } | undefined)?.nl2a
          : undefined;
      const text = historicalCard
        ? JSON.stringify(historicalCard.content)
        : customMetadata?.nl2agentCardAction
          ? JSON.stringify(customMetadata.nl2agentCardAction)
          : extractTextContent([msg]);
      const historicalFiles = msg.role === "user" ? extractMinioFiles(msg) : [];
      return {
        role: msg.role === "user" ? ("user" as const) : ("assistant" as const),
        content: text,
        ...(historicalFiles.length > 0 ? { minio_files: historicalFiles } : {}),
      };
    });

    // Extract MinIO file metadata from the last user message's attachments.
    // The attachment adapter has already uploaded them by the time `run`
    // is called (assistant-ui calls `send()` before `run()`).
    const minioFiles = isResume
      ? []
      : extractMinioFiles(messages[lastUserIndex], (name) =>
          log.warn(
            "[ChatModelAdapter] Attachment missing upload metadata, skipping:",
            name
          )
        );

    // Build request payload. Resume only needs the conversation identity; the
    // backend owns the original query and execution state.
    const requestBody: Record<string, unknown> = {
      query: isResume ? (isNl2Agent || isNl2Skill ? "Resume" : "") : query,
      history: isResume ? [] : history,
      minio_files: minioFiles.length > 0 ? minioFiles : null,
      is_debug: isAgentDebug,
    };
    const clarificationResponse =
      lastUserIndex >= 0
        ? messages[lastUserIndex].metadata?.custom?.clarificationResponse
        : undefined;
    if (!isResume && !isNl2Agent && clarificationResponse) {
      requestBody.clarification_response = clarificationResponse;
    }
    // Reply annotations travel as a structured request field; an
    // annotation-only send keeps its empty query (see the guard above).
    if (!isResume && !isNl2Agent && annotations.length) {
      requestBody.annotations = annotations;
    }
    if (
      (!isEphemeralRuntime || isNl2Agent || isNl2Skill) &&
      hasServerConversationId
    ) {
      requestBody.conversation_id = numericServerThreadId;
    }

    // Pass selected agent if provided via custom (set by the page wrapper)
    if (
      (isAgentDebug || isNl2Agent || !isEphemeralRuntime) &&
      (isNl2Agent ? nl2AgentId != null : custom?.agentId != null)
    ) {
      const numericAgentId = isNl2Agent
        ? Number(nl2AgentId)
        : Number(custom?.agentId);
      if (!Number.isNaN(numericAgentId)) {
        requestBody.agent_id = numericAgentId;
      }
    }
    const enablePlan = isPlanningEnabled(
      custom?.enablePlan,
      custom?.workbenchConfig ? "workbench" : undefined,
      custom?.runtimeMode
    );
    requestBody.enable_plan = enablePlan;
    if (!isResume && !isEphemeralRuntime && custom?.knowledgeScope) {
      requestBody.knowledge_scope = custom.knowledgeScope;
    }

    // Pass selected model if provided via ModelContext (registered by ModelSelector)
    // For agent-debug mode, prefer the model passed via custom (from the compare panel selector)
    const modelName = context.config?.modelName;
    const modelIdFromCustom = custom?.modelId;

    if (isAgentDebug && modelIdFromCustom) {
      // Agent-debug mode: use the model from the compare panel selector
      requestBody.model_id = Number(modelIdFromCustom);
    } else if (modelName) {
      // Normal mode: use the model from ModelContext
      requestBody.model_id = Number(modelName);
    }
    const workbenchConfig = custom?.workbenchConfig;
    const workbenchStart =
      !!workbenchConfig && !isResume && !isEphemeralRuntime;
    const ordinarySend =
      !isResume && !isEphemeralRuntime &&
      !custom?.automationEntry && !clarificationResponse &&
      custom?.retry_user_message_id == null && custom?.retry_message_index == null;
    const agentFollowup = hasServerConversationId && !workbenchConfig && ordinarySend;
    const trackRun = workbenchStart || agentFollowup;
    const stopKey = trackRun && hasServerConversationId ? String(numericServerThreadId) : undefined;
    if (!isResume && !abortSignal.aborted) custom?.onRunSubmitting?.();
    const pendingStop = stopKey && stoppingThreads.get(stopKey);
    if (stopKey && pendingStop) {
      await pendingStop.done;
      if (pendingStop.deadline && ordinarySend) {
        if (stoppingThreads.get(stopKey) === pendingStop) {
          await waitForStoppedTurn(String(numericServerThreadId), AbortSignal.any([abortSignal, pendingStop.deadline]));
        }
        if (abortSignal.aborted) {
          // This new message was never submitted while the old run was closing.
          if (!abortSignal.reason?.detach) {
            // Starting the unsent turn cleared the local stop marker. Keep
            // recovery from replaying the previous run while it shuts down.
            custom?.onGenerationStopped?.(numericServerThreadId);
            if (workbenchStart) custom?.onMessageRejected?.(visibleQuery);
            custom?.onRunRejected?.(new Error("agent_run_conflict"), messages[lastUserIndex]);
          }
          return;
        }
        if (stoppingThreads.get(stopKey) === pendingStop) stoppingThreads.delete(stopKey);
      }
    }
    if (creatorTurn && (isNl2Agent || isNl2Skill))
      requestBody.model_id = creatorTurn.model_id;
    if (abortSignal?.aborted) return;
    if (!isResume && preferenceScope) {
      if (hasServerConversationId && !isAgentDebug) {
        const modelId = requestBody.model_id as number | undefined;
        try {
          await waitForConversationPreferenceSaves(numericServerThreadId, modelId);
          if (custom?.confirmModelSelection)
            await custom.confirmModelSelection(numericServerThreadId, modelId);
          await persistModelDrafts(preferenceScope, numericServerThreadId, modelId);
        } catch (error) {
          if (!custom?.onRunRejected) throw error;
          custom.onRunRejected(error, messages[lastUserIndex]);
          return;
        }
      } else {
        requestBody.model_parameter_preferences = draftSnapshot;
      }
    }
    if (abortSignal?.aborted) return;

    let backendConversationId = requestBody.conversation_id
      ? Number(requestBody.conversation_id)
      : null;
    let backendRunId: string | null = null;
    let backendStopPromise: Promise<void> | null = null;
    let abortHandled = false;
    let userAborted = false;
    const firstSubmission = !hasServerConversationId && !isResume && !isAgentDebug &&
      !isEphemeralRuntime && !custom?.automationEntry ? custom?.firstSubmission : undefined;
    // A follow-up needs its own receipt if the POST response never reaches us.
    const followupId = trackRun && hasServerConversationId
      ? "turn-" + Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
          byte.toString(16).padStart(2, "0")
        ).join("")
      : undefined;
    // Keep admission attached until an explicit stop can target the exact run.
    const admission = trackRun || firstSubmission ? new AbortController() : undefined;
    let admissionTimeout: ReturnType<typeof setTimeout> | undefined;
    let responseReceived = false;
    let admissionRejected = false;
    let receiptStop: Promise<void> | undefined;
    let releaseStop: (() => void) | undefined;
    let stopDeadline: AbortSignal | undefined;
    const trackStop = (conversationId: number) => {
      if (!trackRun || releaseStop) return;
      const key = String(conversationId);
      const done = new Promise<void>((resolve) => { releaseStop = resolve; });
      if (ordinarySend) stopDeadline = AbortSignal.timeout(STOP_SETTLE_MS);
      const pending = { done, deadline: stopDeadline };
      stoppingThreads.set(key, pending);
      const clearStop = () => {
        if (stoppingThreads.get(key) === pending) stoppingThreads.delete(key);
      };
      void done.then(() => {
        if (stopDeadline && !stopDeadline.aborted && backendStopPromise)
          stopDeadline.addEventListener("abort", clearStop, { once: true });
        else clearStop();
      });
    };
    const stopBackendRun = async (runId: string | number) => {
      if (backendStopPromise) return;
      const stop = stopDeadline
        ? conversationService.stop(runId, undefined, stopDeadline)
        : (isNl2Agent || isNl2Skill) && backendRunId
          ? conversationService.stop(runId, backendRunId)
          : conversationService.stop(runId);
      backendStopPromise = stop
        .then(() => undefined)
        .catch((error) => {
          if (agentFollowup) custom?.onStopUnconfirmed?.();
          log.error(
            `[ChatModelAdapter] Failed to stop backend run ${runId}:`,
            error
          );
        });
      await backendStopPromise;
    };
    const handleAbort = () => {
      if (abortHandled) return;
      abortHandled = true;
      const abortReason = abortSignal?.reason as
        | { detach?: boolean }
        | undefined;
      if (abortReason?.detach) {
        admission?.abort();
        log.log(
          `[ChatModelAdapter] Local stream detached from conversation ${backendConversationId ?? "unknown"}`
        );
        return;
      }
      userAborted = true;
      if (backendConversationId !== null) {
        trackStop(backendConversationId);
        custom?.onGenerationStopped?.(backendConversationId);
      }
      if (
        isNl2Agent &&
        Number.isInteger(nl2AgentId) &&
        Number(nl2AgentId) > 0
      ) {
        custom?.onNl2AgentStopped?.(Number(nl2AgentId));
      }
      if (admission && backendRunId === null) {
        if (responseReceived) admission.abort();
        else if (submissionId || followupId) {
          // Let already-arriving headers win, then look up the run without waiting for the POST.
          admissionTimeout = setTimeout(() => {
            receiptStop = recoverStop().finally(() => admission.abort());
          }, 0);
        } else admissionTimeout = setTimeout(() => admission.abort(), 60_000);
        return;
      }
      if (admission && backendRunId !== null) {
        admission.abort();
        void stopBackendRun(backendRunId).finally(() => releaseStop?.());
      } else if (backendConversationId !== null) {
        void stopBackendRun(backendConversationId);
      } else if (backendRunId !== null) {
        void stopBackendRun(backendRunId);
      }
    };
    abortSignal?.addEventListener("abort", handleAbort, { once: true });
    if (abortSignal?.aborted) handleAbort();
    const cleanupAbortHandler = () => {
      abortSignal?.removeEventListener("abort", handleAbort);
      clearTimeout(admissionTimeout);
    };

    let agentResponse:
      | ReadableStreamDefaultReader<Uint8Array>
      | { type: "json"; data: unknown };
    let returnedRuntimeMetadataVersion: number | undefined;
    let submissionId: string | undefined;
    let reportedConversationId: number | undefined;
    const bindServerConversation = (
      conversationId: string,
      titleManaged?: boolean
    ) => {
      const numericId = Number(conversationId);
      if (
        !Number.isSafeInteger(numericId) ||
        numericId <= 0 ||
        reportedConversationId !== undefined
      )
        return;
      reportedConversationId = numericId;
      backendConversationId = numericId;
      // A first Workbench send may be stopped before its server ID arrives.
      if (userAborted) trackStop(numericId);
      const confirmDraft = () => {
        if (preferenceScope && draftSnapshot) acknowledgeModelDrafts(preferenceScope, draftSnapshot);
      };
      if (submissionId && firstSubmission && titleManaged) {
        if (preferenceScope) bindModelDrafts(preferenceScope, numericId);
        firstSubmission.acknowledged(submissionId, conversationId, true, confirmDraft);
      } else {
        if (submissionId) firstSubmission?.acknowledged(submissionId, conversationId, titleManaged);
        confirmDraft();
      }
      if (userAborted && (!admission || firstSubmission)) {
        custom?.onGenerationStopped?.(numericId);
        if (!admission) void stopBackendRun(numericId);
      }
      if ((!userAborted || admission) && onServerConversationId) {
        const initialQuestion =
          !isResume && !hasServerConversationId ? query : undefined;
        if (titleManaged)
          onServerConversationId(String(numericId), initialQuestion, true);
        else onServerConversationId(String(numericId), initialQuestion);
      }
    };
    const recoverStop = async () => {
      // A lost POST response can still represent an accepted run. Never resubmit to cancel it.
      const key = submissionId ?? followupId;
      if (!key || backendRunId || backendStopPromise) return;
      const signal = AbortSignal.timeout(5_000);
      // Unlike a first turn, a follow-up can only be stopped after admission.
      for (const delay of [0, 250, 750, 2000]) {
        if (delay) await new Promise((resolve) => setTimeout(resolve, delay));
        if (signal.aborted || admissionRejected || backendRunId) return;
        const receipt = await conversationService.getFirstSubmission(key, signal);
        if (admissionRejected || backendRunId) return;
        if (!receipt) continue;
        const expectedId = followupId ? numericServerThreadId : backendConversationId;
        if (
          (expectedId && receipt.conversation_id !== expectedId) ||
          !/^[0-9a-f]{32}$/.test(receipt.run_id)
        ) break;
        if (followupId && receipt.status === "queued") continue;
        if (agentFollowup) {
          if (receipt.status === "failed") admissionRejected = true;
          if (receipt.status === "admitted") backendRunId = receipt.run_id;
        }
        if (submissionId) bindServerConversation(String(receipt.conversation_id), true);
        if (receipt.status === "queued" || receipt.status === "admitted") {
          admission?.abort();
          if (followupId && !responseReceived) custom?.onMessageAccepted?.(visibleQuery);
          await stopBackendRun(receipt.run_id);
        }
        return;
      }
      log.warn("[ChatModelAdapter] Could not confirm the run to stop");
    };
    const finishStop = async () => {
      try {
        if (!backendRunId) await (receiptStop ?? recoverStop());
        // A cancelled POST is not a rejection. A matching receipt can confirm
        // the send even when its response never reached the composer.
        if (agentFollowup && !admissionRejected) {
          if (!backendRunId) custom?.onStopUnconfirmed?.();
          else if (!responseReceived) custom?.onRunStarted?.();
        }
        await backendStopPromise;
      } finally {
        releaseStop?.();
      }
    };
    const consumeCreationEvent = (chunk: SseChunk | HumanInteractionEvent | null) => {
      if (chunk?.type !== "conversation_created") return false;
      const content: unknown = chunk.content;
      if (
        !hasServerConversationId &&
        !isResume &&
        content &&
        typeof content === "object" &&
        "conversation_id" in content &&
        typeof content.conversation_id === "number"
      ) {
        bindServerConversation(
          String(content.conversation_id),
          "title_managed" in content && content.title_managed === true
        );
      }
      return true;
    };
    try {
      if (workbenchStart && !custom?.retry_user_message_id) {
        const prior = messages.slice(0, lastUserIndex);
        let afterUserId = 0;
        for (const message of prior) {
          if (message.role !== "user") continue;
          const target = getConversationRetryTarget([message], message.id);
          afterUserId = Math.max(
            afterUserId,
            target?.retry_user_message_id ?? 0
          );
        }
        custom?.onMessageSubmitted?.(visibleQuery, afterUserId);
      }
      agentResponse = await conversationService.runAgent(
        {
          ...requestBody,
          query: String(requestBody.query || ""),
          clarification_response: requestBody.clarification_response as
            | ClarificationResponse
            | undefined,
          annotations: requestBody.annotations as
            | import("@/types/conversation").ApiMessageAnnotation[]
            | undefined,
          history: (requestBody.history || []) as Array<{
            role: string;
            content: string;
          }>,
          conversation_id: requestBody.conversation_id as number | undefined,
          minio_files: requestBody.minio_files as any,
          // Older runtimes require agent_id; both fields name the same draft.
          agent_id: requestBody.agent_id as number | undefined,
          target:
            isNl2Agent && nl2AgentId != null
              ? { type: "agent", id: Number(nl2AgentId) }
              : custom?.creationTarget,
          version_no: custom?.agentVersionNo,
          is_debug: isAgentDebug,
          is_resume: isResume,
          resume_message_id: isResume ? custom?.resumeMessageId : undefined,
          enable_plan: enablePlan,
          knowledge_scope: requestBody.knowledge_scope as
            | import("@/types/knowledgeScope").ConversationKnowledgeScope
            | undefined,
          runtime_mode: isNl2Agent
            ? "nl2agent"
            : isNl2Skill
              ? "nl2skill"
              : undefined,
          persist_history: isNl2Agent || isNl2Skill,
          creation_confirmation_message_id:
            isNl2Agent &&
            !isResume &&
            !serverThreadId &&
            !structuredNl2AgentInput
              ? custom?.resolveAgentCreationConfirmation?.(query)
              : undefined,
          request_id: isNl2Agent || isNl2Skill ? safeUUID() : undefined,
          retry_message_index: custom?.retry_message_index,
          retry_user_message_id: custom?.retry_user_message_id,
          workbench_config: isEphemeralRuntime ? creationConfig : undefined,
          draft_snapshot: isNl2Skill
            ? (custom?.getDraftSnapshot?.() ?? custom?.draftSnapshot)
            : undefined,
          language: isNl2Skill ? custom?.language : undefined,
          model_id: requestBody.model_id as number | undefined,
          model_parameter_preferences:
            requestBody.model_parameter_preferences as
              | Record<string, Record<string, unknown>>
              | undefined,
          metadata: custom?.runtimeMetadata,
          expected_metadata_version: custom?.runtimeMetadataVersion,
          entrypoint: workbenchConfig
            ? "workbench"
            : !isResume && !isEphemeralRuntime && custom?.automationEntry
              ? "automation"
              : undefined,
          workbench: workbenchConfig,
          expected_workbench_config_version: custom?.workbenchConfigVersion,
        },
        admission?.signal ?? abortSignal,
        bindServerConversation,
        (version) => {
          if (!userAborted) returnedRuntimeMetadataVersion = version;
        },
        (runId) => {
          backendRunId = runId;
          if (!userAborted) onRunId?.(runId);
          if (userAborted) {
            void stopBackendRun(runId);
          }
        },
        (version) => {
          if (!userAborted) custom?.onWorkbenchConfigVersion?.(version);
        },
        (id, index) => {
          if (
            !userAborted &&
            !isResume &&
            !isEphemeralRuntime &&
            lastUserIndex >= 0
          ) {
            acknowledgeConversationUser(messages[lastUserIndex].id, id, index);
          }
        },
        followupId ? () => followupId : firstSubmission && ((body) => {
          submissionId = firstSubmission.begin(body, visibleQuery, unstable_threadId);
          return submissionId;
        })
      );
      responseReceived = true;
      if (userAborted) {
        if (!("type" in agentResponse)) {
          custom?.onRunStarted?.();
          if (!isResume) custom?.onMessageAccepted?.(query);
          await agentResponse.cancel();
        }
        cleanupAbortHandler();
        await finishStop();
        return;
      }
      if (!("type" in agentResponse)) {
        planStore.activate(planGeneration);
        custom?.onRunStarted?.();
      }
      if (!("type" in agentResponse) && !isResume) {
        if (serverThreadId) custom?.firstSubmission?.continued?.(serverThreadId);
        custom?.onMessageAccepted?.(query);
      }
      if (custom?.runtimeMetadata !== undefined && (!submissionId || returnedRuntimeMetadataVersion !== undefined)) {
        custom.onRuntimeMetadataSent?.(returnedRuntimeMetadataVersion);
      }
    } catch (error: unknown) {
      const detached = (abortSignal.reason as { detach?: boolean } | undefined)?.detach;
      if (admission && detached) {
        cleanupAbortHandler();
        return;
      }
      // A transport failure after dispatch does not establish backend rejection.
      const definiteRejection =
        error instanceof ApiError &&
        error.code !== STATUS_CODES.SERVER_ERROR &&
        !(
          typeof error.code === "number" &&
          error.code >= 500 &&
          error.code < 600
        );
      if (
        submissionId &&
        definiteRejection &&
        backendConversationId == null &&
        ![
          "AGENTOS_ADMISSION_UNAVAILABLE",
          "AGENTOS_IDEMPOTENCY_CONFLICT",
          "request_failed",
        ].includes(String(error.code))
      ) {
        firstSubmission?.rejected(submissionId);
      }
      const conflict = error instanceof Error && error.message === "agent_run_conflict";
      admissionRejected ||= definiteRejection || conflict;
      if (workbenchStart && admissionRejected) {
        custom?.onMessageRejected?.(visibleQuery);
      }
      if (
        !userAborted &&
        error instanceof ApiError &&
        ["model_not_available", "model_unavailable"].includes(
          String(error.code)
        ) &&
        (error.details?.agent_id === undefined ||
          error.details.agent_id === requestBody.agent_id)
      ) {
        rejectModelSelection(Number(requestBody.model_id));
      }
      cleanupAbortHandler();
      if (userAborted && (submissionId || followupId) && !definiteRejection && !conflict) {
        await finishStop();
        if (submissionId || backendStopPromise || (agentFollowup && !admissionRejected)) return;
      }
      custom?.onRunRejected?.(error, messages[lastUserIndex]);
      if (
        error instanceof Error &&
        (userAborted ||
          error.name === "AbortError" ||
          error.message === "请求已被取消")
      ) {
        if (abortSignal?.aborted) handleAbort();
        await backendStopPromise;
        releaseStop?.();
        log.log("[ChatModelAdapter] Request aborted by user");
        return;
      }
      releaseStop?.();
      log.error("[ChatModelAdapter] Agent request failed:", error);
      if (
        error instanceof ApiError &&
        error.code === "WORKBENCH_CONFIG_VERSION_CONFLICT"
      ) {
        await custom?.onWorkbenchConfigConflict?.(visibleQuery);
      }
      if (custom?.onRunRejected) return;
      throw error;
    }

    if ("type" in agentResponse) {
      custom?.onNl2AgentCardResult?.(null);
      try {
        const payload = agentResponse.data;
        if (
          isResume &&
          payload &&
          typeof payload === "object" &&
          "replay_unavailable" in payload &&
          payload.replay_unavailable === true
        ) {
          const saved = await loadPersistedReplay();
          if (abortSignal.aborted) return;
          if (saved?.state === "terminal") yield saved.result;
          else if (saved?.state === "active" || custom?.resumePreviouslyActive)
            yield awaitingReplay();
        }
        log.log(
          "[ChatModelAdapter] JSON response (resume finished):",
          agentResponse.data
        );
      } finally {
        cleanupAbortHandler();
      }
      return;
    }

    const reader = agentResponse;
    const decoder = new TextDecoder();
    let buffer = "";

    // Keep one flat parts array in the exact order events are received. The
    // invocation map only tracks reasoning parts and attribution metadata;
    // it must not reorder parent and sub-agent output when parallel calls
    // interleave.
    type InvocationSlot = {
      invocationId: string;
      reasoningIdx: number | null;
      stepLabel: string;
      pendingStepLabel: string;
      pendingWhitespace: string;
    };
    const invocationSlots = new Map<string, InvocationSlot>();
    const contentParts: any[] = [];
    const traces = new Map<string, RetrievalTrace>();
    let aidpTraceGraphs: RetrievalTrace[] = [];
    const appendTrace = (part: Parameters<typeof collectTrace>[1]) => {
      const trace = collectTrace(traces, part);
      if (trace) aidpTraceGraphs = [...aidpTraceGraphs, trace];
    };
    const reviewPlans = new Map<string, ReviewPlan>();
    const streamTokenCounts = new Map<string, StepTokenCount>();
    let turnMetrics: TurnMetrics | undefined;
    let terminalOutcome: string | undefined;
    let replayUnavailable = false;
    let replayFallbackOutcome: string | undefined;
    const updateResumeStatus = (chunk: SseChunk) => {
      replayUnavailable ||= chunk.replayUnavailable === true;
      if (!["completed", "failed", "stopped"].includes(chunk.content)) return;
      if (chunk.replayUnavailable) replayFallbackOutcome = chunk.content;
      else terminalOutcome = chunk.content;
    };
    const parentReasoning = createReasoningAccumulator(
      contentParts,
      (previous, next) => finalAnswers.replaceReasoningPart(previous, next)
    );
    const nl2SkillFilePartIndices = new Map<string, number>();
    let nl2SkillSummaryPartIndex: number | null = null;
    type Nl2SkillAttemptCheckpoint = {
      files: Map<string, { index: number; part: any }>;
      summary: { index: number; part: any } | null;
    };
    const nl2SkillAttemptCheckpoints = new Map<
      string,
      Nl2SkillAttemptCheckpoint
    >();
    const classifyNl2SkillFile = (
      path: string
    ): Pick<Nl2SkillFileCardData, "kind" | "language"> => {
      const extension = path.split(".").pop()?.toLowerCase();
      if (extension === "md" || extension === "markdown") {
        return { kind: "markdown" };
      }
      if (extension === "py") {
        return { kind: "code", language: "python" };
      }
      if (extension === "sh" || extension === "bash") {
        return { kind: "code", language: "bash" };
      }
      return { kind: "generic" };
    };
    const upsertNl2SkillFile = (chunk: SseChunk) => {
      const path =
        chunk.type === "skill_body" ? "SKILL.md" : chunk.path || "file.txt";
      let partIndex = nl2SkillFilePartIndices.get(path);
      if (partIndex === undefined) {
        partIndex = contentParts.length;
        contentParts.push({
          type: "data",
          name: "nl2skill-file",
          data: {
            path,
            content: "",
            ...classifyNl2SkillFile(path),
            isStreaming: true,
          },
        });
        nl2SkillFilePartIndices.set(path, partIndex);
      }
      const currentPart = contentParts[partIndex] as {
        type: "data";
        name: "nl2skill-file";
        data: Nl2SkillFileCardData;
      };
      contentParts[partIndex] = {
        ...currentPart,
        data: {
          ...currentPart.data,
          content: currentPart.data.content + (chunk.content || ""),
        },
      };
    };
    const finishNl2SkillFiles = () => {
      for (const partIndex of nl2SkillFilePartIndices.values()) {
        const currentPart = contentParts[partIndex] as {
          type: "data";
          name: "nl2skill-file";
          data: Nl2SkillFileCardData;
        };
        contentParts[partIndex] = {
          ...currentPart,
          data: { ...currentPart.data, isStreaming: false },
        };
      }
    };
    const appendNl2SkillSummary = (content: string) => {
      if (nl2SkillSummaryPartIndex === null) {
        nl2SkillSummaryPartIndex = contentParts.length;
        contentParts.push({ type: "text", text: content });
        return;
      }
      const currentPart = contentParts[nl2SkillSummaryPartIndex] as {
        type: "text";
        text: string;
      };
      contentParts[nl2SkillSummaryPartIndex] = {
        ...currentPart,
        text: currentPart.text + content,
      };
    };
    const slotForInvocation = (invocationId: string): InvocationSlot | null =>
      invocationSlots.get(invocationId) ?? null;
    const ensureSlot = (invocationId: string): InvocationSlot => {
      let slot = invocationSlots.get(invocationId);
      if (!slot) {
        slot = {
          invocationId,
          reasoningIdx: null,
          stepLabel: "",
          pendingStepLabel: "",
          pendingWhitespace: "",
        };
        invocationSlots.set(invocationId, slot);
      }
      return slot;
    };

    // Sub-agent tracking. The streaming adapter no longer maintains a
    // ``subagent-group`` part type: instead it stamps a ``metadata`` object
    // onto every reasoning / tool-call / source part emitted while a
    // sub-agent is running. ``MessagePrimitive.GroupedParts`` in
    // ``thread.tsx`` reads that metadata via its ``groupBy`` callback and
    // clusters the nested parts inside a ``group-subagent-<id>-<runId>``
    // header (rendered as a collapsible card).
    //
    // ``runId`` distinguishes parallel invocations of the same sub-agent:
    // every ``subagent_start`` allocates a fresh run id so two simultaneous
    // calls to e.g. the same weather helper produce two independent groups
    // rather than being merged.
    //
    // Parallel siblings are tracked in a Map keyed by the backend's stable
    // ``invocation_id``. A LIFO stack would mis-attribute a sibling's chunks
    // when both are open simultaneously. The Map also lets us close exactly
    // the run named by a ``subagent_end.invocation_id`` regardless of which
    // sibling finished first.
    interface ActiveSubAgent {
      runId: string;
      agentId: number | string;
      agentName: string;
      invocationName?: string;
      task?: string;
      depth: number;
      isRunning: boolean;
      invocationId: string;
      // Reference to the per-invocation slot in ``invocationSlots`` that
      // owns this descriptor's parts list. Kept alongside the
      // descriptor so a finished invocation still routes any trailing
      // cleanup to the same slot.
      slot: InvocationSlot;
    }
    const activeSubAgents = new Map<string, ActiveSubAgent>();
    // Most-recently-touched invocation id. Used as the "active" scope for
    // streaming chunks that don't carry their own invocation_id (e.g. legacy
    // backends). Updated by every subagent_start/end and by direct chunk
    // attribution when invocation_id is present.
    let activeInvocationId: string | null = null;
    let subAgentRunCounter = 0;
    const currentSubAgent = (): ActiveSubAgent | null =>
      activeInvocationId
        ? (activeSubAgents.get(activeInvocationId) ?? null)
        : null;
    const buildMetadata = (): SubAgentPartMetadata | null => {
      const top = currentSubAgent();
      if (!top) return null;
      return {
        subagentId: top.agentId,
        runId: top.runId,
        agentName: top.agentName,
        invocationName: top.invocationName,
        depth: top.depth,
        task: top.task,
        isRunning: top.isRunning,
      };
    };
    // Helpers to activate a sub-agent scope for metadata attribution.
    const activateSubAgent = (invocationId: string) => {
      activeInvocationId = invocationId;
    };
    // Resolve the sub-agent slot for a chunk's ``invocation_id`` and
    // activate it as the current scope. Returns null when the chunk belongs
    // to the parent agent (no invocation_id, or unknown invocation_id).
    //
    // Key invariant: never fall back to a sub-agent when the chunk doesn't
    // carry a matching invocation_id. Otherwise parent-agent reasoning /
    // tool chunks that arrive interleaved with sub-agent chunks would be
    // mis-attributed to whatever sub-agent happens to be on the stack,
    // creating spurious "phantom" sub-agent cards.
    const resolveSubAgent = (
      invocationId: string | undefined
    ): ActiveSubAgent | null => {
      if (!invocationId) {
        // Parent chunks do not carry an invocation ID. Never reuse the last
        // sibling scope because parallel calls may still be active.
        activeInvocationId = null;
        return null;
      }
      const resolved = activeSubAgents.get(invocationId);
      if (!resolved) {
        // An explicit but unknown ID must never reuse the previously active
        // sibling. Treat it as parent output to prevent cross-card mixing.
        activeInvocationId = null;
        return null;
      }
      activateSubAgent(invocationId);
      return resolved;
    };

    type SubAgentAttemptCheckpoint = {
      invocationId: string;
      reasoningIdx: number | null;
      textLength: number;
      pendingStepLabel: string;
      pendingWhitespace: string;
    };
    const subAgentAttemptCheckpoints = new Map<
      string,
      SubAgentAttemptCheckpoint
    >();
    const removeContentPart = (index: number) => {
      contentParts.splice(index, 1);
      for (const [path, partIndex] of nl2SkillFilePartIndices) {
        if (partIndex === index) nl2SkillFilePartIndices.delete(path);
        else if (partIndex > index) {
          nl2SkillFilePartIndices.set(path, partIndex - 1);
        }
      }
      if (nl2SkillSummaryPartIndex === index) nl2SkillSummaryPartIndex = null;
      else if (
        nl2SkillSummaryPartIndex !== null &&
        nl2SkillSummaryPartIndex > index
      ) {
        nl2SkillSummaryPartIndex -= 1;
      }
      for (const slot of invocationSlots.values()) {
        if (slot.reasoningIdx === index) slot.reasoningIdx = null;
        else if (slot.reasoningIdx !== null && slot.reasoningIdx > index) {
          slot.reasoningIdx -= 1;
        }
      }
    };
    const beginNl2SkillAttempt = (attemptId: string) => {
      if (!isNl2Skill) return;
      const files = new Map<string, { index: number; part: any }>();
      for (const [path, index] of nl2SkillFilePartIndices) {
        const part = contentParts[index];
        files.set(path, {
          index,
          part: {
            ...part,
            data:
              part?.data && typeof part.data === "object"
                ? { ...part.data }
                : part?.data,
          },
        });
      }
      const summary =
        nl2SkillSummaryPartIndex === null
          ? null
          : {
              index: nl2SkillSummaryPartIndex,
              part: { ...contentParts[nl2SkillSummaryPartIndex] },
            };
      nl2SkillAttemptCheckpoints.set(attemptId, { files, summary });
    };
    const rollbackNl2SkillAttempt = (checkpoint: Nl2SkillAttemptCheckpoint) => {
      const createdIndices = new Set<number>();
      for (const [path, index] of nl2SkillFilePartIndices) {
        if (!checkpoint.files.has(path)) createdIndices.add(index);
      }
      if (checkpoint.summary === null && nl2SkillSummaryPartIndex !== null) {
        createdIndices.add(nl2SkillSummaryPartIndex);
      }
      for (const index of [...createdIndices].sort((a, b) => b - a)) {
        removeContentPart(index);
      }

      nl2SkillFilePartIndices.clear();
      for (const [path, snapshot] of checkpoint.files) {
        contentParts[snapshot.index] = snapshot.part;
        nl2SkillFilePartIndices.set(path, snapshot.index);
      }
      if (checkpoint.summary) {
        contentParts[checkpoint.summary.index] = checkpoint.summary.part;
        nl2SkillSummaryPartIndex = checkpoint.summary.index;
      } else {
        nl2SkillSummaryPartIndex = null;
      }
    };
    const resolveNl2SkillAttempt = (
      attemptId: string,
      phase: "rollback" | "commit"
    ) => {
      if (!isNl2Skill) return;
      const checkpoint = nl2SkillAttemptCheckpoints.get(attemptId);
      nl2SkillAttemptCheckpoints.delete(attemptId);
      if (phase !== "rollback" || !checkpoint) return;
      rollbackNl2SkillAttempt(checkpoint);
    };
    const handleModelAttemptControl = (chunk: SseChunk): boolean => {
      if (
        chunk.type !== "model_attempt_control" ||
        !chunk.attempt_id ||
        !chunk.phase
      ) {
        return false;
      }
      finalAnswers.control(chunk);
      const top = resolveSubAgent(chunk.invocation_id);
      if (!top) {
        if (chunk.phase === "begin") {
          parentReasoning.beginAttempt(chunk.attempt_id);
          beginNl2SkillAttempt(chunk.attempt_id);
        } else if (chunk.phase === "rollback") {
          resolveNl2SkillAttempt(chunk.attempt_id, "rollback");
          parentReasoning.rollbackAttempt(chunk.attempt_id);
        } else {
          resolveNl2SkillAttempt(chunk.attempt_id, "commit");
          parentReasoning.commitAttempt(chunk.attempt_id);
        }
        if (isNl2Skill) custom?.onNl2SkillEvent?.(chunk);
        return true;
      }

      if (chunk.phase === "begin") {
        const idx = top.slot.reasoningIdx;
        subAgentAttemptCheckpoints.set(chunk.attempt_id, {
          invocationId: top.invocationId,
          reasoningIdx: idx,
          textLength: idx === null ? 0 : (contentParts[idx]?.text?.length ?? 0),
          pendingStepLabel: top.slot.pendingStepLabel,
          pendingWhitespace: top.slot.pendingWhitespace,
        });
        return true;
      }

      const checkpoint = subAgentAttemptCheckpoints.get(chunk.attempt_id);
      subAgentAttemptCheckpoints.delete(chunk.attempt_id);
      if (chunk.phase !== "rollback" || !checkpoint) return true;
      const slot = slotForInvocation(checkpoint.invocationId);
      if (!slot) return true;
      slot.pendingStepLabel = checkpoint.pendingStepLabel;
      slot.pendingWhitespace = checkpoint.pendingWhitespace;
      if (slot.reasoningIdx === null) return true;
      if (checkpoint.reasoningIdx === null) {
        removeContentPart(slot.reasoningIdx);
      } else {
        const part = contentParts[slot.reasoningIdx];
        if (part?.type === "reasoning") {
          part.text = part.text.slice(0, checkpoint.textLength);
        }
      }
      return true;
    };

    const flushOpenReasoning = (specificInvocationId?: string | null) => {
      if (specificInvocationId) {
        const entry = activeSubAgents.get(specificInvocationId);
        if (!entry || entry.slot.reasoningIdx === null) return;
        const index = entry.slot.reasoningIdx;
        if (contentParts[index].text === entry.slot.stepLabel) {
          removeContentPart(index);
        } else {
          contentParts[index].status = { type: "done" };
        }
        entry.slot.reasoningIdx = null;
        entry.slot.stepLabel = "";
        return;
      }
      parentReasoning.close();
    };
    const flushAllOpenReasoning = () => {
      // Final defensive close at stream end. Closes any per-invocation
      // reasoning part that was still streaming so the rendering layer
      // sees a ``done`` status on the last byte.
      for (const entry of activeSubAgents.values()) {
        if (entry.slot.reasoningIdx !== null) {
          flushOpenReasoning(entry.invocationId);
        }
      }
      parentReasoning.close();
    };
    const finalAnswers = createFinalAnswerProjection(
      contentParts,
      removeContentPart
    );

    // Helper: build a fresh sub-agent metadata object for a given invocation.
    function subAgentMetadataFor(entry: ActiveSubAgent): SubAgentPartMetadata {
      return {
        subagentId: entry.agentId,
        runId: entry.runId,
        agentName: entry.agentName,
        invocationName: entry.invocationName,
        depth: entry.depth,
        task: entry.task,
        isRunning: entry.isRunning,
      };
    }

    // Accumulate search sources and verified images across the stream. Images
    // are rendered at safe markers inside the answer markdown; source parts
    // remain grouped at the end for the sources panel.
    //
    // Preserves cite_index for [[b1]] → source registry linkage.
    const searchSourcesAccumulator: SearchSource[] = [];
    const searchImagesAccumulator: SearchSource[] = [];
    const consumedImageMetadata = new Set<SearchSource>();
    let nl2a: Nl2aMessage | undefined;
    let promptCardResultDelivered = false;
    const acceptNl2aBoundary = (chunk: SseChunk): boolean => {
      const parsedNl2a = parseNl2aMessage(chunk);
      if (!parsedNl2a) return false;
      if (nl2a) {
        log.error(
          "[ChatModelAdapter] Ignored additional NL2Agent card in one run",
          {
            acceptedSubtype: nl2a.content.subtype,
            ignoredSubtype: parsedNl2a.content.subtype,
          }
        );
        return false;
      }
      nl2a = parsedNl2a;
      if (
        structuredNl2AgentInput?.subtype === "prompt_generation" &&
        parsedNl2a.content.subtype === "prompt_generation" &&
        parsedNl2a.content.card_id === structuredNl2AgentInput.result?.card_id
      ) {
        promptCardResultDelivered = true;
        custom?.onNl2AgentCardResult?.(parsedNl2a);
      }
      return true;
    };
    const deliveredNl2AgentStates = new Set<string>();
    let workflowStates: Nl2AgentStateEvent[] = [];
    const upsertCreatedAgentPart = () => {
      if (!isNl2Agent) return;
      const agentId = Number(nl2AgentId);
      if (!Number.isInteger(agentId) || agentId <= 0) return;
      const existing = contentParts.find(
        (part) => part.type === "data" && part.name === "nl2agent-created"
      );
      if (existing) {
        existing.data.completed = true;
      } else {
        contentParts.push({
          type: "data",
          name: "nl2agent-created",
          data: { agentId, completed: true },
        });
      }
    };
    const deliverNl2AgentState = (chunk: SseChunk) => {
      if (!isNl2Agent || userAborted) return;
      const event = parseNl2AgentState(chunk.content);
      if (!event) {
        log.warn("[ChatModelAdapter] Ignored invalid nl2a_state payload");
        return;
      }
      if (event.agent_id !== Number(nl2AgentId)) return;
      if (
        event.event === "agent_draft_fields_saved" &&
        event.updated_fields.includes("tags")
      ) {
        clearCachedAssignmentsByResource("agent", String(event.agent_id));
      }
      workflowStates = recordNl2AgentState(workflowStates, event);
      const eventKey = JSON.stringify(event);
      if (event.event !== "agent_draft_fields_saved") {
        if (deliveredNl2AgentStates.has(eventKey)) return;
        deliveredNl2AgentStates.add(eventKey);
      }
      if (
        event.event === "agent_generation_completed" &&
        event.agent_id === Number(nl2AgentId)
      )
        upsertCreatedAgentPart();
      custom?.onNl2AgentState?.(event);
    };
    let verificationPanel: VerificationPanelPart | null = null;

    const appendSearchImages = (imageUrls: string[]) => {
      const imageMetadata = searchSourcesAccumulator.filter(
        (source) => source.isImage
      );

      for (const imageUrl of imageUrls) {
        if (!imageUrl) continue;

        const metadata = imageMetadata.find(
          (source) =>
            source.url === imageUrl && !consumedImageMetadata.has(source)
        );
        if (metadata) consumedImageMetadata.add(metadata);
        const imageSource: SearchSource = {
          ...metadata,
          url: imageUrl,
          title: metadata?.title || imageUrl,
          text: metadata?.text,
          citeIndex: metadata?.citeIndex ?? 0,
          toolSign: metadata?.toolSign ?? "",
          sourceType: "url",
          isImage: true,
          imageKey:
            metadata?.imageKey ||
            (metadata?.toolSign && metadata?.citeIndex !== undefined
              ? `${metadata.toolSign}${metadata.citeIndex}`
              : undefined),
        };
        searchImagesAccumulator.push(imageSource);
      }
    };

    const appendKnowledgeImages = (payload: unknown) => {
      for (const picture of parseKnowledgePictures(payload)) {
        const key = knowledgeReferenceKey(picture);
        if (
          searchImagesAccumulator.some(
            (image) =>
              knowledgeReferenceKey(image) === key &&
              image.citeIndex === picture.citeIndex &&
              image.toolSign === picture.toolSign
          )
        )
          continue;
        searchImagesAccumulator.push({
          ...picture,
          url: "",
          title: "",
          sourceType: "file",
          isImage: true,
          imageKey: `${picture.toolSign}${picture.citeIndex}`,
        });
      }
    };

    const updateVerificationPanel = (result: VerificationContent): boolean => {
      // Each verification lifecycle begins with `start`. Create its card as
      // soon as that SSE event arrives so all following phases stream into it.
      if (result.phase === "start") {
        completeVerificationPanel();
        verificationPanel = {
          type: "verification-panel",
          results: [],
          completed: false,
        };
        contentParts.push(verificationPanel);
      }
      if (!verificationPanel) return false;
      verificationPanel.results.push(result);
      return true;
    };

    const completeVerificationPanel = () => {
      if (verificationPanel) verificationPanel.completed = true;
    };

    // Older servers send status markers instead of a search_memory tool.
    const updateMemoryStatus = (chunk: SseChunk): boolean => {
      let marker: unknown = chunk.content;
      if (chunk.content?.startsWith("{")) {
        try {
          marker = JSON.parse(chunk.content)?.message;
        } catch {
          return false;
        }
      }
      const data =
        marker === "<MEM_START>"
          ? "memoryRetrieving"
          : marker === "<MEM_DONE>"
            ? "memoryRetrieved"
            : marker === "<MEM_FAILED>"
              ? "memoryFailed"
              : null;
      if (!data) return false;
      const existing = contentParts.findLastIndex(
        (part) =>
          part.type === "data" &&
          part.name === "memory-search" &&
          part.invocation_id === chunk.invocation_id &&
          part.data === "memoryRetrieving"
      );
      const part = {
        type: "data",
        name: "memory-search",
        data,
        invocation_id: chunk.invocation_id,
      };
      if (existing < 0) contentParts.push(part);
      else contentParts[existing] = part;
      return true;
    };

    const updateHistorySummary = (raw: string): boolean => {
      let payload: Record<string, unknown>;
      try {
        payload = JSON.parse(raw) as Record<string, unknown>;
      } catch {
        return false;
      }
      if (
        !payload ||
        typeof payload !== "object" ||
        payload.display_in_next_turn === true
      ) {
        return false;
      }
      const displayId = payload.display_id;
      const existingIndex = contentParts.findIndex(
        (part) =>
          part.type === "data" &&
          part.name === "history-summary" &&
          part.data.display_id === displayId &&
          (typeof displayId === "string" ||
            part.data.status === "compacting" ||
            part.data.status === "ready")
      );
      if (payload.status === "idle") {
        if (existingIndex >= 0) contentParts.splice(existingIndex, 1);
        return true;
      }
      if (
        payload.status !== "compacting" &&
        payload.status !== "ready" &&
        payload.status !== "accepted"
      ) {
        return false;
      }
      const part = { type: "data", name: "history-summary", data: payload };
      if (existingIndex >= 0) contentParts[existingIndex] = part;
      else if (payload.display_scope === "turn_start")
        contentParts.unshift(part);
      else contentParts.push(part);
      return true;
    };

    // Generate a stable message ID for this stream so MarkdownText can look up sources
    const messageId = `msg_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const fileAttachments = new Map<string | number, CompleteAttachment>();
    const mergeFileAttachments = (content: string) => {
      for (const attachment of parseFileAttachments(content)) {
        const index = fileAttachments.size;
        const objectName = attachment.object_name;
        const key =
          typeof objectName === "string" && objectName ? objectName : index;
        const id =
          fileAttachments.get(key)?.id ?? `${messageId}-skill-file-${index}`;
        fileAttachments.set(key, { ...attachment, id });
      }
      const skillFileAttachments = [...fileAttachments.values()];
      skillFileUploadsRegistry.set(messageId, skillFileAttachments);
      return {
        type: "text" as const,
        text: "",
        isSkillFiles: true,
        skillFileAttachments,
      };
    };
    const resolveStreamStatus = (
      streamFinished: boolean
    ): ChatModelRunResult["status"] => {
      if (terminalOutcome) return messageExecutionStatus(terminalOutcome);
      if (userAborted) return messageExecutionStatus("stopped");
      if (!streamFinished) return messageExecutionStatus("streaming");
      if (replayFallbackOutcome)
        return messageExecutionStatus(replayFallbackOutcome);
      // Legacy streams without a terminal event infer their outcome at EOF.
      return messageExecutionStatus(
        hasRootExecutionError(contentParts) ? "failed" : "completed"
      );
    };

    const buildStreamResult = (
      content: typeof contentParts,
      streamFinished = false
    ): ChatModelRunResult => {
      const status = resolveStreamStatus(streamFinished);
      return {
        status,
        content: collapseSubAgentParts(
          content.map((part) =>
            part.type === "data" &&
            part.name === "clarification" &&
            status?.type === "incomplete"
              ? { ...part, data: { ...part.data, completed: false } }
              : part
          )
        ),
        metadata: {
          custom: {
            ...(!isAgentDebug &&
            !isNl2Agent &&
            !isNl2Skill &&
            (backendRunId || isResume)
              ? {
                  evolutionReply: {
                    conversationId: backendConversationId,
                    runId: isResume ? undefined : backendRunId,
                    messageId: isResume ? custom?.resumeMessageId : undefined,
                  },
                }
              : {}),
            ...(nl2a ? { nl2a } : {}),
            ...(workflowStates.length
              ? { nl2agentStates: workflowStates }
              : {}),
            ...(aidpTraceGraphs.length ? { aidpTraceGraphs } : {}),
            stepTokenCounts: [...streamTokenCounts.values()],
            ...(turnMetrics ? { turnMetrics } : {}),
          },
        },
      };
    };

    const streamStartTime = Date.now();
    let firstTokenTime: number | undefined;
    let toolCallCount = 0;
    let storedTiming: ReturnType<typeof buildTimingResult> | null = null;

    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        if (userAborted || abortSignal.aborted) return;

        buffer += decoder.decode(value, { stream: true });

        // Split by SSE line boundaries; keep last incomplete line in buffer
        const lines = buffer.split(/\r?\n/);
        buffer = lines.pop() ?? "";

        for (const line of lines) {
          const chunk = parseSseChunk(line);
          if (!chunk || consumeCreationEvent(chunk)) continue;
          if (chunk.type === "turn_metrics") {
            turnMetrics = parseTurnMetricsEvent(chunk.content);
            continue;
          }
          if (chunk.type === "status") {
            updateResumeStatus(chunk);
            continue;
          }
          if (chunk.type === "final_answer") {
            chunk.content = unwrapFinalAnswer(chunk.content);
          }

          if (isHumanInteractionEvent(chunk)) {
            flushOpenReasoning();
            if (
              appendClarificationPart(
                contentParts,
                chunk.content,
                chunk.unit_index,
                undefined,
                undefined,
                reviewPlans.get(chunk.invocation_id ?? "root")
              )
            ) {
              yield buildStreamResult(contentParts);
            }
            continue;
          }
          if (handleModelAttemptControl(chunk)) {
            yield buildStreamResult(contentParts);
            continue;
          }
          if (
            chunk.type === "final_answer" &&
            isClarificationFallback(contentParts, chunk.content)
          ) {
            flushOpenReasoning();
            completeVerificationPanel();
            continue;
          }

          // Internal status / resume events: skip
          if (chunk.type === "status") continue;

          if (chunk.type === "workbench_config_resolved") {
            notifyWorkbenchConfigResolved(
              chunk.content,
              custom?.onWorkbenchConfigVersion
            );
            continue;
          }
          if (chunk.type === "history_summary") {
            flushOpenReasoning();
            if (updateHistorySummary(chunk.content)) {
              yield buildStreamResult(contentParts);
            }
            continue;
          }

          if (chunk.type === "knowledge_scope_resolved") {
            notifyKnowledgeScopeResolved(
              chunk.content as unknown,
              custom?.onKnowledgeScopeResolved
            );
            continue;
          }

          if (isNl2Skill) {
            custom?.onNl2SkillEvent?.(chunk);
            if (chunk.type === "skill_metadata") continue;
            if (chunk.type === "skill_body" || chunk.type === "file_content") {
              flushOpenReasoning();
              upsertNl2SkillFile(chunk);
              yield buildStreamResult(contentParts);
              continue;
            }
            if (chunk.type === "summary") {
              flushOpenReasoning();
              appendNl2SkillSummary(chunk.content);
              yield buildStreamResult(contentParts);
              continue;
            }
            if (chunk.type === "done") {
              flushOpenReasoning();
              finishNl2SkillFiles();
              yield buildStreamResult(contentParts);
              continue;
            }
          }

          // Handle token_count - store timing for final yield
          if (chunk.type === "token_count") {
            storedTiming = buildTimingFromTokenCount(chunk, streamTokenCounts);
            continue; // Don't yield for internal data chunks
          }

          if (chunk.type === "plan") {
            const plan = parsePlan(chunk.content);
            const reviewPlan = parseReviewPlan(chunk.content);
            if (reviewPlan)
              reviewPlans.set(chunk.invocation_id ?? "root", reviewPlan);
            if (plan && planStore.isCurrent(planGeneration))
              planStore.set(plan);
            continue;
          }

          if (chunk.type === "plan_step_update") {
            const update = parsePlanStepUpdate(chunk.content);
            if (update && planStore.isCurrent(planGeneration))
              planStore.updateStep(update.stepId, update.status);
            continue;
          }

          // Track timing for first content token
          if (firstTokenTime === undefined && chunk.type === "text") {
            firstTokenTime = Date.now() - streamStartTime;
          }

          if (chunk.type === "step_count") {
            finalAnswers.recordStep(chunk);
            // NL2Skill can emit a step marker with no thinking text. It is
            // metadata, not a standalone reasoning card in creation mode.
            if (isNl2Skill) continue;
            // A new model step closes the previous reasoning part.
            // Show the logical step before any model token. Attempts only
            // snapshot/restore text after this stable label.
            flushOpenReasoning(chunk.invocation_id);
            const top = resolveSubAgent(chunk.invocation_id);
            if (top) {
              top.slot.reasoningIdx = null;
              top.slot.stepLabel = chunk.content;
              top.slot.pendingStepLabel = chunk.content;
              top.slot.pendingWhitespace = "";
            } else {
              parentReasoning.queueStepLabel(chunk.content);
            }
            yield buildStreamResult(contentParts);
            continue;
          }

          if (chunk.type === "files" || chunk.type === "skill_files") {
            flushOpenReasoning();
            // Keep message-level snapshots in arrival order when sub-agent
            // parts are regrouped for display.
            contentParts.push(mergeFileAttachments(chunk.content));
            yield buildStreamResult(contentParts);
            continue;
          }

          if (chunk.type === "aidp_trace_graph") {
            appendTrace(chunk);
            yield buildStreamResult(contentParts);
            continue;
          }
          // Attach execution logs to their originating tool call. Ignore
          // uncorrelated logs so internal data is never rendered as chat text.
          if (chunk.type === "sandbox_execution") {
            if (attachSandboxExecution(contentParts, chunk)) {
              yield buildStreamResult(contentParts);
            }
            continue;
          }
          if (chunk.type === "memory_search") {
            if (updateMemoryStatus(chunk)) yield buildStreamResult(contentParts);
            continue;
          }
          if (chunk.type === "execution_logs") {
            attachExecutionLogsToTool(contentParts, chunk);
            completeTrailingToolCalls(contentParts);
            yield buildStreamResult(contentParts);
            continue;
          }

          if (chunk.type === "nl2a") {
            if (acceptNl2aBoundary(chunk)) {
              yield buildStreamResult(contentParts);
            }
            continue;
          }

          if (chunk.type === "nl2a_state") {
            deliverNl2AgentState(chunk);
            if (isNl2Agent) {
              yield buildStreamResult(contentParts);
            }
            continue;
          }

          if (chunk.type === "automation_confirmation") {
            publishAutomationConfirmation(chunk.content);
            continue;
          }

          if (chunk.type === "automation_proposal") {
            const proposal = parseAutomationProposal(chunk.content);
            if (proposal) {
              flushOpenReasoning();
              contentParts.push({
                type: "data",
                name: "automation-proposal",
                data: proposal,
              });
              yield buildStreamResult(contentParts);
            } else {
              log.warn(
                "[ChatModelAdapter] Failed to parse automation proposal"
              );
            }
            continue;
          }

          // Handle picture_web: accumulate image URLs and attach them to the
          // most recent tool call (matched by unit_index when available) so the
          // ToolFallback can render them inline.
          if (chunk.type === "picture_web") {
            try {
              const parsed = JSON.parse(chunk.content);
              const imageUrls: string[] = Array.isArray(parsed?.images_url)
                ? parsed.images_url
                : [];
              appendSearchImages(imageUrls);
              appendKnowledgeImages(parsed);
            } catch (e) {
              log.warn("[ChatModelAdapter] Failed to parse picture_web:", e);
            }
            continue;
          }

          // Each verification `start` event creates a card immediately;
          // following events for that lifecycle update the same card.
          if (chunk.type === "verification") {
            const parsed = parseVerification(chunk);
            if (parsed) {
              flushOpenReasoning();
              if (updateVerificationPanel(parsed)) {
                yield buildStreamResult(contentParts);
              }
            }
            continue;
          }

          if (chunk.type === "final_answer") {
            const top = resolveSubAgent(chunk.invocation_id);
            if (chunk.reclassify_step) {
              if (top) top.slot.reasoningIdx = null;
              else parentReasoning.detach();
            }
            finalAnswers.apply(
              chunk,
              top ? subAgentMetadataFor(top) : undefined
            );
            if (chunk.answer_phase !== "delta") {
              for (const part of contentParts) {
                const sameScope = top
                  ? part.metadata?.runId === top.runId
                  : !part.metadata?.subagentId;
                if (sameScope && part.type === "text" && part.isError) {
                  delete part.isError;
                  part.isWarning = true;
                }
              }
            }
            flushOpenReasoning(chunk.invocation_id);
            if (!chunk.invocation_id && chunk.answer_phase !== "delta")
              completeVerificationPanel();
            yield buildStreamResult(contentParts);
            continue;
          }

          // Complete only the lifecycle belonging to this terminal event.
          if (
            chunk.type === "error" ||
            chunk.type === "agent_finish" ||
            chunk.type === "max_steps_reached"
          ) {
            flushOpenReasoning(chunk.invocation_id);
            if (!chunk.invocation_id) completeVerificationPanel();
          }

          if (chunk.type === "warning") {
            // Preserve ordering without treating a recoverable issue as the
            // end of the verification/run lifecycle.
            flushOpenReasoning();
          }

          // Sub-agent boundary handling. ``subagent_start`` registers a new
          // invocation in the per-id map (so parallel siblings stay
          // independent) and emits a stamp ``data`` part so the
          // ``group-subagent-<id>-<runId>`` cluster appears in
          // ``MessagePrimitive.GroupedParts`` immediately (the header card
          // reads agentName / task / running from this stamp even before the
          // first reasoning chunk arrives). Subsequent reasoning/tool/source
          // parts pick up the same metadata via ``buildMetadata()``.
          // ``subagent_end`` flips ``isRunning`` on every member part and
          // closes exactly the invocation named by ``invocation_id`` rather
          // than blindly popping the most recent stack entry.
          if (chunk.type === "subagent_start") {
            // Commit parent reasoning before opening the first nested card so
            // the transient parent part cannot be reordered behind it.
            flushOpenReasoning();
            const payload = parseSubAgentStart(chunk.content);
            const agentId =
              payload.agent_id ??
              chunk.agent_id ??
              `unknown-${subAgentRunCounter}`;
            subAgentRunCounter += 1;
            const runId = `run-${subAgentRunCounter}`;
            const invocationId =
              payload.invocation_id ?? chunk.invocation_id ?? runId;
            const descriptor: ActiveSubAgent = {
              runId,
              agentId,
              agentName: payload.agent_name || chunk.agent_name || "subagent",
              invocationName: payload.invocation_name,
              task: payload.task,
              depth:
                typeof chunk.depth === "number"
                  ? chunk.depth
                  : activeSubAgents.size,
              isRunning: true,
              invocationId,
              slot: ensureSlot(invocationId),
            };
            activeSubAgents.set(invocationId, descriptor);
            activeInvocationId = invocationId;
            contentParts.push({
              type: "data",
              name: "subagent-boundary",
              data: { kind: "start", ...descriptor },
              metadata: subAgentMetadataFor(descriptor),
            });
            yield buildStreamResult(contentParts);
            continue;
          }

          if (chunk.type === "subagent_end") {
            const payload = parseSubAgentEnd(chunk.content);
            const invocationId = payload.invocation_id ?? chunk.invocation_id;
            const closing = invocationId
              ? activeSubAgents.get(invocationId)
              : undefined;
            if (closing) {
              closing.isRunning = false;
              if (payload.agent_name) closing.agentName = payload.agent_name;
              // Close this invocation's reasoning slot in-place so subsequent
              // sibling chunks can keep adding parts without leaving dangling
              // streaming reasoning on the finishing run.
              if (closing.slot.reasoningIdx !== null) {
                flushOpenReasoning(closing.invocationId);
              }
              activeSubAgents.delete(invocationId!);
              markSubAgentRunFinished(
                contentParts,
                closing.runId,
                payload.status
              );
            }
            // Pick the next active invocation id so subsequent reasoning /
            // tool parts default to a still-open sibling when present.
            activeInvocationId = activeSubAgents.size
              ? (activeSubAgents.keys().next().value ?? null)
              : null;
            yield buildStreamResult(contentParts);
            continue;
          }

          const partType = mapChunkType(chunk.type);

          if (chunk.type === "parse") {
            flushOpenReasoning(chunk.invocation_id);
            if (chunk.content.trim()) {
              const executionCodePart = buildExecutionCodePart(chunk);
              const executionMeta = resolveSubAgent(chunk.invocation_id);
              if (executionMeta) {
                executionCodePart.metadata = subAgentMetadataFor(executionMeta);
              }
              contentParts.push(executionCodePart);
            }
            yield buildStreamResult(contentParts);
          } else if (partType === "reasoning") {
            // Update the streaming reasoning part in-place. Carry the
            // current sub-agent's metadata through to ``groupBy`` so the
            // part clusters inside the matching ``group-subagent-*`` card.
            //
            // Each parallel invocation owns a stable slot index in
            // ``contentParts``: the first reasoning chunk pushes a fresh
            // reasoning part at a new index; later chunks append to that
            // same part. This keeps per-invocation reasoning parts
            // contiguous in the parts array, so assistant-ui's
            // GroupedParts yields a single card per invocation even when
            // chunks interleave across multiple parallel sub-agents.
            // Use ``resolveSubAgent`` so that even when an SSE chunk
            // carries its own ``invocation_id`` (interleaved parallel
            // stream) it is routed to the correct run immediately.
            const top = resolveSubAgent(chunk.invocation_id);
            if (top) {
              if (top.slot.reasoningIdx === null) {
                if (!chunk.content.trim()) {
                  top.slot.pendingWhitespace += chunk.content;
                  continue;
                }
                const part = makeReasoningPart(
                  top.slot.pendingStepLabel +
                    top.slot.pendingWhitespace +
                    chunk.content,
                  true,
                  subAgentMetadataFor(top)
                );
                contentParts.push(part);
                top.slot.reasoningIdx = contentParts.length - 1;
                top.slot.pendingStepLabel = "";
                top.slot.pendingWhitespace = "";
              } else {
                contentParts[top.slot.reasoningIdx].text += chunk.content;
              }
              finalAnswers.recordReasoning(
                chunk,
                contentParts[top.slot.reasoningIdx!]
              );
              yield buildStreamResult(contentParts);
            } else {
              parentReasoning.append(chunk.content);
              finalAnswers.recordReasoning(
                chunk,
                [...contentParts]
                  .reverse()
                  .find(
                    (part) =>
                      part.type === "reasoning" && !part.metadata?.subagentId
                  )
              );
              yield buildStreamResult(contentParts);
            }
          } else if (partType === "tool-call") {
            // Commit parent reasoning before exposing the tool call so the
            // current streaming snapshot keeps both parts visible.
            flushOpenReasoning(chunk.invocation_id);
            // Resolve the chunk's invocation so the tool-call part is
            // attributed to the right parallel sub-agent. Sub-agent
            // reasoning parts are kept open across tool-calls (see
            // ``flushOpenReasoning``), so the merged view stays
            // contiguous and the GroupedParts coalescer keeps each
            // invocation in a single card.
            const toolMeta = resolveSubAgent(chunk.invocation_id);

            if (
              chunk.type === "tool-call" ||
              chunk.type === "tool" ||
              chunk.type === "parse"
            ) {
              toolCallCount++;
              const toolCallPart = buildToolCallPart(chunk);
              if (toolMeta) {
                toolCallPart.metadata = subAgentMetadataFor(toolMeta);
              }
              appendToolCallPart(contentParts, toolCallPart);
            }
            yield buildStreamResult(contentParts);
          } else if (partType === "text") {
            // Non-reasoning chunk. As with tool-call, attribute the part
            // to the chunk's invocation (when present) and keep any open
            // sub-agent reasoning part running so the merged view stays
            // contiguous.
            const textMeta = resolveSubAgent(chunk.invocation_id);
            const error =
              chunk.type === "error"
                ? describeConversationRunError(chunk)
                : undefined;
            const textPart: any = {
              type: "text",
              text: error?.text ?? chunk.content,
              ...(error?.reference && { errorReference: error.reference }),
              ...((chunk.type === "warning" ||
                chunk.type === "max_steps_reached") && {
                isWarning: true,
              }),
              ...(chunk.type === "error" && {
                isError: true,
                invocation_id: chunk.invocation_id,
              }),
            };
            if (textMeta) {
              textPart.metadata = subAgentMetadataFor(textMeta);
            }
            contentParts.push(textPart);
            yield buildStreamResult(contentParts);
          } else if (partType === "source") {
            // search_content chunk: accumulate for global display and attach to
            // the most recent tool call so the ToolFallback UI can render them.
            try {
              const searchResults = JSON.parse(chunk.content);
              const results = Array.isArray(searchResults)
                ? searchResults
                : [searchResults];
              for (const result of results) {
                const url = result.url || "";
                const filename = result.filename || "";
                const citeIndex = result.cite_index ?? result.citeIndex ?? 0;
                const imageMetadata = parseImageMetadata(result.text);
                const resolvedUrl = imageMetadata?.image_url || url;
                const knowledgeAttributes =
                  getKnowledgeSourceAttributes(result);
                const text =
                  imageMetadata || knowledgeImageRequest(knowledgeAttributes)
                    ? ""
                    : result.text;
                const isImage =
                  result.score_details?.chunk_type === "image" ||
                  Boolean(
                    imageMetadata || knowledgeImageRequest(knowledgeAttributes)
                  );
                const retrievalHighlightTerms = getRetrievalHighlightTerms(
                  result.score_details
                );
                const title =
                  result.title ||
                  filename ||
                  imageMetadata?.source_file ||
                  resolvedUrl;
                if (url || filename || title) {
                  searchSourcesAccumulator.push({
                    citeIndex,
                    url: resolvedUrl,
                    title,
                    text,
                    sourceType: result.source_type,
                    searchType: result.search_type,
                    publishedDate: result.published_date,
                    toolSign: result.tool_sign,
                    filename,
                    sourceFile:
                      result.source_file || imageMetadata?.source_file,
                    downloadUrl: result.download_url,
                    objectName: result.object_name,
                    isImage,
                    imageKey: result.image_key,
                    retrievalHighlightTerms,
                    ...knowledgeAttributes,
                    ...getSourceAttributes(
                      result.search_type,
                      result.score_details
                    ),
                  });
                }
                attachSearchContentToTool(
                  contentParts,
                  {
                    url: resolvedUrl,
                    title,
                    text,
                    sourceType: result.source_type,
                    publishedDate: result.published_date,
                    filename,
                    sourceFile:
                      result.source_file || imageMetadata?.source_file,
                    downloadUrl: result.download_url,
                    objectName: result.object_name,
                    citeIndex,
                    toolSign: result.tool_sign,
                    isImage,
                    imageKey: result.image_key,
                    retrievalHighlightTerms,
                    ...knowledgeAttributes,
                    ...getSourceAttributes(
                      result.search_type,
                      result.score_details
                    ),
                  },
                  chunk.tool_call_id
                );
              }
            } catch (e) {
              log.warn("[ChatModelAdapter] Failed to parse search_content:", e);
            }
            // Do NOT yield source parts inline — they are emitted globally after
            // final_answer below.
          }
        }
      }

      // Process any remaining buffered line
      if (buffer.trim()) {
        const chunk = parseSseChunk(buffer);
        if (chunk?.type === "status") updateResumeStatus(chunk);
        if (chunk?.type === "turn_metrics")
          turnMetrics = parseTurnMetricsEvent(chunk.content);
        if (chunk?.type === "token_count") {
          storedTiming = buildTimingFromTokenCount(chunk, streamTokenCounts);
        }
        if (
          chunk &&
          chunk.type !== "status" &&
          chunk.type !== "turn_metrics" &&
          !consumeCreationEvent(chunk)
        ) {
          if (!isHumanInteractionEvent(chunk)) {
            if (chunk.type === "final_answer") {
              chunk.content = unwrapFinalAnswer(chunk.content);
            }
            if (isNl2Skill) custom?.onNl2SkillEvent?.(chunk);
            if (chunk.type === "step_count") {
              finalAnswers.recordStep(chunk);
              flushOpenReasoning(chunk.invocation_id);
              const top = resolveSubAgent(chunk.invocation_id);
              if (top) {
                top.slot.reasoningIdx = null;
                top.slot.stepLabel = chunk.content;
                top.slot.pendingStepLabel = chunk.content;
                top.slot.pendingWhitespace = "";
              } else {
                parentReasoning.queueStepLabel(chunk.content);
              }
              yield buildStreamResult(contentParts);
            }
          }
          if (chunk.type === "workbench_config_resolved") {
            notifyWorkbenchConfigResolved(
              chunk.content,
              custom?.onWorkbenchConfigVersion
            );
          } else if (isHumanInteractionEvent(chunk)) {
            flushOpenReasoning();
            if (
              appendClarificationPart(
                contentParts,
                chunk.content,
                chunk.unit_index,
                undefined,
                undefined,
                reviewPlans.get(chunk.invocation_id ?? "root")
              )
            ) {
              yield buildStreamResult(contentParts);
            }
          } else if (
            chunk.type === "final_answer" &&
            isClarificationFallback(contentParts, chunk.content)
          ) {
            flushOpenReasoning();
            completeVerificationPanel();
          } else if (chunk.type === "history_summary") {
            flushOpenReasoning();
            if (updateHistorySummary(chunk.content)) {
              yield buildStreamResult(contentParts);
            }
          } else if (chunk.type === "knowledge_scope_resolved") {
            notifyKnowledgeScopeResolved(
              chunk.content as unknown,
              custom?.onKnowledgeScopeResolved
            );
          } else if (
            isNl2Skill &&
            (chunk.type === "skill_body" || chunk.type === "file_content")
          ) {
            flushOpenReasoning();
            upsertNl2SkillFile(chunk);
            yield buildStreamResult(contentParts);
          } else if (isNl2Skill && chunk.type === "summary") {
            flushOpenReasoning();
            appendNl2SkillSummary(chunk.content);
            yield buildStreamResult(contentParts);
          } else if (isNl2Skill && chunk.type === "done") {
            flushOpenReasoning();
            finishNl2SkillFiles();
            yield buildStreamResult(contentParts);
          } else if (chunk.type === "plan") {
            const plan = parsePlan(chunk.content);
            const reviewPlan = parseReviewPlan(chunk.content);
            if (reviewPlan)
              reviewPlans.set(chunk.invocation_id ?? "root", reviewPlan);
            if (plan && planStore.isCurrent(planGeneration))
              planStore.set(plan);
          } else if (chunk.type === "plan_step_update") {
            const update = parsePlanStepUpdate(chunk.content);
            if (update && planStore.isCurrent(planGeneration))
              planStore.updateStep(update.stepId, update.status);
          } else if (chunk.type === "aidp_trace_graph") {
            appendTrace(chunk);
            yield buildStreamResult(contentParts);
          } else if (chunk.type === "sandbox_execution") {
            if (attachSandboxExecution(contentParts, chunk)) {
              yield buildStreamResult(contentParts);
            }
          } else if (chunk.type === "memory_search") {
            if (updateMemoryStatus(chunk)) yield buildStreamResult(contentParts);
          } else if (chunk.type === "execution_logs") {
            attachExecutionLogsToTool(contentParts, chunk);
            completeTrailingToolCalls(contentParts);
            yield buildStreamResult(contentParts);
          } else if (chunk.type === "nl2a") {
            if (acceptNl2aBoundary(chunk)) {
              yield buildStreamResult(contentParts);
            }
          } else if (chunk.type === "nl2a_state") {
            deliverNl2AgentState(chunk);
            if (isNl2Agent) {
              yield buildStreamResult(contentParts);
            }
          } else if (chunk.type === "automation_confirmation") {
            publishAutomationConfirmation(chunk.content);
          } else if (chunk.type === "automation_proposal") {
            const proposal = parseAutomationProposal(chunk.content);
            if (proposal) {
              parentReasoning.close();
              contentParts.push({
                type: "data",
                name: "automation-proposal",
                data: proposal,
              });
              yield buildStreamResult(contentParts);
            }
          } else if (chunk.type === "files" || chunk.type === "skill_files") {
            contentParts.push(mergeFileAttachments(chunk.content));
            yield buildStreamResult(contentParts);
          } else if (chunk.type === "picture_web") {
            try {
              const parsed = JSON.parse(chunk.content);
              const imageUrls: string[] = Array.isArray(parsed?.images_url)
                ? parsed.images_url
                : [];
              appendSearchImages(imageUrls);
              appendKnowledgeImages(parsed);
            } catch (e) {
              log.warn("[ChatModelAdapter] Failed to parse picture_web:", e);
            }
          } else if (chunk.type === "verification") {
            const parsed = parseVerification(chunk);
            if (parsed) {
              parentReasoning.close();
              if (updateVerificationPanel(parsed)) {
                yield buildStreamResult(contentParts);
              }
            }
          } else if (chunk.type === "step_count" && isNl2Skill) {
            // The buffered SSE tail follows the live NL2Skill rule too.
          } else {
            if (chunk.type === "final_answer") {
              const top = resolveSubAgent(chunk.invocation_id);
              if (chunk.reclassify_step) {
                if (top) top.slot.reasoningIdx = null;
                else parentReasoning.detach();
              }
              finalAnswers.apply(
                chunk,
                top ? subAgentMetadataFor(top) : undefined
              );
              flushOpenReasoning(chunk.invocation_id);
              if (!chunk.invocation_id && chunk.answer_phase !== "delta")
                completeVerificationPanel();
              yield buildStreamResult(contentParts);
            } else if (chunk.type === "max_steps_reached") {
              flushOpenReasoning(chunk.invocation_id);
              if (!chunk.invocation_id) completeVerificationPanel();
            } else if (chunk.type === "warning") {
              flushOpenReasoning();
            }
            const partType =
              chunk.type === "final_answer" ? null : mapChunkType(chunk.type);
            if (chunk.type === "parse") {
              flushOpenReasoning(chunk.invocation_id);
              if (chunk.content.trim()) {
                const executionCodePart = buildExecutionCodePart(chunk);
                const executionMeta = resolveSubAgent(chunk.invocation_id);
                if (executionMeta) {
                  executionCodePart.metadata =
                    subAgentMetadataFor(executionMeta);
                }
                contentParts.push(executionCodePart);
              }
              yield buildStreamResult(contentParts);
            } else if (partType === "reasoning") {
              const top = resolveSubAgent(chunk.invocation_id);
              if (top) {
                if (top.slot.reasoningIdx === null) {
                  if (!chunk.content.trim()) {
                    top.slot.pendingWhitespace += chunk.content;
                  } else {
                    const part = makeReasoningPart(
                      top.slot.pendingStepLabel +
                        top.slot.pendingWhitespace +
                        chunk.content,
                      true,
                      subAgentMetadataFor(top)
                    );
                    contentParts.push(part);
                    top.slot.reasoningIdx = contentParts.length - 1;
                    top.slot.pendingStepLabel = "";
                    top.slot.pendingWhitespace = "";
                  }
                } else {
                  contentParts[top.slot.reasoningIdx].text += chunk.content;
                }
                if (top.slot.reasoningIdx !== null) {
                  finalAnswers.recordReasoning(
                    chunk,
                    contentParts[top.slot.reasoningIdx]
                  );
                  yield buildStreamResult(contentParts);
                }
              } else {
                parentReasoning.append(chunk.content);
                finalAnswers.recordReasoning(
                  chunk,
                  [...contentParts]
                    .reverse()
                    .find(
                      (part) =>
                        part.type === "reasoning" && !part.metadata?.subagentId
                    )
                );
                yield buildStreamResult(contentParts);
              }
            } else if (partType === "tool-call") {
              // Commit parent reasoning before exposing the tool call so the
              // final buffered SSE chunk follows the same streaming behavior.
              flushOpenReasoning(chunk.invocation_id);
              if (
                chunk.type === "tool-call" ||
                chunk.type === "tool" ||
                chunk.type === "parse"
              ) {
                toolCallCount++;
                const toolCallPart = buildToolCallPart(chunk);
                const toolMeta = resolveSubAgent(chunk.invocation_id);
                if (toolMeta)
                  toolCallPart.metadata = {
                    subagentId: toolMeta.agentId,
                    runId: toolMeta.runId,
                    agentName: toolMeta.agentName,
                    depth: toolMeta.depth,
                    task: toolMeta.task,
                    isRunning: toolMeta.isRunning,
                  };
                appendToolCallPart(contentParts, toolCallPart);
              }
              yield buildStreamResult(contentParts);
            } else if (partType === "text") {
              const error =
                chunk.type === "error"
                  ? describeConversationRunError(chunk)
                  : undefined;
              const textPart: any = {
                type: "text",
                text: error?.text ?? chunk.content,
                ...(error?.reference && { errorReference: error.reference }),
                ...((chunk.type === "warning" ||
                  chunk.type === "max_steps_reached") && {
                  isWarning: true,
                }),
                ...(chunk.type === "error" && {
                  isError: true,
                  invocation_id: chunk.invocation_id,
                }),
              };
              const textMeta = resolveSubAgent(chunk.invocation_id);
              if (textMeta)
                textPart.metadata = {
                  subagentId: textMeta.agentId,
                  runId: textMeta.runId,
                  agentName: textMeta.agentName,
                  depth: textMeta.depth,
                  task: textMeta.task,
                  isRunning: textMeta.isRunning,
                };
              contentParts.push(textPart);
              yield buildStreamResult(contentParts);
            } else if (partType === "source") {
              try {
                const searchResults = JSON.parse(chunk.content);
                const results = Array.isArray(searchResults)
                  ? searchResults
                  : [searchResults];
                for (const result of results) {
                  const url = result.url || "";
                  const filename = result.filename || "";
                  const citeIndex = result.cite_index ?? result.citeIndex ?? 0;
                  const imageMetadata = parseImageMetadata(result.text);
                  const resolvedUrl = imageMetadata?.image_url || url;
                  const knowledgeAttributes =
                    getKnowledgeSourceAttributes(result);
                  const text =
                    imageMetadata || knowledgeImageRequest(knowledgeAttributes)
                      ? ""
                      : result.text;
                  const isImage =
                    result.score_details?.chunk_type === "image" ||
                    Boolean(
                      imageMetadata ||
                      knowledgeImageRequest(knowledgeAttributes)
                    );
                  const retrievalHighlightTerms = getRetrievalHighlightTerms(
                    result.score_details
                  );
                  const title =
                    result.title ||
                    filename ||
                    imageMetadata?.source_file ||
                    resolvedUrl;
                  if (url || filename || title) {
                    searchSourcesAccumulator.push({
                      citeIndex,
                      url: resolvedUrl,
                      title,
                      text,
                      sourceType: result.source_type,
                      searchType: result.search_type,
                      publishedDate: result.published_date,
                      toolSign: result.tool_sign,
                      filename,
                      sourceFile:
                        result.source_file || imageMetadata?.source_file,
                      downloadUrl: result.download_url,
                      objectName: result.object_name,
                      isImage,
                      imageKey: result.image_key,
                      retrievalHighlightTerms,
                      ...knowledgeAttributes,
                      ...getSourceAttributes(
                        result.search_type,
                        result.score_details
                      ),
                    });
                  }
                  attachSearchContentToTool(
                    contentParts,
                    {
                      url: resolvedUrl,
                      title,
                      text,
                      sourceType: result.source_type,
                      publishedDate: result.published_date,
                      filename,
                      sourceFile:
                        result.source_file || imageMetadata?.source_file,
                      downloadUrl: result.download_url,
                      objectName: result.object_name,
                      citeIndex,
                      toolSign: result.tool_sign,
                      isImage,
                      imageKey: result.image_key,
                      retrievalHighlightTerms,
                      ...knowledgeAttributes,
                      ...getSourceAttributes(
                        result.search_type,
                        result.score_details
                      ),
                    },
                    chunk.tool_call_id
                  );
                }
              } catch (e) {
                log.warn(
                  "[ChatModelAdapter] Failed to parse search_content:",
                  e
                );
              }
            }
          }
        }
      }

      // Finalize any remaining reasoning content at the end
      flushAllOpenReasoning();
      finishNl2SkillFiles();
      // Defensive: mark any still-open sub-agent instances as no longer
      // running. The streaming adapter expects balanced starts/ends; if
      // upstream failed mid-flight we surface the partial output instead of
      // leaving dangling groups.
      for (const open of activeSubAgents.values()) {
        open.isRunning = false;
        markSubAgentRunFinished(contentParts, open.runId);
      }
      activeSubAgents.clear();
      activeInvocationId = null;

      // SEARCH_CONTENT and PICTURE_WEB can reach the browser in either order.
      // Resolve them only after the stream is complete, using the markers that
      // actually survived into the final answer as the authoritative keys.
      const answerTexts = contentParts.flatMap((part) =>
        part?.type === "text" && typeof part.text === "string"
          ? [part.text]
          : []
      );
      const answerImageKeys = extractSearchImageKeys(answerTexts);
      const imageMetadata = searchSourcesAccumulator.filter(
        (source) => source.isImage
      );
      const matchedImageSources = new Set<SearchSource>();
      for (const [index, image] of searchImagesAccumulator.entries()) {
        const metadata = imageMetadata.find((source) => {
          if (knowledgeImageRequest(image))
            return (
              knowledgeReferenceKey(source) === knowledgeReferenceKey(image) &&
              source.citeIndex === image.citeIndex &&
              source.toolSign === image.toolSign
            );
          if (!source.url || matchedImageSources.has(source)) return false;
          const relativeUrl = source.url.replace(/^\/+/, "");
          return image.url.endsWith(relativeUrl);
        });
        if (metadata) matchedImageSources.add(metadata);
        const imageKey =
          metadata?.imageKey ||
          (metadata?.toolSign && metadata.citeIndex !== undefined
            ? `${metadata.toolSign}${metadata.citeIndex}`
            : undefined) ||
          answerImageKeys[index] ||
          image.imageKey;
        searchImagesAccumulator[index] = {
          ...image,
          ...metadata,
          url: image.url,
          title: metadata?.title || image.title,
          text: metadata?.text || image.text,
          sourceType: knowledgeImageRequest(image) ? "file" : "url",
          isImage: true,
          imageKey,
        };
      }

      const imageMap = new Map<string, SearchSource>();
      for (const image of searchImagesAccumulator) {
        if (image.imageKey) imageMap.set(image.imageKey, image);
      }
      if (imageMap.size > 0) searchImagesRegistry.set(messageId, imageMap);

      searchSourcesRegistry.set(messageId, [
        ...searchSourcesAccumulator.filter((source) => !source.isImage),
        ...searchImagesAccumulator,
      ]);

      // Web search tools return verified images through PICTURE_WEB, but the
      // model does not always include image markdown in its answer. Render
      // those otherwise-unreferenced images after the answer, outside the
      // grouped source block. AIDP markers and explicit markdown images keep
      // their original inline position and are not duplicated here.
      contentParts.push(
        ...buildSearchThumbnailParts(searchImagesAccumulator, answerTexts)
      );

      // Emit one contiguous source block after the answer and image cards.
      // Also register it so MarkdownText can resolve citation markers.
      if (searchSourcesAccumulator.length > 0) {
        for (const source of searchSourcesAccumulator) {
          if (source.isImage) continue;
          contentParts.push({
            type: "source",
            sourceType: source.sourceType === "file" ? "document" : "url",
            url: source.url,
            title: source.title,
            text: source.text,
            filename: source.filename,
            downloadUrl: source.downloadUrl,
            objectName: source.objectName,
            citeIndex: source.citeIndex,
            toolSign: source.toolSign,
            retrievalHighlightTerms: source.retrievalHighlightTerms,
            searchType: source.searchType,
            sourceMetadata: source.sourceMetadata,
            sourceReference: source.sourceReference,
            fileRef: source.fileRef,
            imageRef: source.imageRef,
            legacyImageRef: source.legacyImageRef,
            sourceLocation: source.sourceLocation,
            publishedDate: source.publishedDate,
            messageId, // used by thread.tsx / MarkdownText to look up from registry
          });
        }
      }

      for (const image of searchImagesAccumulator) {
        contentParts.push({
          type: "source",
          sourceType: "url",
          url: image.url,
          title: image.title,
          text: image.text,
          citeIndex: image.citeIndex,
          toolSign: image.toolSign,
          isImage: true,
          imageKey: image.imageKey,
          searchType: image.searchType,
          sourceMetadata: image.sourceMetadata,
          sourceReference: image.sourceReference,
          fileRef: image.fileRef,
          imageRef: image.imageRef,
          legacyImageRef: image.legacyImageRef,
          sourceLocation: image.sourceLocation,
          messageId,
        });
      }

      if (isResume && (replayUnavailable || !terminalOutcome)) {
        const saved = await loadPersistedReplay();
        if (abortSignal.aborted) return;
        if (saved?.state === "terminal") {
          yield saved.result;
          return;
        }
        if (saved?.state === "active" || custom?.resumePreviouslyActive) {
          yield awaitingReplay(buildStreamResult(contentParts));
          return;
        }
      }
      const finalResult = buildStreamResult(contentParts, true);
      const timingResult =
        storedTiming ??
        buildTimingResult(streamStartTime, firstTokenTime, toolCallCount);
      yield {
        ...finalResult,
        messageId,
        metadata: {
          ...finalResult.metadata,
          ...timingResult.metadata,
        },
      } as any;
    } finally {
      if (
        structuredNl2AgentInput?.subtype === "prompt_generation" &&
        !promptCardResultDelivered
      )
        custom?.onNl2AgentCardResult?.(null);
      cleanupAbortHandler();
      if (userAborted && admission && backendRunId === null) await finishStop();
      if (isNl2Skill) {
        custom?.onNl2SkillEvent?.({
          type: "stream_closed",
          content: "",
        });
      }
      // Cleanup must not replace an already reported transport failure.
      await reader.cancel().catch(() => undefined);
      reader.releaseLock();
    }
  },
};

/**
 * Build timing metadata for ChatModelRunResult.
 */
function buildTimingResult(
  streamStartTime: number,
  firstTokenTime: number | undefined,
  toolCallCount: number,
  tokenCount: number = 0,
  duration: number = 0
) {
  const totalStreamTime =
    duration > 0 ? duration * 1000 : Date.now() - streamStartTime;

  return {
    metadata: {
      timing: {
        streamStartTime,
        firstTokenTime,
        totalStreamTime,
        tokenCount,
        tokensPerSecond:
          duration > 0 && tokenCount > 0 ? tokenCount / duration : undefined,
        totalChunks: 1,
        toolCallCount,
      },
    },
  };
}
