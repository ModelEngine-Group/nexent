// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { attachSandboxExecution } from "@/lib/sandboxExecution";
import { parseReviewPlan } from "@/lib/planning";
import type { ReviewPlan } from "@/types/planning";
import {
  collectTrace,
  type RetrievalTrace,
} from "@/ext_components/aidp/pages/knowledge-graph/utils/traceGraph";
import {
  formatNl2AgentActionSummary,
  isCoverageRefreshAction,
} from "../ui/nl2agent-action-summary";
import { outputStatus } from "@/lib/nexentOutputStatus";
import type { NexentOutputStatus } from "@/types/nexentOutput";

import { getCreatorMode } from "@/lib/creatorConversation";
import { recordNl2AgentState } from "./nl2agent-state-history";
import type { Nl2AgentStateEvent } from "./remote-chat-model-adapter";
import { describeConversationRunError } from "@/lib/conversationRunError";
import { formatStepLimitWarning } from "@/lib/stepLimitWarning";
import {
  hasRootExecutionError,
  messageExecutionStatus,
} from "@/lib/messageExecutionState";
import type { FC, MutableRefObject, PropsWithChildren } from "react";
import { useMemo } from "react";
import { getFileExtension } from "@/lib/officePreview";
import { getSourceAttributes } from "@/lib/source";
import {
  getKnowledgeSourceAttributes,
  knowledgeImageRequest,
  knowledgeReferenceKey,
  parseKnowledgePictures,
} from "@/lib/knowledgeReference";
import {
  ExportedMessageRepository,
  RuntimeAdapterProvider,
  useAui,
} from "@assistant-ui/react";
import type {
  CompleteAttachment,
  ExportedMessageRepositoryItem,
  GenericThreadHistoryAdapter,
  MessageFormatAdapter,
  RemoteThreadListAdapter,
  ThreadHistoryAdapter,
} from "@assistant-ui/react";

import {
  CONVERSATION_HISTORY_TURN_LIMIT,
  CONVERSATION_PAGE_SIZE,
  conversationService,
} from "@/services/conversationService";
import type {
  ConversationDetailReader,
  ConversationListPage,
  WorkbenchPins,
} from "@/types/conversation";
import { getConversationDateBoundaries } from "@/lib/conversationViewport";
import { toMessageCreatedAt } from "@/lib/messageDate";
import { buildHistoricalMessageTiming } from "@/lib/messageTiming";
import { parseTurnMetrics } from "@/lib/turnMetrics";
import {
  appendClarificationPart,
  parseClarificationResponse,
  isClarificationFallback,
} from "@/lib/clarification";
import { stripAnsiControlSequences } from "@/lib/ansi";
import { createFinalAnswerProjection } from "@/lib/finalAnswerProjection";
import { createReasoningAccumulator } from "@/lib/reasoningAccumulator";
import { unwrapFinalAnswer } from "@/lib/finalAnswerEnvelope";

import { storageService } from "@/services/storageService";
import { parseAutomationProposal } from "@/features/agentAutomation/parseProposal";
import type { ConversationListItem } from "@/types/conversation";
import type { ApiConversationDetail, ApiMessage } from "@/types/conversation";
import { collapseRefreshUserMessages } from "./history-branching";
import log from "@/lib/logger";
import { createAssistantStream } from "assistant-stream";
import type { AttachmentType } from "../utils/attachment-type";
import { fromMessageAnnotationWireItems } from "../utils/message-annotations";
import {
  attachExecutionLogsToTool,
  markSubAgentRunFinished,
  collapseSubAgentParts,
  attachSearchContentToTool,
  buildExecutionCodePart,
  buildSearchThumbnailParts,
  buildToolCallPart,
  conversationSourcesRegistry,
  extractSearchImageKeys,
  searchImagesRegistry,
  isReasoningChunkType,
  skillFileUploadsRegistry,
  parseStepTokenCount,
  parsePlan,
  parsePlanStepUpdate,
  parseNl2aMessage,
  parseNl2AgentState,
  planRegistry,
  type PlanData,
  type SearchSource,
  type StepTokenCount,
  type Nl2AgentCardAction,
} from "./remote-chat-model-adapter";

type RemoteThreadInitializeResponse = Awaited<
  ReturnType<RemoteThreadListAdapter["initialize"]>
>;
type RemoteThreadListResponse = Awaited<
  ReturnType<RemoteThreadListAdapter["list"]>
>;
type RemoteThreadMetadata = Awaited<
  ReturnType<RemoteThreadListAdapter["fetch"]>
>;

const historicalPlanCache = new Map<string, PlanData | null>();
const historicalPlanBindings = new WeakMap<
  typeof planRegistry,
  { localThreadId: string; conversationId?: string }
>();
type HistoricalChatMode = "planning" | "execution";

let activeHistoricalConversationId: string | undefined;
let activeHistoricalPlanStore = planRegistry;
let activeHistoricalChatModeConversationId: string | undefined;
let historicalChatModeListener:
  | ((mode: HistoricalChatMode) => void)
  | undefined;
const historicalChatModeCache = new Map<string, HistoricalChatMode>();

export const restoreHistoricalPlan = (
  conversationId?: string,
  store = planRegistry,
  localThreadId?: string
): void => {
  const previous = historicalPlanBindings.get(store);
  const bindsServerId =
    localThreadId !== undefined &&
    previous?.localThreadId === localThreadId &&
    (previous.conversationId === undefined ||
      previous.conversationId === localThreadId ||
      previous.conversationId.startsWith("agent-draft:") ||
      previous.conversationId.startsWith("workbench-draft:")) &&
    conversationId !== undefined;
  if (localThreadId !== undefined)
    historicalPlanBindings.set(store, { localThreadId, conversationId });
  activeHistoricalConversationId = conversationId;
  activeHistoricalPlanStore = store;
  // A draft's server ID names the same live stream, rather than a history switch.
  if (bindsServerId) return;
  store.activate();
  if (!conversationId) {
    store.set(null);
    return;
  }
  store.set(historicalPlanCache.get(conversationId) ?? null);
};

export const setHistoricalChatModeListener = (
  listener: ((mode: HistoricalChatMode) => void) | undefined
): void => {
  historicalChatModeListener = listener;
};

export const restoreHistoricalChatMode = (conversationId?: string): void => {
  activeHistoricalChatModeConversationId = conversationId;
  historicalChatModeListener?.(
    conversationId
      ? (historicalChatModeCache.get(conversationId) ?? "execution")
      : "execution"
  );
};

export const cacheHistoricalChatMode = (
  conversationId: string,
  chatMode: HistoricalChatMode | undefined
): void => {
  const mode = chatMode ?? "execution";
  historicalChatModeCache.set(conversationId, mode);
  if (activeHistoricalChatModeConversationId === conversationId) {
    historicalChatModeListener?.(mode);
  }
};

const toAttachmentType = (rawType: string): AttachmentType => {
  const normalizedType = rawType.toLowerCase();
  if (normalizedType === "image" || normalizedType.startsWith("image/")) {
    return "image";
  }
  if (
    normalizedType === "document" ||
    normalizedType.startsWith("text/") ||
    normalizedType.includes("pdf") ||
    normalizedType.includes("word") ||
    normalizedType.includes("spreadsheet") ||
    normalizedType.includes("presentation") ||
    normalizedType.includes("json")
  ) {
    return "document";
  }
  return "file";
};

// History stores the original file name, but not its response Content-Type.
const documentMediaTypes = new Map([
  ["pdf", "application/pdf"],
  ["doc", "application/msword"],
  [
    "docx",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ],
  ["xls", "application/vnd.ms-excel"],
  ["xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
  ["ppt", "application/vnd.ms-powerpoint"],
  [
    "pptx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  ],
  ["txt", "text/plain"],
  ["md", "text/markdown"],
  ["csv", "text/csv"],
  ["json", "application/json"],
]);

const parseImageMetadata = (value: unknown) => {
  if (typeof value !== "string") return null;

  try {
    const metadata = JSON.parse(value) as {
      source_file?: string;
      image_url?: string;
    };
    return typeof metadata.image_url === "string" ? metadata : null;
  } catch {
    return null;
  }
};

const getRetrievalHighlightTerms = (scoreDetails: unknown): string[] => {
  if (!scoreDetails || typeof scoreDetails !== "object") return [];
  const terms = (scoreDetails as { retrieval_highlight_terms?: unknown })
    .retrieval_highlight_terms;
  return Array.isArray(terms)
    ? terms.filter((term): term is string => typeof term === "string")
    : [];
};

const toToolSearchItem = (value: unknown) => {
  if (typeof value !== "object" || value === null) return null;

  const item = value as Record<string, unknown>;
  const url = typeof item.url === "string" ? item.url : "";
  const filename = typeof item.filename === "string" ? item.filename : "";
  const sourceFile =
    typeof item.source_file === "string" ? item.source_file : "";
  const imageMetadata = parseImageMetadata(item.text);
  const knowledgeAttributes = getKnowledgeSourceAttributes(item);
  const resolvedUrl = imageMetadata?.image_url || url;
  const title =
    (typeof item.title === "string" && item.title) ||
    filename ||
    sourceFile ||
    imageMetadata?.source_file ||
    resolvedUrl;
  const citeIndex =
    typeof item.cite_index === "number"
      ? item.cite_index
      : typeof item.citeIndex === "number"
        ? item.citeIndex
        : undefined;
  const toolSign =
    typeof item.tool_sign === "string" ? item.tool_sign : undefined;

  return resolvedUrl || sourceFile || filename || title
    ? {
        url: resolvedUrl,
        title,
        text:
          imageMetadata || knowledgeImageRequest(knowledgeAttributes)
            ? undefined
            : typeof item.text === "string"
              ? item.text
              : undefined,
        sourceType:
          typeof item.source_type === "string" ? item.source_type : undefined,
        filename: filename || undefined,
        publishedDate:
          typeof item.published_date === "string"
            ? item.published_date
            : undefined,
        downloadUrl:
          typeof item.download_url === "string" ? item.download_url : undefined,
        sourceFile: sourceFile || imageMetadata?.source_file || undefined,
        objectName:
          typeof item.object_name === "string" ? item.object_name : undefined,
        citeIndex,
        toolSign,
        isImage: Boolean(
          imageMetadata || knowledgeImageRequest(knowledgeAttributes)
        ),
        retrievalHighlightTerms: getRetrievalHighlightTerms(item.score_details),
        ...getSourceAttributes(item.search_type, item.score_details),
        ...knowledgeAttributes,
      }
    : null;
};

const parseSearchPlaceholderUnitId = (content: string): string | null => {
  try {
    const value = JSON.parse(content) as { unit_id?: unknown };
    return value.unit_id === undefined || value.unit_id === null
      ? null
      : String(value.unit_id);
  } catch {
    return null;
  }
};

const parseSearchImageUrls = (content: string): string[] => {
  try {
    const value = JSON.parse(content) as { images_url?: unknown };
    return Array.isArray(value.images_url)
      ? value.images_url.filter(
          (imageUrl): imageUrl is string =>
            typeof imageUrl === "string" && imageUrl.length > 0
        )
      : [];
  } catch {
    return [];
  }
};

type HistoryMessage = Parameters<
  typeof ExportedMessageRepository.fromArray
>[0][number];

type BranchableHistoryMessage = Parameters<
  typeof ExportedMessageRepository.fromBranchableArray
>[0][number];

// Resolve links again when an older page brings a missing source into scope.
export function restoreEditedBranches(
  entries: ExportedMessageRepository["messages"]
): ExportedMessageRepository["messages"] {
  const parents = new Map<string, string | null>();
  return entries.map((entry) => {
    const { message } = entry;
    if (message.role !== "user") return entry;
    const source = message.metadata.custom.editedFromMessageId;
    const parent =
      typeof source === "number" ? parents.get(String(source)) : undefined;
    const parentId = parent === undefined ? entry.parentId : parent;
    parents.set(message.id, parentId);
    return parentId === entry.parentId ? entry : { ...entry, parentId };
  });
}

const buildBranchableHistory = (
  messages: HistoryMessage[],
  positions?: ReadonlyMap<string, number>
): BranchableHistoryMessage[] => {
  const branchableMessages: BranchableHistoryMessage[] = [];
  let visibleHeadId: string | null = null;

  for (let groupStart = 0; groupStart < messages.length; ) {
    const role = messages[groupStart].role;
    let groupEnd = groupStart + 1;
    while (
      groupEnd < messages.length &&
      messages[groupEnd].role === role &&
      positions?.get(messages[groupEnd].id ?? "") ===
        positions?.get(messages[groupStart].id ?? "")
    ) {
      groupEnd++;
    }

    const group = messages.slice(groupStart, groupEnd);
    const parentId = visibleHeadId;

    for (const message of group) {
      branchableMessages.push({ message, parentId });
    }

    visibleHeadId = group.at(-1)?.id ?? visibleHeadId;
    groupStart = groupEnd;
  }

  return branchableMessages;
};

const restoreAttachments = (
  message: ApiMessage,
  messageId: string
): CompleteAttachment[] => {
  if (!message.minio_files) return [];

  return message.minio_files.map((file, index) => {
    const item = typeof file === "string" ? { object_name: file } : file;
    const objectName = item.object_name;
    const name =
      "name" in item && item.name
        ? item.name
        : objectName.split("/").pop() || "Attachment";
    const rawType = "type" in item && item.type ? item.type : "file";
    const attachmentType = toAttachmentType(rawType);
    const url =
      "url" in item && typeof item.url === "string" ? item.url : undefined;
    const previewUrl = objectName
      ? storageService.getPreviewUrl(objectName, name)
      : undefined;
    const content = previewUrl
      ? attachmentType === "image"
        ? [{ type: "image" as const, image: previewUrl }]
        : [
            {
              type: "file" as const,
              filename: name,
              data: previewUrl,
              mimeType: rawType,
            },
          ]
      : [];

    return {
      id: `${messageId}-attachment-${index}`,
      status: { type: "complete" as const },
      type: attachmentType,
      name,
      contentType: rawType,
      content,
      object_name: objectName,
      url,
      presigned_url:
        "presigned_url" in item && typeof item.presigned_url === "string"
          ? item.presigned_url
          : undefined,
      preview_url: previewUrl,
      size: "size" in item ? item.size : undefined,
    } as unknown as CompleteAttachment;
  });
};

export class RemoteConversationHistoryAdapter implements ThreadHistoryAdapter {
  private loadGeneration = 0;
  private readonly clarificationResponses = new Map<
    string,
    NonNullable<ReturnType<typeof parseClarificationResponse>>
  >();
  nextCursor: string | null = null;

  static projectWindow(detail: ApiConversationDetail, target: string) {
    const remoteId = String(detail.conversation_id);
    const adapter = new RemoteConversationHistoryAdapter(
      () => remoteId,
      async () => ({ remoteId, externalId: undefined })
    );
    const selected = detail.message.find(
      (item) => String(item.message_id) === target
    );
    const position = selected?.message_index;
    const message =
      position == null
        ? detail.message
        : detail.message.filter(
            (item) =>
              item.role !== "user" ||
              item.message_index !== position ||
              item === selected
          );
    return adapter.projectHistory(
      { ...detail, message, next_cursor: null },
      remoteId
    ).repository;
  }

  constructor(
    private readonly getRemoteId: () => string | undefined,
    private readonly initializeThread: () => Promise<RemoteThreadInitializeResponse>,
    private readonly loadDetail?: () => Promise<
      ApiConversationDetail | undefined
    >,
    private readonly pagingScope?: ConversationDetailReader
  ) {}

  async load(): Promise<ExportedMessageRepository> {
    const loadGeneration = ++this.loadGeneration;
    // Historical threads may be cached by assistant-ui, so plan state is
    // cached independently by backend conversation ID. Parsing below updates
    // only this load's local snapshot; the active conversation applies it.
    const remoteId = this.getRemoteId();
    log.log(
      `[history-adapter] load() invoked, remoteId="${remoteId}", prior plan=${
        planRegistry.data ? "set" : "null"
      }`
    );
    if (
      !remoteId ||
      remoteId.startsWith("workbench-draft:") ||
      remoteId.startsWith("agent-draft:")
    ) {
      if (loadGeneration === this.loadGeneration) {
        historicalPlanCache.delete("");
      }
      log.log(`[history-adapter] local draft, returning empty history`);
      return { messages: [] };
    }

    // Translate backend `ApiMessage` items into assistant-ui content parts.
    // Historical thinking output is restored as completed reasoning content,
    // while the final answer remains a separate text part.
    const detail = this.loadDetail
      ? await this.loadDetail()
      : (await conversationService.getDetail(Number(remoteId))).data?.[0];
    if (!detail || !detail.message || loadGeneration !== this.loadGeneration) {
      return { messages: [] };
    }
    cacheHistoricalChatMode(remoteId, detail.chat_mode);
    this.clarificationResponses.clear();
    const projected = this.projectHistory(detail, remoteId);
    historicalPlanCache.set(remoteId, projected.plan);
    if (activeHistoricalConversationId === remoteId) {
      activeHistoricalPlanStore.set(projected.plan);
    }
    this.nextCursor = detail.next_cursor ?? null;
    if (this.pagingScope && detail.next_cursor !== undefined) {
      let adapters = historyAdapters.get(this.pagingScope);
      if (!adapters) {
        adapters = new Map();
        historyAdapters.set(this.pagingScope, adapters);
      }
      adapters.set(remoteId, this);
      notifyHistoryPaging();
    }
    return projected.repository;
  }

  async loadOlder(cursor: string, signal: AbortSignal) {
    const remoteId = this.getRemoteId();
    if (!remoteId || cursor !== this.nextCursor) return null;
    const generation = this.loadGeneration;
    const detail = await conversationService.getById(remoteId, {
      turnLimit: CONVERSATION_HISTORY_TURN_LIMIT,
      cursor,
      signal,
    });
    if (signal.aborted || generation !== this.loadGeneration) return null;
    return {
      repository: this.projectHistory(detail, remoteId).repository,
      nextCursor: detail.next_cursor ?? null,
    };
  }

  advanceCursor(cursor: string | null) {
    this.nextCursor = cursor;
    notifyHistoryPaging();
  }

  private projectHistory(detail: ApiConversationDetail, remoteId: string) {
    let restoredPlan: PlanData | null = null;
    const messages: HistoryMessage[] = [];
    const positions =
      detail.next_cursor !== undefined ? new Map<string, number>() : undefined;
    let assistantIdx = 0;

    const historyMessages = collapseRefreshUserMessages(detail.message);
    const clarificationResponses = new Map<
      string,
      NonNullable<ReturnType<typeof parseClarificationResponse>>
    >(
      historyMessages.flatMap((message) => {
        const response =
          message.role === "user"
            ? parseClarificationResponse(message.clarification_response)
            : null;
        return response
          ? [
              [
                `${response.source_message_id}:${response.unit_index}`,
                response,
              ] as const,
            ]
          : [];
      })
    );
    // A clarification response can be on a newer page than its original card.
    for (const [key, response] of clarificationResponses) {
      if (!this.clarificationResponses.has(key)) {
        this.clarificationResponses.set(key, response);
      }
    }

    for (const [messageIndex, msg] of historyMessages.entries()) {
      const reviewPlans = new Map<string, ReviewPlan>();
      // Resolve a stable messageId first — every per-message side store
      // (sources registry, metadata bucket) is keyed off this value so it
      // matches the id that assistant-ui later sets on the rendered message.
      const messageId = String(msg.message_id ?? `${remoteId}-${messageIndex}`);
      if (typeof msg.message_index === "number") {
        positions?.set(messageId, msg.message_index);
      }

      // Backend returns message as a string for user messages, but as an array of
      // ApiMessageItem for assistant messages. Normalize to array for consistent handling.
      const sourceParts = Array.isArray(msg.message)
        ? msg.message.map((part) => ({
            ...part,
            content:
              typeof part.content === "string"
                ? stripAnsiControlSequences(part.content)
                : part.content,
          }))
        : typeof msg.message === "string"
          ? [{ type: "text", content: msg.message }]
          : [];
      const messageParts = sourceParts;
      const runHasFinalAnswer = messageParts.some(
        (part) => part.type === "final_answer"
      );
      const persistedAnswerImageKeys = extractSearchImageKeys(
        messageParts.flatMap((part) =>
          (part.type === "final_answer" || part.type === "text") &&
          typeof part.content === "string"
            ? [part.content]
            : []
        )
      );

      // Restore legacy step metadata from saved token_count units.
      const traces = new Map<string, RetrievalTrace>();
      const stepTokenCounts: StepTokenCount[] = [];

      const content: any[] = [];
      let restoredRuntimeStatus: NexentOutputStatus | undefined;
      let historicalCardAction: Nl2AgentCardAction | null = null;
      let historicalWorkflowStates: Nl2AgentStateEvent[] = [];
      let historicalNl2a:
        | import("./remote-chat-model-adapter").Nl2aMessage
        | null = null;

      if (msg.role === "user") {
        let text = messageParts
          .filter((part) => part.type === "text")
          .map((part) => part.content)
          .join("\n");
        try {
          const action = JSON.parse(text) as Nl2AgentCardAction;
          if (
            action?.type === "nl2agent_card_action" &&
            Number.isInteger(action.agent_id) &&
            action.agent_id > 0
          ) {
            historicalCardAction = action;
            const summaries: Partial<
              Record<Nl2AgentCardAction["subtype"], string>
            > = {
              prompt_generation:
                action.action === "cancel"
                  ? "Prompt replacement cancelled"
                  : "Prompt application confirmed",
            };
            text = isCoverageRefreshAction(action)
              ? ""
              : summaries[action.subtype] ||
                formatNl2AgentActionSummary(action.subtype);
          }
        } catch {
          // Ordinary user text is not a structured card action.
        }
        if (text) content.push({ type: "text", text });
      } else {
        const finalAnswers = createFinalAnswerProjection(content);
        const parentReasoning = createReasoningAccumulator(
          content,
          finalAnswers.replaceReasoningPart
        );
        // Per-invocation map of currently-open sub-agent runs reconstructed
        // from persisted ``subagent_start`` / ``subagent_end`` units. We do
        // not route inner parts into a separate ``subagent-group`` array;
        // instead we stamp a ``metadata`` block on every reasoning / tool /
        // source part so ``MessagePrimitive.GroupedParts`` in ``thread.tsx``
        // can cluster them under the matching ``group-subagent-<id>-<runId>``
        // header.
        //
        // Parallel siblings must not collapse onto one LIFO stack: two
        // siblings persisted with overlapping units would otherwise swap
        // ``runId`` for any interleaved chunk. Each ``subagent_start``
        // carries a stable ``invocation_id`` so we open a fresh slot per
        // id, and the matching ``subagent_end`` closes exactly that slot
        // (instead of popping the most-recently-opened entry).
        type ActiveSubAgent = {
          runId: string;
          agentId: number | string;
          agentName: string;
          task?: string;
          depth: number;
          invocationId: string;
          reasoningText: string;
          stepLabel: string;
          pendingStepLabel: string;
          pendingWhitespace: string;
        };
        const activeSubAgents = new Map<string, ActiveSubAgent>();
        let historicalRunCounter = 0;
        // For history replay we keep a deterministic ordering of "active"
        // scopes by tracking insertion order explicitly. Map iteration is
        // already insertion-ordered, so the first remaining entry is the
        // best "default" attribution when a chunk lacks its own id.
        const currentSubAgent = (
          invocationId?: string
        ): ActiveSubAgent | null => {
          if (invocationId) return activeSubAgents.get(invocationId) ?? null;
          return null;
        };
        const buildMetadata = (
          invocationId?: string
        ):
          | {
              subagentId: number | string;
              runId: string;
              agentName: string;
              depth: number;
              task?: string;
              isRunning: boolean;
            }
          | undefined => {
          const top = currentSubAgent(invocationId);
          if (!top) return undefined;
          return {
            subagentId: top.agentId,
            runId: top.runId,
            agentName: top.agentName,
            depth: top.depth,
            task: top.task,
            isRunning: false,
          };
        };

        const flushReasoning = (invocationId?: string) => {
          const entry = invocationId ? activeSubAgents.get(invocationId) : null;
          if (entry?.reasoningText && entry.reasoningText !== entry.stepLabel) {
            content.push({
              type: "reasoning",
              text: entry.reasoningText,
              status: { type: "done" },
              metadata: {
                subagentId: entry.agentId,
                runId: entry.runId,
                agentName: entry.agentName,
                depth: entry.depth,
                task: entry.task,
                isRunning: false,
              },
            });
            entry.reasoningText = "";
          }
          if (entry) {
            entry.reasoningText = "";
            entry.stepLabel = "";
            entry.pendingStepLabel = "";
            entry.pendingWhitespace = "";
          }
          if (!invocationId) parentReasoning.close();
        };

        const answerImageKeys = persistedAnswerImageKeys;
        const persistedSources: unknown[] = Array.isArray(msg.search)
          ? msg.search.filter(
              (searchItem) =>
                typeof searchItem === "object" && searchItem !== null
            )
          : [];
        const restoredImageUrls = new Set<string>();
        const restoredImageKeys = new Set<string>();
        const restoredImages: any[] = [];
        const historicalSkillFiles = new Map<string, string>();
        let historicalSkillSummaryPart: { type: "text"; text: string } | null =
          null;
        const historicalSkillAttemptCheckpoints = new Map<
          string,
          { files: Map<string, string>; summary: string | null }
        >();
        const appendHistoricalImage = (imageUrl: string) => {
          if (!imageUrl || restoredImageUrls.has(imageUrl)) return [];
          const imageIndex = restoredImageUrls.size;
          const imageKey = answerImageKeys[imageIndex];
          const matchingSources = persistedSources.filter((searchItem) => {
            const item = searchItem as Record<string, unknown>;
            const metadata = parseImageMetadata(item.text);
            return (metadata?.image_url || item.url) === imageUrl;
          }) as Record<string, unknown>[];
          const fallbackMetadata = persistedSources.find((searchItem) => {
            const item = searchItem as Record<string, unknown>;
            return (
              imageKey === `${item.tool_sign ?? ""}${item.cite_index ?? ""}`
            );
          }) as Record<string, unknown> | undefined;
          const appendedImages = [];
          for (const metadata of matchingSources.length
            ? matchingSources
            : [fallbackMetadata]) {
            const hit = toToolSearchItem(metadata);
            const sourceImageKey =
              (metadata?.image_key as string | undefined) ||
              (metadata?.tool_sign && metadata?.cite_index !== undefined
                ? `${metadata.tool_sign}${metadata.cite_index}`
                : undefined) ||
              imageKey;
            if (sourceImageKey && restoredImageKeys.has(sourceImageKey))
              continue;
            const imagePart: any = {
              ...hit,
              type: "source",
              id: `${messageId}:image:${restoredImages.length}`,
              sourceType: "url",
              url: imageUrl,
              title: hit?.title || imageUrl,
              isImage: true,
              imageKey: sourceImageKey,
            };
            const meta = buildMetadata();
            if (meta) imagePart.metadata = meta;
            if (sourceImageKey) restoredImageKeys.add(sourceImageKey);
            restoredImages.push(imagePart);
            appendedImages.push(imagePart);
          }
          restoredImageUrls.add(imageUrl);
          return appendedImages;
        };

        restoredRuntimeStatus = outputStatus(msg.status);
        for (const [partIndex, part] of messageParts.entries()) {
          if (
            part.type === "model_attempt_control" &&
            getCreatorMode(detail) === "skill_create"
          ) {
            try {
              const control = JSON.parse(part.content) as {
                phase?: string;
                attempt_id?: string;
              };
              if (control.attempt_id && control.phase === "begin") {
                historicalSkillAttemptCheckpoints.set(control.attempt_id, {
                  files: new Map(historicalSkillFiles),
                  summary: historicalSkillSummaryPart?.text ?? null,
                });
              } else if (control.attempt_id && control.phase) {
                const checkpoint = historicalSkillAttemptCheckpoints.get(
                  control.attempt_id
                );
                historicalSkillAttemptCheckpoints.delete(control.attempt_id);
                if (control.phase === "rollback" && checkpoint) {
                  historicalSkillFiles.clear();
                  for (const [path, file] of checkpoint.files) {
                    historicalSkillFiles.set(path, file);
                  }
                  if (checkpoint.summary === null) {
                    historicalSkillSummaryPart = null;
                  } else if (historicalSkillSummaryPart) {
                    historicalSkillSummaryPart.text = checkpoint.summary;
                  }
                }
              }
            } catch {
              log.warn("[history-adapter] Invalid model attempt control unit");
            }
            continue;
          }
          if (part.type === "nl2a") {
            historicalNl2a = parseNl2aMessage({
              type: "nl2a",
              content: part.content,
            });
            continue;
          }
          if (part.type === "skill_body" || part.type === "file_content") {
            try {
              const event = JSON.parse(part.content) as {
                path?: string;
                content?: string;
              };
              const path = part.type === "skill_body" ? "SKILL.md" : event.path;
              if (path) {
                historicalSkillFiles.set(
                  path,
                  (historicalSkillFiles.get(path) ?? "") + (event.content ?? "")
                );
              }
            } catch {
              log.warn("[history-adapter] Invalid NL2Skill file unit");
            }
            continue;
          }
          if (part.type === "nl2a_state") {
            const state = parseNl2AgentState(part.content);
            if (
              state &&
              getCreatorMode(detail) === "agent_create" &&
              detail.target?.type === "agent" &&
              state.agent_id === detail.target.id
            ) {
              historicalWorkflowStates = recordNl2AgentState(
                historicalWorkflowStates,
                state
              );
            }
            if (
              getCreatorMode(detail) === "agent_create" &&
              state?.event === "agent_generation_completed" &&
              state.agent_id === detail.target?.id &&
              !content.some(
                (item) =>
                  item.type === "data" && item.name === "nl2agent-created"
              )
            ) {
              content.push({
                type: "data",
                name: "nl2agent-created",
                data: { agentId: state.agent_id, completed: true },
              });
            }
            continue;
          }
          if (part.type === "done") continue;
          if (part.type === "summary") {
            if (!part.content) continue;
            if (getCreatorMode(detail) === "skill_create") {
              // The live NL2Skill adapter appends fragments to one text part.
              // Defer insertion until replay ends so a persisted summary is
              // shown after the generated answer and file cards, not before.
              if (!historicalSkillSummaryPart) {
                historicalSkillSummaryPart = { type: "text", text: "" };
              }
              historicalSkillSummaryPart.text += part.content;
            } else {
              content.push({ type: "text", text: part.content });
            }
            continue;
          }
          // Note: do NOT early-return on `!part.content` at the top level —
          // `tool` items stored in the database have an empty `content` field
          // and only carry `tool_name` + `tool_arguments` (see the
          // `get_station_code_of_citys` example in the history payload). An
          // early return here would drop those tool calls and leave the
          // matching `execution_logs` chunk unattached, so it would be
          // surfaced as plain text instead of a tool result. Each branch
          // below handles its own empty-content case (e.g. `parse` is now
          // intentionally skipped, mirroring the streaming adapter).

          // Keep token_count units in per-message metadata.
          if (part.type === "token_count") {
            const parsed = parseStepTokenCount(part.content);
            if (parsed) stepTokenCounts.push(parsed);
            continue;
          }

          // Restore per-tool search sources from the persisted placeholder.
          // The backend keeps the full results in `searchByUnitId`, keyed by
          // the placeholder's database unit ID.
          if (part.type === "search_content_placeholder") {
            const unitId = parseSearchPlaceholderUnitId(part.content);
            const searchResults = unitId
              ? msg.searchByUnitId?.[unitId]
              : undefined;
            if (Array.isArray(searchResults)) {
              for (const searchResult of searchResults) {
                const item = toToolSearchItem(searchResult);
                if (item) {
                  attachSearchContentToTool(content, item, part.tool_call_id);
                }
              }
            }
            continue;
          }

          // Older history payloads may retain the original search_content
          // unit instead of a placeholder. Support that shape as well.
          if (part.type === "search_content") {
            try {
              const parsed = JSON.parse(part.content) as unknown;
              const searchResults = Array.isArray(parsed) ? parsed : [parsed];
              for (const searchResult of searchResults) {
                const item = toToolSearchItem(searchResult);
                if (item) {
                  attachSearchContentToTool(content, item, part.tool_call_id);
                }
              }
            } catch (error) {
              log.warn(
                "[history-adapter] Failed to parse search_content:",
                error
              );
            }
            continue;
          }

          if (part.type === "picture_web") {
            try {
              for (const picture of parseKnowledgePictures(
                JSON.parse(part.content)
              )) {
                const imageKey = `${picture.toolSign}${picture.citeIndex}`;
                if (restoredImageKeys.has(imageKey)) continue;
                const metadata = persistedSources
                  .map(toToolSearchItem)
                  .find(
                    (source) =>
                      source &&
                      knowledgeReferenceKey(source) ===
                        knowledgeReferenceKey(picture) &&
                      source.citeIndex === picture.citeIndex &&
                      source.toolSign === picture.toolSign
                  );
                const imagePart = {
                  ...metadata,
                  ...picture,
                  type: "source",
                  sourceType: "file",
                  url: "",
                  title: metadata?.title || "",
                  text: undefined,
                  isImage: true,
                  imageKey,
                };
                restoredImageKeys.add(imageKey);
                restoredImages.push(imagePart);
                attachSearchContentToTool(
                  content,
                  imagePart,
                  part.tool_call_id
                );
              }
            } catch (error) {
              log.warn(
                "[history-adapter] Failed to parse knowledge picture references",
                error
              );
            }
            for (const imageUrl of parseSearchImageUrls(part.content)) {
              for (const imagePart of appendHistoricalImage(imageUrl)) {
                attachSearchContentToTool(
                  content,
                  {
                    url: imagePart.url,
                    title: imagePart.title,
                    text: imagePart.text,
                    isImage: true,
                    imageKey: imagePart.imageKey,
                    searchType: imagePart.searchType,
                    sourceMetadata: imagePart.sourceMetadata,
                    sourceReference: imagePart.sourceReference,
                    toolSign: imagePart.toolSign,
                    citeIndex: imagePart.citeIndex,
                  },
                  part.tool_call_id
                );
              }
            }
            continue;
          }

          if (part.type === "skill_file_uploads") {
            continue;
          }

          if (part.type === "plan") {
            const plan = parsePlan(part.content);
            log.log(
              `[history-adapter] plan unit: parsed=${
                plan ? "ok" : "null"
              }, steps=${plan?.steps.length ?? 0}`
            );
            const reviewPlan = parseReviewPlan(part.content);
            if (reviewPlan)
              reviewPlans.set(part.invocation_id ?? "root", reviewPlan);
            if (plan) restoredPlan = plan;
            const previous = content.at(-1);
            if (
              previous?.type === "tool-call" &&
              previous.toolName === "tool"
            ) {
              previous.toolName = "create_plan";
              previous.argsText = part.content;
            }
            continue;
          }

          if (part.type === "plan_step_update") {
            const update = parsePlanStepUpdate(part.content);
            log.log(
              `[history-adapter] plan_step_update unit: parsed=${
                update ? "ok" : "null"
              }`
            );
            if (update && restoredPlan) {
              restoredPlan = {
                ...restoredPlan,
                steps: restoredPlan.steps.map((step) =>
                  step.id === update.stepId
                    ? { ...step, status: update.status }
                    : step
                ),
              };
            }
            const previous = content.at(-1);
            if (
              previous?.type === "tool-call" &&
              previous.toolName === "tool"
            ) {
              previous.toolName = "update_plan";
              previous.argsText = part.content;
            }
            continue;
          }

          // ``subagent_start`` allocates a fresh ``runId`` and opens a new
          // per-invocation slot so subsequent reasoning / tool / source parts
          // inherit its ``metadata``. We also push a ``data`` boundary stamp
          // (same shape as the streaming adapter emits) so the
          // ``group-subagent-*`` cluster appears immediately when the
          // conversation is reloaded. Parallel siblings are stored in a map
          // keyed by the stable ``invocation_id`` so they never collide on
          // the same ``runId`` or share reasoning text.
          if (part.type === "subagent_start") {
            flushReasoning();
            let payload: {
              agent_id?: number | string;
              agent_name?: string;
              task?: string;
              invocation_id?: string;
            } = {};
            try {
              const parsed = JSON.parse(part.content || "{}");
              if (parsed && typeof parsed === "object") {
                payload = parsed as typeof payload;
              }
            } catch {
              payload = { task: part.content };
            }
            historicalRunCounter += 1;
            const runId = `run-${historicalRunCounter}`;
            const invocationId =
              payload.invocation_id ?? part.invocation_id ?? runId;
            const descriptor: ActiveSubAgent = {
              runId,
              agentId: payload.agent_id ?? "unknown",
              agentName: payload.agent_name || "subagent",
              task: payload.task,
              depth: activeSubAgents.size + 1,
              invocationId,
              reasoningText: "",
              stepLabel: "",
              pendingStepLabel: "",
              pendingWhitespace: "",
            };
            activeSubAgents.set(invocationId, descriptor);
            const stampMeta = buildMetadata(invocationId);
            content.push({
              type: "data",
              name: "subagent-boundary",
              data: {
                kind: "start",
                runId,
                agentId: descriptor.agentId,
                agentName: descriptor.agentName,
                task: descriptor.task,
                depth: descriptor.depth,
                isRunning: false,
                invocationId,
              },
              metadata: stampMeta,
            });
            continue;
          }

          if (part.type === "subagent_end") {
            const endInvocationId = (() => {
              try {
                const parsed = JSON.parse(part.content || "{}");
                return parsed && typeof parsed === "object"
                  ? (parsed as { invocation_id?: string }).invocation_id
                  : undefined;
              } catch {
                return part.invocation_id;
              }
            })();
            flushReasoning(endInvocationId ?? part.invocation_id);
            let payload: {
              status?: "completed" | "failed" | "stopped";
              invocation_id?: string;
            } = {};
            try {
              const parsed = JSON.parse(part.content || "{}");
              if (parsed && typeof parsed === "object") {
                payload = parsed as typeof payload;
              }
            } catch {
              // Legacy subagent_end payloads may not be JSON; fall through.
            }
            const invocationId = payload.invocation_id ?? part.invocation_id;
            if (invocationId && activeSubAgents.has(invocationId)) {
              const closing = activeSubAgents.get(invocationId)!;
              if (closing.reasoningText) {
                content.push({
                  type: "reasoning",
                  text: closing.reasoningText,
                  status: { type: "done" },
                  metadata: {
                    subagentId: closing.agentId,
                    runId: closing.runId,
                    agentName: closing.agentName,
                    depth: closing.depth,
                    task: closing.task,
                    isRunning: false,
                  },
                });
                closing.reasoningText = "";
              }
              markSubAgentRunFinished(content, closing.runId, payload.status);
              activeSubAgents.delete(invocationId);
            } else if (activeSubAgents.size > 0) {
              // No id supplied (very old payload): fall back to closing the
              // first active invocation so we stay balanced.
              const firstKey = activeSubAgents.keys().next().value;
              if (firstKey) {
                activeSubAgents.delete(firstKey);
              }
            }
            continue;
          }

          if (part.type === "step_count") {
            // Match live NL2Skill rendering: a bare step marker is not
            // reasoning, and must not restore an empty Reasoning card.
            if (getCreatorMode(detail) === "skill_create") continue;
            flushReasoning(part.invocation_id);
            if (part.content) {
              const top = currentSubAgent(part.invocation_id);
              if (top) {
                if (top.reasoningText && !top.stepLabel) {
                  // Old persisted order: model text preceded step_count.
                  top.reasoningText = part.content + top.reasoningText;
                } else {
                  flushReasoning(part.invocation_id);
                  top.reasoningText = "";
                  top.pendingStepLabel = part.content;
                }
                top.stepLabel = part.content;
              } else parentReasoning.queueStepLabel(part.content);
            }
            continue;
          }

          if (
            isReasoningChunkType(part.type) ||
            // Older Skill transcripts stored raw Jiuwen intermediate deltas.
            (part.type === "model_output" &&
              getCreatorMode(detail) === "skill_create")
          ) {
            if (part.content) {
              const top = currentSubAgent(part.invocation_id);
              if (top) {
                if (!top.reasoningText && !part.content.trim()) {
                  top.pendingWhitespace += part.content;
                } else {
                  top.reasoningText +=
                    top.pendingStepLabel + top.pendingWhitespace + part.content;
                  top.pendingStepLabel = "";
                  top.pendingWhitespace = "";
                }
              } else parentReasoning.append(part.content);
            }
            continue;
          }

          if (part.type === "tool" || part.type === "tool-call") {
            flushReasoning(part.invocation_id);
            const toolCallPart = buildToolCallPart({
              type: part.type,
              content: part.content,
              unit_index: part.unit_index ?? partIndex,
              tool_call_id: part.tool_call_id,
              invocation_id: part.invocation_id,
              role: part.role,
              tool_name: part.tool_name,
              tool_arguments: part.tool_arguments,
            });
            toolCallPart.status = { type: "complete" };
            const meta = buildMetadata(part.invocation_id);
            if (meta) toolCallPart.metadata = meta;
            content.push(toolCallPart);
            continue;
          }

          if (part.type === "parse") {
            flushReasoning(part.invocation_id);
            if (part.content.trim()) {
              const executionCodePart = buildExecutionCodePart({
                type: "parse",
                content: part.content,
                unit_index: part.unit_index ?? partIndex,
              });
              const meta = buildMetadata(part.invocation_id);
              if (meta) executionCodePart.metadata = meta;
              content.push(executionCodePart);
            }
            continue;
          }

          if (part.type === "aidp_trace_graph") {
            collectTrace(traces, part);
            continue;
          }

          if (part.type === "sandbox_execution") {
            attachSandboxExecution(content, part);
            continue;
          }

          if (part.type === "execution_logs") {
            flushReasoning(part.invocation_id);
            attachExecutionLogsToTool(content, part);
            continue;
          }

          if (part.type === "error") {
            flushReasoning(part.invocation_id);
            const error = describeConversationRunError(part);
            if (part.content || error) {
              const errorPart: any = {
                type: "text",
                text: error?.text ?? part.content,
                ...(error?.reference && { errorReference: error.reference }),
                ...(runHasFinalAnswer
                  ? { isWarning: true }
                  : { isError: true, invocation_id: part.invocation_id }),
              };
              const meta = buildMetadata(part.invocation_id);
              if (meta) errorPart.metadata = meta;
              content.push(errorPart);
            }
            continue;
          }

          if (part.type === "warning" || part.type === "max_steps_reached") {
            flushReasoning(part.invocation_id);
            const text =
              part.type === "max_steps_reached"
                ? formatStepLimitWarning(part.content)
                : part.content;
            if (text) {
              const warningPart: any = {
                type: "text",
                text,
                isWarning: true,
              };
              const meta = buildMetadata(part.invocation_id);
              if (meta) warningPart.metadata = meta;
              content.push(warningPart);
            }
            continue;
          }

          if (
            part.type === "human_interaction" ||
            part.type === "clarification"
          ) {
            flushReasoning();
            appendClarificationPart(
              content,
              part.content,
              part.unit_index,
              msg.status === "completed",
              this.clarificationResponses.get(
                `${msg.message_id}:${part.unit_index}`
              ),
              reviewPlans.get(part.invocation_id ?? "root")
            );
            continue;
          }

          if (part.type === "automation_proposal") {
            flushReasoning();
            const proposal = parseAutomationProposal(part.content);
            if (proposal) {
              content.push({
                type: "data",
                name: "automation-proposal",
                data: proposal,
              });
            } else {
              log.warn("[history-adapter] Failed to parse automation proposal");
            }
            continue;
          }

          if (
            part.type === "history_summary" ||
            part.type === "history_summary_display"
          ) {
            flushReasoning();
            try {
              const payload = JSON.parse(part.content || "{}");
              if (
                !payload ||
                typeof payload !== "object" ||
                payload.display_in_next_turn === true
              )
                continue;
              const card = {
                type: "data",
                name: "history-summary",
                data: { ...payload, status: "accepted" },
              };
              if (payload.display_scope === "turn_start") content.unshift(card);
              else content.push(card);
            } catch {
              log.warn("[history-adapter] Failed to parse history summary");
            }
            continue;
          }

          if (
            part.type === "final_answer" &&
            !isClarificationFallback(content, part.content)
          ) {
            flushReasoning(part.invocation_id);
            if (part.content) {
              const meta = buildMetadata(part.invocation_id);
              finalAnswers.apply(
                {
                  ...part,
                  content: unwrapFinalAnswer(part.content),
                  answer_phase: part.answer_phase ?? "delta",
                },
                meta
              );
            }
          }
        }

        flushReasoning();

        for (const [path, fileContent] of historicalSkillFiles) {
          const extension = path.split(".").pop()?.toLowerCase();
          content.push({
            type: "data",
            name: "nl2skill-file",
            data: {
              path,
              content: fileContent,
              kind:
                extension === "md"
                  ? "markdown"
                  : extension === "py" || extension === "sh"
                    ? "code"
                    : "generic",
              ...(extension === "py"
                ? { language: "python" }
                : extension === "sh"
                  ? { language: "bash" }
                  : {}),
              isStreaming: false,
            },
          });
        }

        // Flush any incomplete sub-agent reasoning without changing the
        // order in which persisted units were reconstructed.
        for (const entry of activeSubAgents.values()) {
          flushReasoning(entry.invocationId);
        }
        activeSubAgents.clear();

        if (historicalSkillSummaryPart?.text) {
          content.push(historicalSkillSummaryPart);
        }

        // Some older records only persist the message-level image list.
        if (Array.isArray(msg.picture) && msg.picture.length > 0) {
          for (const imageUrl of msg.picture) {
            if (typeof imageUrl === "string" && imageUrl) {
              appendHistoricalImage(imageUrl);
            }
          }
        }

        if (content.length === 0) {
          // Only legacy text is displayable here. Run events can contain the
          // augmented prompt even when the assistant never produced an answer.
          const fallbackText = messageParts
            .filter(
              (part) => part.type === "text" && typeof part.content === "string"
            )
            .map((part) => part.content)
            .join("\n");
          if (fallbackText) content.push({ type: "text", text: fallbackText });
        }

        // Picture records carry filtered or proxied URLs. Only legacy histories
        // without them need to reconstruct the image list from search hits.
        const restoreImagesFromSearch = restoredImageUrls.size === 0;

        // assistant-ui validates source IDs and document media types on import.
        // Use the hit position because multiple hits can share a file or URL.
        const restoredSources: SearchSource[] = [];
        for (const [index, searchItem] of persistedSources.entries()) {
          const item = searchItem as Record<string, unknown>;
          const hit = toToolSearchItem(item);
          if (!hit) continue;
          const details = item.score_details as Record<string, unknown> | undefined;
          const key = `${hit.toolSign ?? ""}${hit.citeIndex ?? ""}`;
          if (
            hit.isImage ||
            details?.chunk_type === "image" ||
            answerImageKeys.includes(key)
          ) {
            // Independent AIDP and MCP retain raw file URLs in search even
            // when a preview could not be signed. Use their picture events.
            const requiresProxy =
              hit.searchType === "ind_aidp_search" ||
              (!hit.searchType && hit.toolSign === "l") ||
              (hit.toolSign === "q" && details?.chunk_type === "image");
            if (
              restoreImagesFromSearch &&
              (!requiresProxy || hit.url.startsWith("/api/ind-aidp/images/"))
            )
              appendHistoricalImage(hit.url);
            continue;
          }
          const isDocument =
            hit.sourceType === "file" || hit.sourceType === "document";
          const source = {
            ...hit,
            type: "source",
            id: `${messageId}:search:${index}`,
            sourceType: isDocument ? "document" : "url",
            ...(isDocument && {
              mediaType:
                documentMediaTypes.get(getFileExtension(hit.filename || hit.title)) ??
                "application/octet-stream",
            }),
            citeIndex: hit.citeIndex ?? 0,
            messageId,
          };
          restoredSources.push(source);
        }

        const restoredImageMap = new Map<string, SearchSource>();
        for (const image of restoredImages) {
          if (image.imageKey) restoredImageMap.set(image.imageKey, image);
        }
        if (restoredImageMap.size > 0) {
          searchImagesRegistry.set(messageId, restoredImageMap);
        } else {
          searchImagesRegistry.delete(messageId);
        }

        const answerTexts = content.flatMap((part) =>
          part.type === "text" && typeof part.text === "string"
            ? [part.text]
            : []
        );
        content.push(...buildSearchThumbnailParts(restoredImages, answerTexts));

        // Share the same objects so unnumbered hits are not counted twice.
        restoredSources.push(...restoredImages);
        if (restoredSources.length > 0) {
          conversationSourcesRegistry.set(messageId, restoredSources);
          content.push(...restoredSources);
        } else {
          conversationSourcesRegistry.delete(messageId);
        }
      }

      const orderedContent = collapseSubAgentParts(content);
      content.splice(0, content.length, ...orderedContent);

      const attachments = restoreAttachments(msg, messageId);
      if (msg.role === "assistant" && attachments.length > 0) {
        skillFileUploadsRegistry.set(messageId, attachments);
        content.push({
          type: "text",
          text: "",
          isSkillFiles: true,
        });
      }

      // An NL2Agent turn may consist only of an interactive card boundary.
      // Keep the message so its restored metadata can render the card.
      if (
        (traces.size ||
          historicalCardAction ||
          historicalNl2a ||
          historicalWorkflowStates.length > 0 ||
          (msg.role === "assistant" &&
            (msg.status === "streaming" ||
              msg.status === "stopped" ||
              msg.status === "failed"))) &&
        content.length === 0
      ) {
        content.push({ type: "text", text: "" });
      }

      // Preserve the running answer boundary before its first visible token.
      if (
        msg.role === "assistant" &&
        detail.streaming_message?.status === "streaming" &&
        msg.message_id === detail.streaming_message.message_id &&
        content.length === 0
      ) {
        content.push({ type: "text", text: "" });
      }
      if (content.length === 0 && attachments.length === 0) {
        // Still track assistant index even if no content (for registry alignment)
        if (msg.role === "assistant") assistantIdx++;
        continue;
      }

      // Keep legacy step metadata separate from the finalized turn summary.
      const createdAt = toMessageCreatedAt(msg.create_time);
      const turnMetrics = parseTurnMetrics(msg.turn_metrics);
      const timing =
        msg.role === "assistant"
          ? buildHistoricalMessageTiming(stepTokenCounts)
          : undefined;
      const metadata = {
        ...(timing ? { timing } : {}),
        custom: {
          ...(traces.size
            ? { aidpTraceGraphs: Array.from(traces.values()) }
            : {}),
          ...(historicalCardAction
            ? { nl2agentCardAction: historicalCardAction }
            : {}),
          ...(historicalNl2a ? { nl2a: historicalNl2a } : {}),
          ...(historicalWorkflowStates.length
            ? { nl2agentStates: historicalWorkflowStates }
            : {}),
          // Empty saved usage must not fall back to another turn's live counters.
          stepTokenCounts,
          ...(turnMetrics ? { turnMetrics } : {}),
          ...(msg.role === "user" && msg.edited_from_message_id != null
            ? { editedFromMessageId: msg.edited_from_message_id }
            : {}),
          ...(msg.role === "user" && msg.annotations?.length
            ? { annotations: fromMessageAnnotationWireItems(msg.annotations) }
            : {}),
          ...(msg.role === "user" && typeof msg.message_index === "number"
            ? { historicalMessageIndex: msg.message_index }
            : {}),
          // The runtime assigns a local timestamp when a saved message has none.
          databaseCreateTime: createdAt?.getTime() ?? null,
        },
      };

      messages.push({
        id: messageId,
        role: msg.role,
        // A persisted active status is not a live runtime connection. Hydrate it
        // as idle so useConversationResume can establish the actual stream.
        ...(msg.role === "assistant"
          ? {
              status: messageExecutionStatus(
                msg.status === "streaming" || msg.status === "pending"
                  ? "completed"
                  : (msg.status ??
                      (hasRootExecutionError(content) ? "failed" : "completed"))
              ),
            }
          : {}),
        content,
        // A persisted running flag does not represent an attached local stream.
        // The shared resume hook reconnects it under the original user boundary.
        ...(restoredRuntimeStatus
          ? {
              status:
                restoredRuntimeStatus.type === "running"
                  ? { type: "complete" as const, reason: "unknown" as const }
                  : restoredRuntimeStatus,
            }
          : {}),
        ...(createdAt ? { createdAt } : {}),
        ...(msg.role === "user" && attachments.length > 0
          ? { attachments }
          : {}),
        metadata,
      });

      if (msg.role === "assistant") assistantIdx++;
    }

    const branchableMessages = buildBranchableHistory(messages, positions);
    const repository = ExportedMessageRepository.fromBranchableArray(
      branchableMessages,
      { headId: messages.at(-1)?.id ?? null }
    );
    // The shared hook reconnects after loading; automatic resume appends
    // another assistant below the head and breaks the retry branch.
    return {
      repository: {
        ...repository,
        messages: restoreEditedBranches(repository.messages),
      },
      plan: restoredPlan,
    };
  }

  // `append` is intentionally a no-op: in the remote-thread-list flow, message
  // persistence is owned by the `runAgent` stream endpoint and message history
  // is reloaded via `load()`. Hooking `append` here would prematurely persist
  // draft attachments before the user actually submits the message, which
  // conflicts with the "upload-on-send" semantics. The runtime only requires
  // the method to exist so that composer actions (e.g. add attachment) do not
  // throw "appendMessage is not a function".
  async append(_item: ExportedMessageRepositoryItem): Promise<void> {
    return;
  }

  withFormat<TMessage, TStorageFormat extends Record<string, unknown>>(
    _formatAdapter: MessageFormatAdapter<TMessage, TStorageFormat>
  ): GenericThreadHistoryAdapter<TMessage> {
    return this as unknown as GenericThreadHistoryAdapter<TMessage>;
  }
}

// The runtime can keep loaded history after its per-thread adapter provider
// unmounts. Scope the cursor to the page's restoration reader instead.
const historyAdapters = new WeakMap<
  ConversationDetailReader,
  Map<string, RemoteConversationHistoryAdapter>
>();
const historyPagingListeners = new Set<() => void>();

export const getHistoryPagingAdapter = (
  scope: ConversationDetailReader | null,
  conversationId: string
) => scope && historyAdapters.get(scope)?.get(conversationId);

export function subscribeHistoryPaging(listener: () => void) {
  historyPagingListeners.add(listener);
  return () => historyPagingListeners.delete(listener);
}

function notifyHistoryPaging() {
  for (const listener of historyPagingListeners) listener();
}

const toRemoteThreadMetadata = (
  item: ConversationListItem
): RemoteThreadMetadata => {
  // Prefer the most recent activity timestamp; fall back to the creation time
  // so the thread list can always group by recency. The timestamp is passed
  // through the `custom` slot because the installed @assistant-ui/react
  // (0.14.15) does not yet thread `lastMessageAt` through the runtime state.
  const timestamp = item.last_activity_time ?? item.create_time;
  return {
    remoteId: String(item.conversation_id),
    status: "regular",
    title: item.conversation_title ?? "Untitled conversation",
    ...(timestamp || item.agent_id
      ? {
          custom: {
            ...(timestamp
              ? { lastMessageAt: new Date(timestamp).toISOString() }
              : {}),
            ...(item.agent_id ? { agentId: item.agent_id } : {}),
          },
        }
      : {}),
  };
};

const INITIAL_CONVERSATION_PAGE_SIZE = 30;

const parseConversationListOffset = (after: string | undefined): number => {
  if (after === undefined) return 0;

  const offset = Number(after);
  return Number.isSafeInteger(offset) &&
    offset >= 0 &&
    offset <= Number.MAX_SAFE_INTEGER - CONVERSATION_PAGE_SIZE
    ? offset
    : 0;
};

const createHistoryProvider = (
  loadDetail?: ConversationDetailReader
): FC<PropsWithChildren> => {
  const Provider: FC<PropsWithChildren> = ({ children }) => {
    const aui = useAui();

    const history = useMemo(
      () =>
        new RemoteConversationHistoryAdapter(
          () => aui.threadListItem.getState().remoteId,
          () => aui.threadListItem.initialize(),
          loadDetail
            ? () => {
                const id = aui.threadListItem.getState().remoteId;
                return id ? loadDetail(id) : Promise.resolve(undefined);
              }
            : undefined,
          loadDetail
        ),
      [aui]
    );

    const adapters = useMemo(() => ({ history }), [history]);

    return (
      <RuntimeAdapterProvider adapters={adapters}>
        {children}
      </RuntimeAdapterProvider>
    );
  };

  return Provider;
};

const createShareHistoryProvider = (
  snapshot: ApiConversationDetail
): FC<PropsWithChildren> => {
  const Provider: FC<PropsWithChildren> = ({ children }) => {
    const aui = useAui();
    const history = useMemo(
      () =>
        new RemoteConversationHistoryAdapter(
          () => aui.threadListItem.getState().remoteId,
          () => aui.threadListItem.initialize(),
          async () => snapshot
        ),
      [aui]
    );
    const adapters = useMemo(() => ({ history }), [history]);
    return (
      <RuntimeAdapterProvider adapters={adapters}>
        {children}
      </RuntimeAdapterProvider>
    );
  };
  return Provider;
};

/**
 * Creates a single, read-only thread adapter for a public new-chat share.
 * It deliberately reuses RemoteConversationHistoryAdapter so the snapshot is
 * reconstructed with the exact same Tool Call, Reasoning, source and
 * attachment mapping used by a normal historical conversation.
 */
export const createShareThreadListAdapter = (
  snapshot: ApiConversationDetail
): RemoteThreadListAdapter => {
  const remoteId = String(snapshot.conversation_id);
  const title =
    (snapshot as ApiConversationDetail & { conversation_title?: string })
      .conversation_title || "Shared conversation";
  const metadata: RemoteThreadMetadata = {
    remoteId,
    status: "regular",
    title,
  };

  return {
    unstable_Provider: createShareHistoryProvider(snapshot),
    async list(): Promise<RemoteThreadListResponse> {
      return { threads: [metadata] };
    },
    async initialize(): Promise<RemoteThreadInitializeResponse> {
      return { remoteId, externalId: remoteId };
    },
    async fetch(): Promise<RemoteThreadMetadata> {
      return metadata;
    },
    async rename(): Promise<void> {},
    async archive(): Promise<void> {},
    async unarchive(): Promise<void> {},
    async delete(): Promise<void> {},
    async generateTitle() {
      return createAssistantStream(() => {});
    },
  };
};

// ---------------------------------------------------------------------------
// Server conversation id registry
// ---------------------------------------------------------------------------
//
// Drafts retain their local remoteId in the runtime. The page records the
// backend conversation ID from the first agent/run response so adapter
// operations such as rename and delete can resolve a real server ID.
type ServerConversationIdState = {
  idsRef: MutableRefObject<Map<string, string>>;
  getActiveThreadId: () => string | undefined;
};

let serverConversationIdState: ServerConversationIdState | null = null;
const titleRequests = new Map<string, Promise<string>>();

export const generateConversationTitle = (
  conversationId: string,
  question: string
): Promise<string> => {
  const existingRequest = titleRequests.get(conversationId);
  if (existingRequest) return existingRequest;

  const request = conversationService
    .generateTitle({
      conversation_id: Number(conversationId),
      question,
    })
    .then((result) => {
      const title = typeof result === "string" ? result.trim() : "";
      if (!title) {
        throw new Error(
          `Title generation returned an empty title for conversation ${conversationId}.`
        );
      }
      return title;
    })
    .catch((error) => {
      titleRequests.delete(conversationId);
      throw error;
    });

  titleRequests.set(conversationId, request);
  return request;
};

export const setServerConversationIdState = (
  state: ServerConversationIdState | null
) => {
  serverConversationIdState = state;
};

let pendingThreadOperationId: string | undefined;

export const setPendingThreadOperationId = (threadId: string | undefined) => {
  pendingThreadOperationId = threadId;
};

const MAX_TITLE_WAIT_MS = 5_000;
const TITLE_POLL_INTERVAL_MS = 50;

const waitForServerConversationId = async (
  fallbackRemoteId: string
): Promise<string | null> => {
  const state = serverConversationIdState;
  if (!state) return fallbackRemoteId || null;

  const { idsRef, getActiveThreadId } = state;
  const startedAt = Date.now();

  const isValidConversationId = (value: string | undefined): value is string =>
    Boolean(value) && Number.isInteger(Number(value)) && Number(value) > 0;

  // Existing threads already have a server id in `remoteId`, which is more
  // reliable than the active-thread registry while the sidebar is switching.
  if (isValidConversationId(fallbackRemoteId)) return fallbackRemoteId;

  // New threads use a local draft ID until they are reloaded from the
  // backend. The sidebar captures the local ID before calling rename/delete,
  // because assistant-ui may switch the active thread as part of that action.
  const readNow = (): string | undefined => {
    if (pendingThreadOperationId) {
      const fromPendingThread = idsRef.current.get(pendingThreadOperationId);
      if (isValidConversationId(fromPendingThread)) return fromPendingThread;
    }

    const activeThreadId = getActiveThreadId();
    if (!activeThreadId) return undefined;
    const fromActiveThread = idsRef.current.get(activeThreadId);
    return isValidConversationId(fromActiveThread)
      ? fromActiveThread
      : undefined;
  };

  const immediate = readNow();
  if (immediate) return immediate;

  // Slow path: poll until `agent/run`'s response header callback lands the
  // server id in the ref, or we time out.
  // eslint-disable-next-line no-constant-condition
  while (true) {
    await new Promise((resolve) => setTimeout(resolve, TITLE_POLL_INTERVAL_MS));
    const next = readNow();
    if (next) return next;
    if (Date.now() - startedAt > MAX_TITLE_WAIT_MS) return null;
  }
};

function visibleHistory(
  items: ConversationListItem[],
  prefetchedIds: ReadonlySet<string>
): RemoteThreadMetadata[] {
  const seen = new Set<ConversationListItem["conversation_id"]>();
  const visible: RemoteThreadMetadata[] = [];
  for (const item of items) {
    const id = item.conversation_id;
    // Keep the first row in page order, including at overlapping page boundaries.
    if (seen.has(id) || prefetchedIds.has(String(id))) continue;
    seen.add(id);
    visible.push(toRemoteThreadMetadata(item));
  }
  return visible;
}

export const createConversationThreadListAdapter = (
  conversationType: "agent_chat" | "workbench",
  pinStorageKey?: string,
  loadPins: () => Promise<WorkbenchPins> = () =>
    conversationService.getWorkbenchPins(),
  onDeleted?: (conversationId: number) => Promise<void>,
  detailLoader?: import("@/types/conversation").ConversationDetailLoader
): RemoteThreadListAdapter => {
  const prefetchedConversationIds = new Set<string>();
  let loadedCount = INITIAL_CONVERSATION_PAGE_SIZE;
  let generation = 0;

  function unlistedPins(
    items: ConversationListItem[],
    pins: WorkbenchPins
  ): RemoteThreadMetadata[] {
    const loadedIds = new Set(
      items.map((item) => String(item.conversation_id))
    );
    return pins.items
      .filter(
        (item) =>
          (item.conversation_type ?? "workbench") === conversationType &&
          !loadedIds.has(String(item.conversation_id))
      )
      .map(toRemoteThreadMetadata);
  }

  return {
    unstable_Provider: createHistoryProvider(detailLoader?.load),

    async list({ after } = {}): Promise<RemoteThreadListResponse> {
      const currentGeneration = after === undefined ? ++generation : generation;
      if (conversationType === "agent_chat") {
        // Agent-chat history is fetched by Agent group and per-group cursors.
        return { threads: [] };
      }
      const { todayStartMs, weekStartMs } = getConversationDateBoundaries();
      const keyset = after?.startsWith("activity:")
        ? after.slice(9)
        : undefined;
      let offset = keyset ? 0 : parseConversationListOffset(after);
      let cursor = keyset;
      let remaining =
        after === undefined
          ? Math.max(INITIAL_CONVERSATION_PAGE_SIZE, loadedCount)
          : CONVERSATION_PAGE_SIZE;
      let data: ConversationListPage | undefined;
      const items: ConversationListItem[] = [];
      let nextCursor: string | undefined;
      while (remaining > 0) {
        const limit = Math.min(100, remaining);
        data = await conversationService.getList({
          offset,
          limit,
          todayStartMs,
          weekStartMs,
          conversationType,
          ...(cursor ? { cursor } : {}),
        });
        if (currentGeneration !== generation) return { threads: [] };
        items.push(...data.items);
        offset += data.items.length;
        nextCursor = data.next_cursor
          ? `activity:${data.next_cursor}`
          : data.next_cursor === undefined && offset < data.metadata.total
            ? String(offset)
            : undefined;
        remaining -= limit;
        if (!nextCursor || !data.items.length) break;
        cursor = nextCursor.startsWith("activity:")
          ? nextCursor.slice(9)
          : undefined;
        if (cursor) offset = 0;
      }
      if (after === undefined) loadedCount = items.length;
      else loadedCount += items.length;

      let pinnedMetadata: RemoteThreadMetadata[] = [];
      if (after === undefined) {
        prefetchedConversationIds.clear();
        if (pinStorageKey) {
          try {
            const pins = await loadPins();
            if (currentGeneration !== generation) return { threads: [] };
            // Apply the pin snapshot and publish this generation in the same turn.
            pinnedMetadata = unlistedPins(items, pins);
            for (const item of pinnedMetadata) {
              prefetchedConversationIds.add(item.remoteId);
            }
          } catch (error) {
            // Pin availability must not block ordinary conversation history.
            log.error("Failed to preload Workbench pins", error);
          }
        }
      }
      return {
        threads: [
          ...visibleHistory(items, prefetchedConversationIds),
          ...pinnedMetadata,
        ],
        nextCursor,
      };
    },

    async initialize(
      _threadId: string
    ): Promise<RemoteThreadInitializeResponse> {
      // Conversation creation is now handled lazily by `POST /api/agent/run`:
      // when the request omits `conversation_id`, the backend auto-creates the
      // conversation and returns the new id via the `conversation_id` response
      // header. The remote-chat-model-adapter forwards that id back to the page
      // state, which then rebinds it as `runConfig.custom.threadId` for later
      // messages in the same thread.
      //
      // We intentionally do NOT call `conversationService.create()` here —
      // doing so would create a second, empty conversation that the agent
      // run never reuses (see commit history for details).
      //
      return {
        // The runtime reconciles threads by remote ID, including empty IDs.
        // Give every unsent draft its own identity until the first send.
        remoteId:
          conversationType === "workbench"
            ? `workbench-draft:${_threadId}`
            : `agent-draft:${_threadId}`,
        externalId: "",
      };
    },

    // New conversations do not have a backend ID until their first agent run.
    // Accept metadata updates so assistant-ui can retain the selected agent in
    // its local thread state while users switch between conversations.
    async updateCustom(
      _remoteId: string,
      _custom: Record<string, unknown> | undefined
    ): Promise<void> {
      return;
    },

    async rename(remoteId: string, newTitle: string): Promise<void> {
      const candidateId = await waitForServerConversationId(remoteId);
      const conversationId = Number(candidateId);
      if (
        !candidateId ||
        !Number.isInteger(conversationId) ||
        conversationId <= 0
      ) {
        throw new Error(
          "Cannot rename a conversation without a backend conversation ID."
        );
      }
      await conversationService.rename(conversationId, newTitle);
      detailLoader?.invalidate(String(conversationId));
    },

    // The backend currently has no archive/unarchive endpoints, so these are
    // intentionally no-ops. Keeping the implementations lets the runtime call
    // them safely (e.g. from sidebar actions) without crashing the page.
    async archive(_remoteId: string): Promise<void> {
      log.warn(
        "[adapter] archive is not supported by the backend yet; ignoring."
      );
    },

    async unarchive(_remoteId: string): Promise<void> {
      log.warn(
        "[adapter] unarchive is not supported by the backend yet; ignoring."
      );
    },

    async delete(remoteId: string): Promise<void> {
      const candidateId = await waitForServerConversationId(remoteId);
      const conversationId = Number(candidateId);
      if (
        !candidateId ||
        !Number.isInteger(conversationId) ||
        conversationId <= 0
      ) {
        throw new Error(
          "Cannot delete a conversation without a backend conversation ID."
        );
      }
      await conversationService.delete(conversationId);
      await onDeleted?.(conversationId);
    },

    async fetch(threadId: string): Promise<RemoteThreadMetadata> {
      const detail = await (detailLoader?.load ?? conversationService.getById)(
        threadId
      );
      const lastActivityTime =
        conversationType === "agent_chat"
          ? detail.last_activity_time
          : undefined;

      return toRemoteThreadMetadata({
        conversation_id: Number(detail.conversation_id),
        conversation_title:
          detail.conversation_title ?? "Untitled conversation",
        agent_id: detail.agent_id,
        create_time: detail.create_time,
        update_time: lastActivityTime ?? detail.create_time,
        ...(lastActivityTime === undefined
          ? {}
          : { last_activity_time: lastActivityTime }),
      });
    },

    async generateTitle(_remoteId, _messages) {
      // Title generation is initiated by the page after agent/run returns the
      // real backend conversation ID. This avoids racing the first run.
      return createAssistantStream(() => {});
    },
  };
};

export const conversationThreadListAdapter =
  createConversationThreadListAdapter("agent_chat");

export const workbenchConversationThreadListAdapter =
  createConversationThreadListAdapter("workbench");
