// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import {
  EvolutionConversation,
  EvolutionSwitch,
  ReplyActions,
} from "@/components/evolution/Conversation";
import { useMessageSources } from "../ui/message-sources";

import { useConversationModelControls } from "@/features/model-controls/useConversationModelControls";
import { useConversationModelThreadKey } from "@/features/model-controls/ConversationModelControlsProvider";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";

import type { SourceAttributes } from "@/types/source";

import {
  createElement,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FC,
  type ReactElement,
  type ReactNode,
  type RefObject,
} from "react";
import type { CompleteAttachment } from "@assistant-ui/react";
import { useTranslation } from "react-i18next";
import { MarkdownText, MessageFilesContext } from "../ui/markdown-text";
import { UserMessageBubble } from "@/components/interaction/user-message-bubble";
import { UserMessageEditComposer } from "../components/user-message-edit-composer";
import {
  ThreadMessageRenderProvider,
  threadMessageRenderers,
} from "./thread-message-renderers";
import { ClarificationMessageCard } from "../components/clarification-message-card";
import { Reasoning, GroupReasoningTrigger } from "../ui/reasoning";
import { ExecutionCodeBlock } from "../ui/execution-code-block";
import { SubAgentContainer } from "../ui/subagent";
import { TooltipIconButton } from "../ui/tooltip-icon-button";
import { ReadAloudButton, ReadAloudProvider } from "./read-aloud";
import { Composer, type ChatMode, type ComposerInputTools } from "./composer";
import { AgentWelcome } from "@/components/agent/agent-welcome";
import { TextSuggestion } from "@/components/agent/agent-suggestion";
import type { AgentSuggestionItem } from "@/types/agentSuggestion";
import { NewChatWelcomeBackdrop } from "./newchat-welcome-backdrop";
import { deriveWelcomeSuggestions } from "./welcome-suggestions";
import newChatStyles from "./newchat-design.module.css";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  ActionBarMorePrimitive,
  ActionBarPrimitive,
  AssistantRuntimeProvider,
  AuiIf,
  ErrorPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  type ThreadMessage,
  useAui,
  useAuiState,
  useLocalRuntime,
} from "@assistant-ui/react";
import { SourcesPanel } from "../ui/sources-panel";
import { ConversationArtifactsPanel } from "../ui/artifacts-panel";
import {
  ConversationIdMenuItem,
  ConversationToolbar,
} from "./conversation-toolbar";
import { ConversationArtifactsEntryProvider } from "../ui/conversation-artifacts-context";
import { QuestionDirectoryRail } from "../ui/question-directory-rail";
import { useAutoArtifactPreview } from "../components/use-auto-artifact-preview";
import { ArtifactDocumentPanel } from "../components/artifact-document-panel";
import { markFileWithExistingUpload } from "../adapter/attachment-adapter";
import {
  fetchArtifactFile,
  useConversationArtifacts,
  type ArtifactAttachmentLike,
  type ConversationArtifact,
} from "../utils/conversation-artifacts";
import { MessageAnnotationBubble } from "./message-annotation-bubble";
import { MessageAnnotationCards } from "./message-annotation-cards";
import { ViewportScrollRescue } from "./viewport-scroll-rescue";
import { OlderConversationHistory } from "./older-conversation-history";
import {
  QuestionReplyPreview,
  useConversationQuestionDirectory,
  useQuestionHistoryWindow,
  type HistoryWindowDirection,
} from "./conversation-question-directory";
import { RemoteConversationHistoryAdapter } from "../adapter/conversation-thread-list-adapter";
import {
  createMessageAnnotation,
  MESSAGE_ANNOTATION_COMMENT_MAX,
  MESSAGE_ANNOTATION_MAX_COUNT,
  type MessageAnnotation,
  type MessageAnnotationDraft,
  type MessageAnnotationsControl,
} from "../utils/message-annotations";
import {
  findMessageElement,
  mergeQuestionDirectory,
  questionDirectoryId,
  scrollThreadToMessage,
  useActiveQuestionId,
  useQuestionDirectory,
  type QuestionDirectoryEntry,
} from "../utils/question-directory";
import {
  SourcesPanelProvider,
  useSourcesPanel,
  useSourcesPanelState,
  type SourcesPanelSelection,
} from "../ui/sources-panel-context";
import {
  CheckIcon,
  ChevronDownIcon,
  CopyIcon,
  DownloadIcon,
  FileTextIcon,
  LoaderCircleIcon,
  ImageIcon,
  MoreHorizontalIcon,
  RefreshCwIcon,
  ArrowLeft,
  ArrowDownIcon,
  AlertTriangleIcon,
  PencilIcon,
  Share2Icon,
  XCircleIcon,
  XIcon,
} from "lucide-react";
import { message } from "antd";
import log from "@/lib/logger";
import type { Agent, PublishedAgent } from "@/types/agentConfig";
import { getConversationResourceLimitMessage } from "@/const/errorMessageI18n";
import { getAgentIcon } from "@/lib/chat/agentIconUtils";
import { useModelList } from "@/hooks/model/useModelList";
import {
  deriveModelOptions,
  type ModelSelectionScope,
} from "@/features/workbench/modelOptions";
import type { ModelOption } from "../ui/model-selector";
import AutomationProposalMessage from "@/features/agentAutomation/components/AutomationProposalMessage";
import type { AgentAutomationProposalData } from "@/types/agentAutomation";
import {
  AssistantMessageAttachments,
  UserMessageAttachments,
} from "../ui/attachment";
import { DirectiveText, SkillDirectiveText } from "../ui/directive-text";
import { QuoteBlock } from "../ui/quote";
import { BranchPicker } from "../ui/branch-picker";
import { getCreationRetryTarget } from "@/features/workbench/creationRetry";
import { getConversationRetryTarget } from "@/lib/conversationRetry";
import { DotMatrix } from "../ui/dot-matrix";
import { TurnMetrics } from "../ui/turn-metrics";
import { ToolFallback } from "../ui/tool-fallback";
import { ToolRecommendations } from "../ui/tool-recommendations";
import { AgentDraftCard } from "../ui/agent-draft-card";
import { AgentCreationResultCard } from "@/features/workbench/components/CreationResultCards";
import { RequirementClarificationCard } from "../ui/requirement-clarification-card";
import { PromptGenerationCard } from "../ui/prompt-generation-card";
import { findRequirementSubmission } from "../ui/requirement-clarification-history";
import { findSubmittedResourceRefs } from "../ui/nl2agent-unified-draft";
import { InstalledResourceBindingCard } from "../ui/installed-resource-binding-card";
import { SuggestedResourceInstallationCard } from "../ui/suggested-resource-installation-card";
import {
  ToolGroupContent,
  ToolGroupRoot,
  ToolGroupTrigger,
} from "../ui/tool-group";
import {
  INDEPENDENT_AIDP_THUMBNAIL_PART,
  skillFileUploadsRegistry,
  type Nl2aMessage,
  type Nl2SkillFileCardData,
  type VerificationContent,
} from "../adapter/remote-chat-model-adapter";

type HistorySummaryData = {
  status?: "compacting" | "ready" | "accepted";
  summary?: { markdown?: string } | string;
  covered_through_message_id?: number;
  history_tokens_before?: number;
  history_tokens_after?: number;
};

const HistorySummaryCard: FC<{ data: HistorySummaryData }> = ({ data }) => {
  const { t, i18n } = useTranslation();
  if (data.status === "compacting") {
    return (
      <div className="my-2 flex items-center gap-2 rounded-lg border bg-muted/40 px-3 py-2 text-sm text-muted-foreground">
        <LoaderCircleIcon className="size-4 animate-spin" aria-hidden="true" />
        {t("taskWindow.historySummary.compacting")}
      </div>
    );
  }
  const markdown =
    typeof data.summary === "string"
      ? data.summary
      : data.summary?.markdown || "";
  if (!markdown) return null;
  const before = data.history_tokens_before;
  const after = data.history_tokens_after;
  const hasCompressionEstimate =
    typeof before === "number" &&
    typeof after === "number" &&
    Number.isSafeInteger(before) &&
    Number.isSafeInteger(after) &&
    after >= 0 &&
    before > after;
  const numberFormat = new Intl.NumberFormat(i18n.language);
  return (
    <details className="group/history-summary my-2 rounded-lg border bg-muted/30 px-3 py-2 text-sm">
      <summary className="flex cursor-pointer list-none flex-wrap items-center gap-x-2 gap-y-1 font-medium [&::-webkit-details-marker]:hidden">
        <FileTextIcon className="size-4 shrink-0" aria-hidden="true" />
        {t("taskWindow.historySummary.title")}
        {typeof data.covered_through_message_id === "number" && (
          <span className="text-xs font-normal text-muted-foreground">
            {t("taskWindow.historySummary.coveredThrough", {
              id: data.covered_through_message_id,
            })}
          </span>
        )}
        <span className="ml-auto flex items-center gap-2 text-muted-foreground">
          {hasCompressionEstimate && (
            <span className="text-right text-xs tabular-nums">
              {t("taskWindow.historySummary.compressionEstimate", {
                before: numberFormat.format(before),
                after: numberFormat.format(after),
                percent: new Intl.NumberFormat(i18n.language, {
                  style: "percent",
                  maximumFractionDigits: 1,
                }).format((before - after) / before),
              })}
            </span>
          )}
          <ChevronDownIcon
            className="size-4 shrink-0 group-open/history-summary:rotate-180 motion-safe:transition-transform"
            aria-hidden="true"
          />
        </span>
      </summary>
      <div className="mt-3 whitespace-pre-wrap border-t pt-3 text-muted-foreground">
        {markdown}
      </div>
    </details>
  );
};
import {
  formatMessageDate,
  formatMessageTime,
  shouldShowDateSeparator,
} from "@/lib/messageDate";
import { VerificationPanel } from "../ui/verification-panel";
import { cn } from "@/lib/utils";
import { AuthenticatedImage } from "../ui/authenticated-image";
import { copyToClipboard } from "@/lib/clipboard";
import { formatWarningText } from "@/lib/warningText";
import { useConversationShare } from "./use-conversation-share";
import { ConversationShareContext } from "./conversation-share-context";
import { ConversationShareFooter } from "./conversation-share-footer";
import { ConversationShareMenuItem } from "./conversation-share-menu-item";
import { ConversationBranchContext } from "./conversation-branch-context";
import { ConversationBranchMenuItem } from "./conversation-branch-menu-item";
import { computeBranchTurnIndex } from "../utils/conversation-branch";
import { conversationService } from "@/services/conversationService";
import type {
  ConversationKnowledgeScope,
  KnowledgeCapabilities,
  KnowledgeScopeEffectivePreview,
} from "@/types/knowledgeScope";
import { SkillFileCard } from "../ui/skill-file-card";
import type { SkillFileContent } from "@/types/skill";

export type WelcomeSuggestion = AgentSuggestionItem;

export interface ThreadProps {
  agent: Agent | PublishedAgent;
  generatedTitle?: string;
  welcomeTitle?: string;
  welcomeSuggestions?: readonly WelcomeSuggestion[];
  welcomeContent?: ReactNode;
  conversationId?: number;
  firstTurnPending?: "local" | "restoring";
  modelPreferenceConversationId?: number;
  newChatDesign?: boolean;
  onBack?: () => void;
  selectedModelId?: string;
  onModelChange?: (modelId: string) => void;
  chatMode: ChatMode;
  onChatModeChange?: (mode: ChatMode) => void;
  showModelSelector?: boolean;
  modelSelectionScope?: ModelSelectionScope;
  showConversationTitle?: boolean;
  showAgentCreationResult?: boolean;
  inputTools?: ComposerInputTools;
  knowledgeScope?: ConversationKnowledgeScope | null;
  knowledgePreview?: KnowledgeScopeEffectivePreview | null;
  knowledgeCapabilities?: KnowledgeCapabilities | null;
  onKnowledgeScopeChange?: (
    scope: ConversationKnowledgeScope | null,
    preview?: KnowledgeScopeEffectivePreview | null
  ) => Promise<void> | void;
  variant?: "default" | "embedded";
  skillFiles?: readonly SkillFileContent[];
  onSkillFileSelect?: (path: string) => void;
  runtimeMetadata?: Record<string, unknown>;
  onRuntimeMetadataChange?: (value: Record<string, unknown>) => void;
  readOnly?: boolean;
  readOnlyReason?: string;
  showComposer?: boolean;
  configurationLayout?: boolean;
  debugLayout?: boolean;
  onSourcesPanelOpen?: () => void;
  sourcesPanelCloseEpoch?: number;
  emptyFooterContent?: ReactNode;
  footerContent?: ReactNode;
  interactionContent?: ReactNode;
  workbenchPresentation?: import("@/features/workbench/types").WorkbenchComposerPresentation;
  workbenchResources?: import("@/features/workbench/types").WorkbenchResourceControls;
  onOpenWorkbenchSkillPicker?: () => void;
}

/**
 * Derives ModelOption[] from agent.model_ids and agent.model_names.
 * Falls back to model_name for single model scenarios.
 */
const useAgentModels = (
  agent: Agent | PublishedAgent,
  scope: ModelSelectionScope
): readonly ModelOption[] => {
  const { models: availableModels } = useModelList();

  return useMemo(
    () => deriveModelOptions(agent, availableModels, scope),
    [agent, availableModels, scope]
  );
};

export const Thread: FC<ThreadProps> = ({
  agent,
  generatedTitle,
  welcomeTitle,
  welcomeSuggestions,
  welcomeContent,
  conversationId,
  firstTurnPending,
  modelPreferenceConversationId = conversationId,
  newChatDesign = false,
  onBack,
  selectedModelId,
  onModelChange,
  chatMode,
  onChatModeChange,
  showModelSelector = true,
  modelSelectionScope = "agent",
  showConversationTitle = true,
  showAgentCreationResult = true,
  inputTools,
  knowledgeScope = null,
  knowledgePreview = null,
  knowledgeCapabilities = null,
  onKnowledgeScopeChange,
  variant = "default",
  skillFiles,
  onSkillFileSelect,
  runtimeMetadata = {},
  onRuntimeMetadataChange,
  readOnly = false,
  readOnlyReason,
  showComposer = true,
  configurationLayout = false,
  debugLayout = false,
  onSourcesPanelOpen,
  sourcesPanelCloseEpoch,
  emptyFooterContent,
  footerContent,
  interactionContent,
  workbenchPresentation,
  workbenchResources,
  onOpenWorkbenchSkillPicker,
}) => {
  const { t } = useTranslation();
  const models = useAgentModels(agent, modelSelectionScope);
  const threadKey = useAuiState((state) => state.threads.mainThreadId);
  const remoteThreadKey = useAuiState(
    (state) =>
      state.threads.threadItems.find(
        (item) => item.id === state.threads.mainThreadId
      )?.remoteId
  );
  const modelThreadKey = useConversationModelThreadKey(
    threadKey,
    remoteThreadKey
  );
  const { user } = useAuthorizationContext();
  const isRunning = useAuiState((s) => s.thread.isRunning);
  const controls = useConversationModelControls(
    models,
    `${user?.tenantId ?? ""}:${user?.id ?? ""}:${agent.id}:${modelThreadKey}`,
    selectedModelId,
    onModelChange ? (selectedModelId ?? "") : undefined,
    modelPreferenceConversationId,
    firstTurnPending,
    modelThreadKey,
    isRunning
  );
  const effectiveSelectedModelId = onModelChange
    ? (selectedModelId ?? "")
    : controls.selectedModelId;
  const hasSelectedModel = models.some((model) => model.id === effectiveSelectedModelId);
  const modelIsValid = hasSelectedModel && controls.modelReady;
  const handleModelChange = (id: string) => {
    controls.onModelChange(id);
    onModelChange?.(id);
  };

  const messages = useAuiState((s) => s.thread.messages);
  // Conversation-wide agent-generated files feed the trailing "view all
  // artifacts" entry on each assistant message and the side panel it opens.
  // Computed here so the entry and the panel share one aggregation pass over
  // the thread messages.
  const conversationArtifacts = useConversationArtifacts(messages);
  // Conversation-wide user questions feed the question directory entry at the
  // top of the thread. Same single-pass pattern as the artifacts aggregation.
  const questionDirectory = useQuestionDirectory(messages);
  const [artifactsOpen, setArtifactsOpen] = useState(false);
  const currentThreadTitle = useAuiState((s) => {
    const currentThread = s.threads.threadItems.find(
      (item) => item.id === s.threads.mainThreadId
    );
    return currentThread?.title;
  });
  const hasMessages = messages.length > 0;
  const displayName = agent.display_name || agent.name;
  const conversationTitle =
    generatedTitle?.trim() ||
    currentThreadTitle?.trim() ||
    t("chat.thread.newChat");
  const threadId = useAuiState((state) => state.threads.mainThreadId);
  const isLoading = useAuiState((state) => state.thread.isLoading);
  const {
    isShareMode,
    selectedShareMessageIds,
    backendMessageIdsByAuiId,
    isCreatingShare,
    manualShareUrl,
    setManualShareUrl,
    enterShareMode,
    leaveShareMode,
    toggleShareMessage,
    toggleShareAll,
    createShare,
    disabled: shareDisabled,
  } = useConversationShare({
    conversationId,
    threadId,
    messages,
    isRunning,
    isLoading,
    readOnly,
  });

  const artifactPreview = useAutoArtifactPreview({
    scopeKey: threadId,
    artifacts: conversationArtifacts,
    isRunning,
    isLoading,
    enabled: !readOnly && !isShareMode && !configurationLayout && !debugLayout,
  });
  const openArtifactsPanel = useCallback(() => {
    artifactPreview.close();
    setArtifactsOpen(true);
  }, [artifactPreview.close]);

  const aui = useAui();
  const [isBranching, setIsBranching] = useState(false);
  const branchDisabled =
    !conversationId || readOnly || isRunning || isLoading || isBranching;

  // Branch the conversation into a new chat that keeps every turn up to and
  // including the one the selected assistant message answers, then switch to
  // the branched thread. The original conversation stays untouched.
  const branchFromMessage = useCallback(
    (assistantMessageId: string, answerIndex: number) => {
      if (!conversationId || branchDisabled) return;
      const turnIndex = computeBranchTurnIndex(messages, assistantMessageId);
      if (turnIndex === null) {
        message.error(t("chat.thread.branchConversationFailed"));
        return;
      }
      const firstUser = messages.find((item) => item.role === "user");
      const firstUserMessageId =
        firstUser && /^[1-9]\d*$/.test(firstUser.id)
          ? Number(firstUser.id)
          : undefined;
      setIsBranching(true);
      conversationService
        .branch(
          conversationId, turnIndex, assistantMessageId, answerIndex,
          firstUserMessageId
        )
        .then(async (data) => {
          const newConversationId = Number(data?.conversation_id);
          if (!Number.isInteger(newConversationId) || newConversationId <= 0) {
            throw new Error("Invalid branch response");
          }
          await aui.threads.switchToThread(String(newConversationId));
          await aui.threads.reload();
          message.success(t("chat.thread.branchConversationSuccess"));
        })
        .catch((error) => {
          log.error("[Thread] Failed to branch conversation:", error);
          message.error(t("chat.thread.branchConversationFailed"));
        })
        .finally(() => setIsBranching(false));
    },
    [aui, branchDisabled, conversationId, messages, t]
  );

  const branchContextValue = useMemo(
    () => ({ disabled: branchDisabled, branchFromMessage }),
    [branchDisabled, branchFromMessage]
  );

  // Reply annotations ("add to chat") attach to the next outgoing message.
  // State lives at the Thread level so the selection bubble, the composer
  // chip and the send flow share one source of truth. The source excerpt is
  // captured when the annotation is created so it keeps referencing the reply
  // content the user saw when selecting.
  const [messageAnnotations, setMessageAnnotations] = useState<
    MessageAnnotation[]
  >([]);
  // Pending annotations belong to the active thread: switching threads resets
  // them during render (the same keyed-state pattern the composer uses for
  // the knowledge modal) so they never leak across conversations.
  const [annotationThreadId, setAnnotationThreadId] = useState(threadId);
  if (annotationThreadId !== threadId) {
    setAnnotationThreadId(threadId);
    setMessageAnnotations([]);
  }

  const addMessageAnnotation = useCallback(
    (draft: MessageAnnotationDraft) => {
      setMessageAnnotations((current) => {
        // Cap matches the backend limit; the excess annotation would be
        // silently dropped by the request-time normalization anyway.
        if (current.length >= MESSAGE_ANNOTATION_MAX_COUNT) {
          message.warning(
            t("chat.annotation.maxCountReached", {
              maxCount: MESSAGE_ANNOTATION_MAX_COUNT,
            })
          );
          return current;
        }
        return [
          ...current,
          createMessageAnnotation(draft, messages, crypto.randomUUID()),
        ];
      });
    },
    // `message` is a module-level antd import, not a reactive value.
    [messages, t]
  );
  const updateMessageAnnotationComment = useCallback(
    (id: string, comment: string) => {
      setMessageAnnotations((current) =>
        current.map((annotation) =>
          annotation.id === id
            ? {
                ...annotation,
                comment:
                  comment.trim().slice(0, MESSAGE_ANNOTATION_COMMENT_MAX) ||
                  undefined,
              }
            : annotation
        )
      );
    },
    []
  );
  const removeMessageAnnotation = useCallback((id: string) => {
    setMessageAnnotations((current) =>
      current.filter((annotation) => annotation.id !== id)
    );
  }, []);
  const clearMessageAnnotations = useCallback(() => {
    setMessageAnnotations([]);
  }, []);

  const messageAnnotationsControl = useMemo<MessageAnnotationsControl>(
    () => ({
      annotations: messageAnnotations,
      addAnnotation: addMessageAnnotation,
      updateAnnotationComment: updateMessageAnnotationComment,
      removeAnnotation: removeMessageAnnotation,
      clearAnnotations: clearMessageAnnotations,
      // Consumed annotations attach to exactly one outgoing message; the
      // composer invokes this once the run has accepted them.
      consumeAnnotations: clearMessageAnnotations,
    }),
    [
      messageAnnotations,
      addMessageAnnotation,
      updateMessageAnnotationComment,
      removeMessageAnnotation,
      clearMessageAnnotations,
    ]
  );

  // Sources panel state lives at the Thread level so the right-hand panel and
  // each `group-source` button share a single source of truth. The selection
  // carries the snapshot of sources/images for the group that opened it,
  // letting the panel render even if the original message parts change.
  const panelContextValue = useSourcesPanelState(
    onSourcesPanelOpen,
    sourcesPanelCloseEpoch
  );
  const { selection, close } = panelContextValue;

  return (
    <ConversationShareContext.Provider
      value={{ disabled: shareDisabled, shareTurn: enterShareMode }}
    >
      <ConversationBranchContext.Provider value={branchContextValue}>
        <SourcesPanelProvider value={panelContextValue}>
          <ConversationArtifactsEntryProvider
            count={conversationArtifacts.length}
            open={openArtifactsPanel}
          >
            <ThreadView
              agent={agent}
              welcomeTitle={welcomeTitle}
              welcomeSuggestions={welcomeSuggestions}
              welcomeContent={welcomeContent}
              onBack={onBack}
              models={models}
              selectedModelId={hasSelectedModel ? effectiveSelectedModelId : ""}
              onModelChange={handleModelChange}
              confirmModelSelection={controls.confirmModelSelection}
              chatMode={chatMode}
              onChatModeChange={onChatModeChange}
              showModelSelector={showModelSelector}
              showConversationTitle={showConversationTitle}
              showAgentCreationResult={showAgentCreationResult}
              inputTools={inputTools}
              knowledgeScope={knowledgeScope}
              knowledgePreview={knowledgePreview}
              knowledgeCapabilities={knowledgeCapabilities}
              onKnowledgeScopeChange={onKnowledgeScopeChange}
              variant={variant}
              skillFiles={skillFiles}
              onSkillFileSelect={onSkillFileSelect}
              runtimeMetadata={runtimeMetadata}
              onRuntimeMetadataChange={onRuntimeMetadataChange}
              readOnly={readOnly || (showModelSelector && !modelIsValid)}
              sendDisabled={showModelSelector && !controls.canSend}
              onModelMenuOpenChange={controls.onMenuOpenChange}
              // Running already locks model changes. Keep the stop button enabled.
              modelSelectionDisabled={readOnly || (!!firstTurnPending && !isRunning)}
              readOnlyReason={
                readOnlyReason ??
                (showModelSelector ? controls.error : undefined)
              }
              showComposer={showComposer}
              configurationLayout={configurationLayout}
              debugLayout={debugLayout}
              emptyFooterContent={emptyFooterContent}
              footerContent={footerContent}
              interactionContent={interactionContent}
              workbenchPresentation={workbenchPresentation}
              workbenchResources={workbenchResources}
              onOpenWorkbenchSkillPicker={onOpenWorkbenchSkillPicker}
              hasMessages={hasMessages}
              displayName={displayName}
              conversationTitle={conversationTitle}
              conversationId={conversationId}
              modelPreferenceConversationId={firstTurnPending ? undefined : modelPreferenceConversationId}
              newChatDesign={newChatDesign}
              isRunning={isRunning}
              isShareMode={isShareMode}
              selectedShareMessageIds={selectedShareMessageIds}
              backendMessageIdsByAuiId={backendMessageIdsByAuiId}
              isCreatingShare={isCreatingShare}
              onEnterShareMode={() => void enterShareMode()}
              onLeaveShareMode={leaveShareMode}
              onToggleShareAll={toggleShareAll}
              onToggleShareMessage={toggleShareMessage}
              onCreateShare={createShare}
              selection={selection}
              onPanelClose={close}
              conversationArtifacts={conversationArtifacts}
              artifactPreview={artifactPreview}
              artifactsOpen={artifactsOpen}
              onArtifactsOpenChange={setArtifactsOpen}
              questionDirectory={questionDirectory}
              messageAnnotations={messageAnnotationsControl}
            />
          </ConversationArtifactsEntryProvider>
          <Dialog
            open={Boolean(manualShareUrl)}
            onOpenChange={(open) => !open && setManualShareUrl(null)}
          >
            <DialogContent className="max-w-lg">
              <DialogHeader>
                <DialogTitle>
                  {t("chatInterface.shareLinkReady", "分享链接已生成")}
                </DialogTitle>
                <DialogDescription>
                  {t(
                    "chatInterface.shareCreatedCopyFailed",
                    "分享链接已创建，但当前环境无法自动复制"
                  )}
                </DialogDescription>
              </DialogHeader>
              <input
                value={manualShareUrl ?? ""}
                readOnly
                onFocus={(event) => event.currentTarget.select()}
                className="w-full rounded-md border bg-muted/30 px-3 py-2 text-sm"
              />
              <DialogFooter>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setManualShareUrl(null)}
                >
                  {t("common.close", "关闭")}
                </Button>
                <Button
                  type="button"
                  onClick={async () => {
                    if (!manualShareUrl) return;
                    try {
                      await copyToClipboard(manualShareUrl);
                      message.success(
                        t("chatInterface.shareLinkCopied", "分享链接已复制")
                      );
                      setManualShareUrl(null);
                    } catch {
                      message.warning(
                        t(
                          "chatInterface.shareManualCopyRequired",
                          "请手动复制链接"
                        )
                      );
                    }
                  }}
                >
                  {t("chatInterface.copyShareLink", "复制链接")}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        </SourcesPanelProvider>
      </ConversationBranchContext.Provider>
    </ConversationShareContext.Provider>
  );
};

interface ThreadViewProps {
  agent: Agent | PublishedAgent;
  welcomeTitle?: string;
  welcomeSuggestions?: readonly WelcomeSuggestion[];
  welcomeContent?: ReactNode;
  onBack?: () => void;
  models: readonly ModelOption[];
  selectedModelId?: string;
  onModelChange?: (modelId: string) => void;
  confirmModelSelection?: (id: number, modelId: number | undefined) => Promise<void>;
  chatMode: ChatMode;
  onChatModeChange?: (mode: ChatMode) => void;
  showModelSelector: boolean;
  showConversationTitle: boolean;
  showAgentCreationResult: boolean;
  inputTools?: ComposerInputTools;
  knowledgeScope: ConversationKnowledgeScope | null;
  knowledgePreview: KnowledgeScopeEffectivePreview | null;
  knowledgeCapabilities: KnowledgeCapabilities | null;
  onKnowledgeScopeChange?: (
    scope: ConversationKnowledgeScope | null,
    preview?: KnowledgeScopeEffectivePreview | null
  ) => Promise<void> | void;
  hasMessages: boolean;
  displayName: string;
  conversationTitle: string;
  conversationId?: number;
  modelPreferenceConversationId?: number;
  newChatDesign?: boolean;
  isRunning: boolean;
  isShareMode: boolean;
  selectedShareMessageIds: Set<number>;
  backendMessageIdsByAuiId: Map<string, number>;
  isCreatingShare: boolean;
  onEnterShareMode: () => void;
  onLeaveShareMode: () => void;
  onToggleShareAll: () => void;
  onToggleShareMessage: (messageId: number) => void;
  onCreateShare: () => void;
  selection: SourcesPanelSelection | null;
  onPanelClose: () => void;
  conversationArtifacts: ConversationArtifact[];
  artifactPreview: ReturnType<typeof useAutoArtifactPreview>;
  artifactsOpen: boolean;
  onArtifactsOpenChange: (open: boolean) => void;
  questionDirectory: QuestionDirectoryEntry[];
  messageAnnotations: MessageAnnotationsControl;
  variant: "default" | "embedded";
  skillFiles?: readonly SkillFileContent[];
  onSkillFileSelect?: (path: string) => void;
  runtimeMetadata: Record<string, unknown>;
  onRuntimeMetadataChange?: (value: Record<string, unknown>) => void;
  readOnly: boolean;
  sendDisabled?: boolean;
  onModelMenuOpenChange?: (open: boolean) => void;
  modelSelectionDisabled?: boolean;
  readOnlyReason?: string;
  showComposer: boolean;
  configurationLayout: boolean;
  debugLayout: boolean;
  emptyFooterContent?: ReactNode;
  footerContent?: ReactNode;
  interactionContent?: ReactNode;
  workbenchPresentation?: import("@/features/workbench/types").WorkbenchComposerPresentation;
  workbenchResources?: import("@/features/workbench/types").WorkbenchResourceControls;
  onOpenWorkbenchSkillPicker?: () => void;
}

const ThreadView: FC<ThreadViewProps> = ({
  agent,
  welcomeTitle,
  welcomeSuggestions,
  welcomeContent,
  onBack,
  models,
  selectedModelId,
  onModelChange,
  confirmModelSelection,
  chatMode,
  onChatModeChange,
  showModelSelector,
  showConversationTitle,
  showAgentCreationResult,
  inputTools,
  knowledgeScope,
  knowledgePreview,
  knowledgeCapabilities,
  onKnowledgeScopeChange,
  hasMessages,
  displayName,
  conversationTitle,
  conversationId,
  modelPreferenceConversationId,
  newChatDesign = false,
  isRunning,
  isShareMode,
  selectedShareMessageIds,
  backendMessageIdsByAuiId,
  isCreatingShare,
  onEnterShareMode,
  onLeaveShareMode,
  onToggleShareAll,
  onToggleShareMessage,
  onCreateShare,
  selection,
  onPanelClose,
  conversationArtifacts,
  artifactPreview,
  artifactsOpen,
  onArtifactsOpenChange,
  questionDirectory,
  messageAnnotations,
  variant,
  skillFiles,
  onSkillFileSelect,
  runtimeMetadata,
  onRuntimeMetadataChange,
  readOnly,
  sendDisabled,
  onModelMenuOpenChange,
  modelSelectionDisabled,
  readOnlyReason,
  showComposer,
  configurationLayout,
  debugLayout,
  emptyFooterContent,
  footerContent,
  interactionContent,
  workbenchPresentation,
  workbenchResources,
  onOpenWorkbenchSkillPicker,
}) => {
  const { t } = useTranslation();
  const workbenchLanding = Boolean(
    workbenchPresentation && !hasMessages && !isShareMode
  );
  // Reply annotations only make sense where the composer is live. They stay
  // disabled for read-only threads, share mode, skill-file chats and the
  // preview layouts, which either block sending or render no real replies.
  const annotationsEnabled = Boolean(
    showComposer &&
    !isShareMode &&
    !readOnly &&
    !skillFiles &&
    !configurationLayout &&
    !debugLayout
  );
  const aui = useAui();
  const visibleConversationId =
    !configurationLayout &&
    !debugLayout &&
    variant !== "embedded" &&
    !isShareMode
      ? conversationId
      : undefined;
  const suggestions = deriveWelcomeSuggestions(
    welcomeSuggestions,
    agent.example_questions
  );

  // "Add to chat": re-attach an agent-generated artifact into the composer so
  // the next outgoing message references the already-stored object instead of
  // uploading its bytes a second time.
  const handleArtifactToComposer = useCallback(
    async (attachment: ArtifactAttachmentLike) => {
      const name = attachment.name || "Generated file";
      try {
        const file = await fetchArtifactFile(attachment);
        const objectName = attachment.object_name ?? "";
        // Artifacts with a known MinIO object carry their storage metadata so
        // the attachment adapter skips the redundant upload; the rest fall
        // back to the regular upload path.
        const enriched = objectName
          ? markFileWithExistingUpload(file, {
              object_name: objectName,
              url:
                attachment.preview_url ??
                attachment.presigned_url ??
                attachment.url ??
                "",
              presigned_url: attachment.presigned_url,
              type: attachment.contentType ?? file.type,
              size: attachment.size ?? file.size,
            })
          : file;
        const runtime = aui.threads().__internal_getAssistantRuntime?.();
        const threadId = runtime?.threads.getState().mainThreadId;
        const thread = threadId
          ? runtime?.threads.getById(threadId)
          : undefined;
        if (!thread) {
          log.error("[Artifacts] Composer runtime unavailable");
          message.error(t("chat.artifacts.addToChatFailed"));
          return;
        }
        await thread.composer.addAttachment(enriched);
        message.success(t("chat.artifacts.addedToChat", { name }));
      } catch (error) {
        log.error("Failed to add conversation artifact to composer:", error);
        message.error(t("chat.artifacts.addToChatFailed"));
      }
    },
    [aui, t]
  );

  const liveViewport = useRef<HTMLDivElement>(null);
  const historicalViewport = useRef<HTMLDivElement>(null);
  const returnToLatest = useRef(false);
  const [jumpToLive, setJumpToLive] = useState<string | null>(null);
  const directory = useConversationQuestionDirectory(visibleConversationId, questionDirectory);
  const { selection: historyWindow, loading: historyLoading, failed: historyFailed, open: openHistoryWindow, close: closeHistoryWindow, paging: historyPaging } =
    useQuestionHistoryWindow(visibleConversationId);
  const returnFromHistory = () => {
    if (historyWindow || historyLoading) returnToLatest.current = true;
    closeHistoryWindow();
  };
  const historyRepository = useMemo(
    () => historyWindow
      ? RemoteConversationHistoryAdapter.projectWindow(historyWindow.detail, historyWindow.target)
      : null,
    [historyWindow]
  );
  const historicalMessages = useMemo(
    () => historyRepository?.messages.map(({ message }) => message) ?? [],
    [historyRepository]
  );
  const historicalQuestions = useQuestionDirectory(historicalMessages);
  const directoryQuestions = useMemo(() => {
    if (!historicalQuestions.length) return directory.questions;
    const questionsById = new Map(directory.questions.map((question) => [questionDirectoryId(question), question]));
    return mergeQuestionDirectory(questionsById, historicalQuestions);
  }, [directory.questions, historicalQuestions]);
  const handleJumpToQuestion = useCallback((messageId: string) => {
    if (liveViewport.current && findMessageElement(messageId, liveViewport.current)) {
      closeHistoryWindow();
      setJumpToLive(messageId);
    } else if (
      !historicalViewport.current ||
      !scrollThreadToMessage(messageId, historicalViewport.current)
    ) {
      void openHistoryWindow(messageId);
    }
  }, [closeHistoryWindow, openHistoryWindow]);

  useEffect(() => {
    if (!historyWindow && jumpToLive && liveViewport.current) {
      scrollThreadToMessage(jumpToLive, liveViewport.current);
      setJumpToLive(null);
    }
  }, [historyWindow, jumpToLive]);

  useLayoutEffect(() => {
    const viewport = liveViewport.current;
    if (historyWindow || !returnToLatest.current || !viewport) return;
    returnToLatest.current = false;
    viewport.scrollTop = viewport.scrollHeight;
  }, [historyWindow, historyLoading]);

  // Question the viewport is currently scrolled to; highlights the matching
  // directory row so long conversations show "where am I" at a glance.
  const activeQuestionId = useActiveQuestionId(questionDirectory, liveViewport);
  const activeHistoricalQuestionId = useActiveQuestionId(historicalQuestions, historicalViewport);
  const historicalQuestionId = activeHistoricalQuestionId ?? historyWindow?.target;
  const historicalRailId = historicalQuestionId
    ? directoryQuestions.find((question) => question.serverMessageId === historicalQuestionId)
        ?.messageId ?? historicalQuestionId
    : null;
  const contentThreadId = useAuiState((state) => state.threads.mainThreadId);

  const evolutionEnabled =
    annotationsEnabled &&
    variant !== "embedded" &&
    workbenchPresentation?.mode !== "skill_create" &&
    workbenchPresentation?.mode !== "agent_create";
  const threadContent = (
    <ThreadPrimitive.Root
      data-conversation-content={contentThreadId}
      className={cn(
        "flex h-full flex-row bg-background",
        newChatDesign && newChatStyles.font,
        configurationLayout && "!bg-transparent",
        debugLayout && "!bg-transparent",
        debugLayout && selection !== null && "gap-6",
        variant === "embedded" &&
          "[&_.aui-assistant-action-bar-root]:hidden [&_.aui-user-action-bar-root]:hidden"
      )}
    >
      <div
        className={cn(
          "relative flex h-full min-w-0 flex-1 flex-col",
          (directory.questions.length > 0 || directory.paging?.failed) && "pl-12",
          newChatDesign && "relative [container-type:size]",
          workbenchLanding && "overflow-y-auto pb-[10vh] [container-type:size]"
        )}
      >
        {newChatDesign && !hasMessages && <NewChatWelcomeBackdrop />}
        {showConversationTitle &&
          (isShareMode || (!newChatDesign && workbenchPresentation)) && (
            <header className="flex items-center gap-2 border-b px-3 py-2">
              {isShareMode ? (
                <>
                  <div className="flex min-w-0 flex-1 justify-center text-sm font-medium text-foreground">
                    {conversationTitle}
                  </div>
                  <Button
                    variant="ghost"
                    size="icon"
                    disabled={isCreatingShare}
                    onClick={onLeaveShareMode}
                    aria-label={t("common.close", "关闭")}
                  >
                    <XIcon className="size-4" />
                  </Button>
                </>
              ) : (
                <>
                  {onBack && (
                    <Button variant="ghost" size="icon" onClick={onBack}>
                      <ArrowLeft className="size-4" />
                    </Button>
                  )}
                  <div className="flex min-w-0 flex-1 flex-col">
                    <span className="text-sm font-medium text-foreground">
                      {workbenchPresentation || hasMessages
                        ? conversationTitle
                        : displayName}
                    </span>
                    {hasMessages && variant !== "embedded" && (
                      <span className="text-xs text-muted-foreground">
                        {displayName}
                      </span>
                    )}
                    {!hasMessages &&
                      workbenchPresentation &&
                      variant !== "embedded" && (
                        <span className="text-xs text-muted-foreground">
                          {displayName}
                        </span>
                      )}
                  </div>
                  {hasMessages && conversationId && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t(
                        "chatInterface.shareConversation",
                        "分享对话"
                      )}
                      disabled={isRunning}
                      onClick={onEnterShareMode}
                    >
                      <Share2Icon className="size-4" />
                    </Button>
                  )}
                </>
              )}
            </header>
          )}

        <ConversationToolbar
          conversationId={visibleConversationId}
          leading={evolutionEnabled && <EvolutionSwitch />}
        />
        <QuestionDirectoryRail
          key={visibleConversationId ?? contentThreadId}
          questions={directoryQuestions}
          onJump={handleJumpToQuestion}
          activeMessageId={historyWindow ? historicalRailId : activeQuestionId}
          paging={directory.paging}
          renderReply={(question) => {
            const replyId = questionDirectoryId(question);
            return visibleConversationId != null && /^[1-9]\d*$/.test(replyId) ? (
              <QuestionReplyPreview
                conversationId={visibleConversationId}
                messageId={Number(replyId)}
              />
            ) : null;
          }}
        />

        {(historyLoading || historyFailed) && (
          <div className="mx-auto flex w-full max-w-4xl items-center justify-between gap-2 px-4 py-2">
            {historyLoading && <span role="status">{t("chat.questions.loadingWindow")}</span>}
            {historyFailed && <span role="alert">{t("chat.questions.windowFailed")}</span>}
          </div>
        )}
        {historyWindow && historyRepository && (
          <HistoricalQuestionWindow
            key={historyWindow.target}
            agent={agent}
            conversationId={historyWindow.conversationId}
            repository={historyRepository}
            target={historyWindow.target}
            viewport={historicalViewport}
            paging={historyPaging}
          />
        )}
        <ThreadPrimitive.Viewport
          ref={liveViewport}
          data-conversation-history-viewport=""
          className={cn(
            "mx-auto flex min-h-0 min-w-0 w-full max-w-4xl flex-1 flex-col overflow-x-hidden overflow-y-auto",
            historyWindow && "!hidden",
            variant === "embedded" ? "px-4 py-4" : "px-8 py-6",
            newChatDesign && "relative !max-w-[922px] !px-4 !py-0",
            newChatDesign && !hasMessages && "!max-w-none",
            !hasMessages &&
              variant !== "embedded" &&
              !workbenchLanding &&
              !debugLayout &&
              "!overflow-y-hidden",
            debugLayout && "!max-w-none !p-0",
            configurationLayout &&
              !hasMessages &&
              "!max-w-none !overflow-hidden !p-0",
            workbenchLanding &&
              "relative mt-[max(24px,calc(50cqh-220px))] flex-none max-w-[890px] overflow-visible px-4 pb-0 pt-6 sm:px-8"
          )}
        >
          {/* Re-implements the auto-scroll triggers that the legacy runtime
              fails to deliver (run start / history load / streaming follow). */}
          <ViewportScrollRescue />
          {visibleConversationId && !isShareMode && (
            <OlderConversationHistory
              key={contentThreadId}
              conversationId={String(visibleConversationId)}
              suspended={Boolean(historyWindow)}
            />
          )}
          {workbenchLanding && (
            <div
              aria-hidden
              className="pointer-events-none absolute left-1/2 top-full z-0 h-[437px] w-[682px] -translate-x-1/2 -translate-y-1/2"
              style={{
                marginTop: 73,
                background:
                  "radial-gradient(50% 50% at 50% 50%, rgba(148,181,255,0.42) 0%, rgba(187,161,255,0.24) 48%, rgba(255,255,255,0) 100%)",
              }}
            />
          )}
          {hasMessages ? (
            <ThreadMessages
              agent={agent}
              conversationId={visibleConversationId}
              showAgentCreationResult={showAgentCreationResult}
              readOnly={readOnly || isShareMode}
              enableSkillDirectives={Boolean(skillFiles)}
              onSkillFileSelect={onSkillFileSelect}
              shareMode={isShareMode}
              shareSelectionDisabled={isCreatingShare}
              selectedShareMessageIds={selectedShareMessageIds}
              backendMessageIdsByAuiId={backendMessageIdsByAuiId}
              onToggleShareMessage={onToggleShareMessage}
            />
          ) : (
            (welcomeContent ?? (
              <AgentWelcome
                title={welcomeTitle || agent.display_name || agent.name}
                greeting={agent.greeting_message || agent.description}
                icon={
                  <span className="flex size-14 shrink-0 items-center justify-center rounded-full bg-gradient-to-r from-[#FFA654] to-[#F056A0]">
                    {createElement(getAgentIcon(agent), {
                      className: "size-7 text-white",
                      "aria-hidden": true,
                    })}
                  </span>
                }
              >
                <TextSuggestion
                  suggestions={suggestions}
                  disabled={readOnly || isRunning}
                  onSelect={(prompt) => aui.composer().setText(prompt)}
                />
              </AgentWelcome>
            ))
          )}
          {interactionContent}
        </ThreadPrimitive.Viewport>

        {historyWindow && (
          <div className="relative mx-auto flex w-full shrink-0 justify-center">
            <ThreadScrollToBottom onReturn={returnFromHistory} />
          </div>
        )}

        {isShareMode && (
          <ConversationShareFooter
            selectedCount={selectedShareMessageIds.size}
            totalCount={backendMessageIdsByAuiId.size}
            creating={isCreatingShare}
            onToggleAll={onToggleShareAll}
            onCancel={onLeaveShareMode}
            onCreate={onCreateShare}
          />
        )}

        {showComposer && !isShareMode && (
          <ThreadPrimitive.ViewportFooter
            className={cn(
              "sticky bottom-0 mx-auto flex w-full max-w-4xl flex-col",
              variant === "embedded" ? "gap-2 px-4 pb-4" : "gap-4 px-8 pb-8",
              newChatDesign && "!max-w-[922px] shrink-0 !gap-0 !px-4 !pb-6",
              debugLayout && "!max-w-none !shrink-0 !gap-4 !px-0 !pb-0",
              workbenchLanding &&
                "static shrink-0 max-w-[890px] gap-4 px-4 pb-6 pt-8 sm:px-8"
            )}
          >
            {hasMessages && !historyWindow && (
              <ThreadScrollToBottom />
            )}
            {!hasMessages &&
              emptyFooterContent &&
              (debugLayout ? (
                <div className="agent-debug-question-scroll">
                  {emptyFooterContent}
                </div>
              ) : (
                emptyFooterContent
              ))}
            <Composer
              conversationId={modelPreferenceConversationId}
              onSendSubmitting={historyWindow || historyLoading ? returnFromHistory : undefined}
              inputTools={inputTools}
              knowledgeAgent={
                onKnowledgeScopeChange &&
                !workbenchPresentation?.allowsSessionKnowledge
                  ? {
                      id: Number(agent.id),
                      versionNo: agent.current_version_no,
                      sources: agent.knowledge_sources,
                    }
                  : undefined
              }
              hidePlan={debugLayout}
              models={models}
              selectedModelId={selectedModelId}
              onModelChange={onModelChange}
              confirmModelSelection={confirmModelSelection}
              chatMode={chatMode}
              onChatModeChange={onChatModeChange}
              showModelSelector={showModelSelector}
              knowledgeScope={knowledgeScope}
              knowledgePreview={knowledgePreview}
              knowledgeCapabilities={knowledgeCapabilities}
              onKnowledgeScopeChange={onKnowledgeScopeChange}
              skillFiles={skillFiles}
              runtimeMetadata={runtimeMetadata}
              onRuntimeMetadataChange={onRuntimeMetadataChange}
              allowRuntimeMetadata={agent.allow_chat_metadata === true}
              disabled={readOnly}
              sendDisabled={sendDisabled}
              onModelMenuOpenChange={onModelMenuOpenChange}
              modelSelectionDisabled={modelSelectionDisabled}
              disabledReason={readOnlyReason}
              annotations={annotationsEnabled ? messageAnnotations : undefined}
              workbenchPresentation={workbenchPresentation}
              workbenchResources={workbenchResources}
              onOpenWorkbenchSkillPicker={onOpenWorkbenchSkillPicker}
            ></Composer>
            {footerContent}
          </ThreadPrimitive.ViewportFooter>
        )}
      </div>

      <SourcesPanel
        messageId={selection?.messageId}
        sources={selection?.sources ?? []}
        images={selection?.images ?? []}
        open={selection !== null && !artifactPreview.selected}
        selectedCitationKey={selection?.selectedCitationKey}
        toolSources={selection?.groupId.startsWith("tool-search-")}
        citationContext={selection?.citationContext}
        selectionToken={selection ?? undefined}
        onClose={onPanelClose}
      />

      <ConversationArtifactsPanel
        open={artifactsOpen && !artifactPreview.selected}
        artifacts={conversationArtifacts}
        onPreview={artifactPreview.open}
        onClose={() => onArtifactsOpenChange(false)}
        onAddToComposer={
          showComposer && !isShareMode && !readOnly
            ? handleArtifactToComposer
            : undefined
        }
      />

      {/* The document surface occupies a sibling column without covering desktop chat. */}
      {artifactPreview.selected && (
        <ArtifactDocumentPanel
          artifact={artifactPreview.selected}
          onClose={artifactPreview.close}
          onShowArtifacts={() => {
            artifactPreview.close();
            onArtifactsOpenChange(true);
          }}
        />
      )}

      {/* Mounted only while quotable so the bubble state resets whenever the
          thread turns read-only, enters share mode, or switches to a preview
          layout. */}
      {annotationsEnabled && !historyWindow ? (
        <MessageAnnotationBubble
          enabled
          onAdd={messageAnnotations.addAnnotation}
        />
      ) : null}
    </ThreadPrimitive.Root>
  );
  return (
    <EvolutionConversation
      id={visibleConversationId}
      running={isRunning}
      enabled={evolutionEnabled}
    >
      {threadContent}
    </EvolutionConversation>
  );
};

const historicalWindowModel = {
  run: async () => ({ content: [] }),
};

function HistoricalQuestionWindow({
  agent,
  conversationId,
  repository,
  target,
  viewport,
  paging,
}: {
  agent: Agent | PublishedAgent;
  conversationId: number;
  repository: ReturnType<typeof RemoteConversationHistoryAdapter.projectWindow>;
  target: string;
  viewport: RefObject<HTMLDivElement | null>;
  paging: ReturnType<typeof useQuestionHistoryWindow>["paging"];
}) {
  const runtime = useLocalRuntime(historicalWindowModel);
  const { t } = useTranslation();
  const previousTop = useRef(0);
  const anchor = useRef<{ id: string; top: number } | null>(null);

  useLayoutEffect(() => {
    runtime.thread.import(repository);
  }, [repository, runtime]);

  const savePosition = () => {
    const scrollArea = viewport.current;
    if (scrollArea) {
      const top = scrollArea.getBoundingClientRect().top;
      for (const message of scrollArea.querySelectorAll<HTMLElement>("[data-message-id]")) {
        const bounds = message.getBoundingClientRect();
        if (bounds.bottom > top && message.dataset.messageId) {
          anchor.current = { id: message.dataset.messageId, top: bounds.top };
          break;
        }
      }
    }
  };

  const loadAtEdge = (scrollArea: HTMLDivElement, direction: HistoryWindowDirection) => {
    if (paging.failed === direction || !paging[direction] || paging.loading) return;
    const { scrollTop, scrollHeight, clientHeight } = scrollArea;
    const distance = direction === "older" ? scrollTop : scrollHeight - clientHeight - scrollTop;
    if (distance <= 32) void paging.load(direction, savePosition);
  };
  const renderLoad = (direction: HistoryWindowDirection) => {
    if (!paging[direction]) return null;
    const older = direction === "older";
    return (
      <div className="flex flex-col items-center gap-1 py-2">
        <Button type="button" variant="ghost" size="sm" disabled={Boolean(paging.loading)}
          onClick={() => void paging.load(direction, savePosition)}>
          {t(paging.loading === direction
            ? "common.loading"
            : older ? "chatInterface.loadEarlier" : "chatInterface.loadNewer")}
        </Button>
        {paging.failed === direction && (
          <p role="alert" className="text-sm text-muted-foreground">
            {t(older ? "chatInterface.loadEarlierFailed" : "chatInterface.loadNewerFailed")}
          </p>
        )}
      </div>
    );
  };

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ThreadPrimitive.Root className="mx-auto flex min-h-0 w-full max-w-4xl flex-1">
        <ThreadPrimitive.Viewport
          ref={viewport}
          data-conversation-question-window=""
          className="min-h-0 w-full overflow-y-auto overscroll-contain px-4 py-2 [overflow-anchor:none]"
          autoScroll={false}
          scrollToBottomOnInitialize={false}
          scrollToBottomOnThreadSwitch={false}
          onScroll={(event) => {
            const scrollArea = event.currentTarget;
            const top = scrollArea.scrollTop;
            const previous = previousTop.current;
            previousTop.current = top;
            if (top !== previous) loadAtEdge(scrollArea, top < previous ? "older" : "newer");
          }}
          onWheel={(event) => {
            if (event.deltaY) loadAtEdge(event.currentTarget, event.deltaY < 0 ? "older" : "newer");
          }}
        >
          <PositionHistoricalQuestion viewport={viewport} target={target} anchor={anchor} previousTop={previousTop} />
          {renderLoad("older")}
          <ThreadMessages agent={agent} conversationId={conversationId} readOnly />
          {renderLoad("newer")}
        </ThreadPrimitive.Viewport>
      </ThreadPrimitive.Root>
    </AssistantRuntimeProvider>
  );
}

function PositionHistoricalQuestion({
  viewport,
  target,
  anchor,
  previousTop,
}: {
  viewport: RefObject<HTMLDivElement | null>;
  target: string;
  anchor: RefObject<{ id: string; top: number } | null>;
  previousTop: RefObject<number>;
}) {
  const messages = useAuiState((state) => state.thread.messages);
  const positioned = useRef(false);
  useLayoutEffect(() => {
    const scrollArea = viewport.current;
    if (!scrollArea || !messages.length) return;
    const position = anchor.current;
    if (!position && positioned.current) return;
    anchor.current = null;
    const question = findMessageElement(position?.id ?? target, scrollArea);
    if (!question) return;
    const top = position?.top ?? scrollArea.getBoundingClientRect().top + 16;
    scrollArea.scrollTop += question.getBoundingClientRect().top - top;
    previousTop.current = scrollArea.scrollTop;
    positioned.current = true;
  }, [anchor, messages, previousTop, target, viewport]);
  return null;
}

export const ReadOnlyConversation: FC<{
  agent: Agent | PublishedAgent;
  title: string;
}> = ({ agent, title }) => {
  const { t } = useTranslation();
  const [selection, setSelection] = useState<SourcesPanelSelection | null>(
    null
  );
  const messages = useAuiState((s) => s.thread.messages);
  const questionDirectory = useQuestionDirectory(messages);
  // "Where am I" tracking for the read-only share view as well; the scroll
  // listener is cheap and keeps the directory consistent across surfaces.
  const activeQuestionId = useActiveQuestionId(questionDirectory);
  const handleJumpToQuestion = useCallback((messageId: string) => {
    if (!scrollThreadToMessage(messageId)) {
      log.warn("[QuestionDirectory] Jump target not found:", messageId);
    }
  }, []);
  const open = useCallback(
    (payload: SourcesPanelSelection) => setSelection(payload),
    []
  );
  const toggle = useCallback((payload: SourcesPanelSelection) => {
    setSelection((current) =>
      current &&
      current.messageId === payload.messageId &&
      current.groupId === payload.groupId
        ? null
        : payload
    );
  }, []);
  const close = useCallback(() => setSelection(null), []);
  const panelContextValue = useMemo(
    () => ({ selection, isOpen: selection !== null, open, toggle, close }),
    [selection, open, toggle, close]
  );

  return (
    <SourcesPanelProvider value={panelContextValue}>
      <ThreadPrimitive.Root
        className={cn(
          "flex h-full min-h-0 flex-row bg-background",
          newChatStyles.font
        )}
      >
        <main
          className={cn(
            "relative flex min-w-0 flex-1 flex-col",
            questionDirectory.length > 0 && "pl-12"
          )}
        >
          <header className="mx-auto flex w-full max-w-[922px] items-start justify-between gap-2 border-b px-4 py-4">
            <div className="min-w-0">
              <h1 className="text-lg font-semibold text-foreground">{title}</h1>
              <p className="mt-1 text-xs text-muted-foreground">
                {t("chatInterface.shareReadOnly", "分享对话仅可查看")}
              </p>
            </div>
          </header>
          <QuestionDirectoryRail
            questions={questionDirectory}
            onJump={handleJumpToQuestion}
            activeMessageId={activeQuestionId}
          />
          <ThreadPrimitive.Viewport className="mx-auto flex min-h-0 w-full max-w-[922px] flex-1 flex-col overflow-x-hidden overflow-y-auto px-4 py-6">
            <ThreadMessages agent={agent} readOnly />
          </ThreadPrimitive.Viewport>
        </main>
        <SourcesPanel
          messageId={selection?.messageId}
          sources={selection?.sources ?? []}
          images={selection?.images ?? []}
          open={selection !== null}
          selectedCitationKey={selection?.selectedCitationKey}
          toolSources={selection?.groupId.startsWith("tool-search-")}
          citationContext={selection?.citationContext}
          selectionToken={selection ?? undefined}
          onClose={close}
        />
      </ThreadPrimitive.Root>
    </SourcesPanelProvider>
  );
};

export const ThreadMessages: FC<{
  agent: Agent | PublishedAgent;
  conversationId?: number;
  showAgentCreationResult?: boolean;
  readOnly?: boolean;
  modelSelectionDisabled?: boolean;
  shareMode?: boolean;
  shareSelectionDisabled?: boolean;
  selectedShareMessageIds?: Set<number>;
  backendMessageIdsByAuiId?: Map<string, number>;
  onToggleShareMessage?: (messageId: number) => void;
  enableSkillDirectives?: boolean;
  onSkillFileSelect?: (path: string) => void;
}> = ({
  agent,
  conversationId,
  showAgentCreationResult = true,
  readOnly = false,
  shareMode = false,
  shareSelectionDisabled = false,
  selectedShareMessageIds,
  backendMessageIdsByAuiId,
  onToggleShareMessage,
  enableSkillDirectives = false,
  onSkillFileSelect,
}) => {
  const { t } = useTranslation();
  const readAloudThreadId = useAuiState((s) => s.threads.mainThreadId);
  const messages = useAuiState((s) => s.thread.messages);
  const shareMessageGroups = useMemo(() => {
    const groups: {
      key: string;
      messageIndexes: number[];
      userMessageId?: number;
    }[] = [];

    messages.forEach((message, index) => {
      if (message.role === "user") {
        groups.push({
          key: String(message.id),
          messageIndexes: [index],
          userMessageId: backendMessageIdsByAuiId?.get(String(message.id)),
        });
        return;
      }

      const currentGroup = groups.at(-1);
      if (currentGroup) currentGroup.messageIndexes.push(index);
      else groups.push({ key: String(message.id), messageIndexes: [index] });
    });

    return groups;
  }, [backendMessageIdsByAuiId, messages]);

  const messageComponents = useMemo(
    () => ({
      ...threadMessageRenderers,
      EditComposer: readOnly || shareMode ? undefined : UserMessageEditComposer,
    }),
    [readOnly, shareMode]
  );
  const renderState = {
    agent,
    conversationId,
    showAgentCreationResult,
    readOnly,
    enableSkillDirectives,
    onSkillFileSelect,
    UserMessage,
    AssistantMessage,
  };

  if (shareMode) {
    return (
      <ThreadMessageRenderProvider {...renderState}>
        {shareMessageGroups.map((group) => {
          const shareSelected =
            group.userMessageId !== undefined &&
            (selectedShareMessageIds?.has(group.userMessageId) ?? false);
          return (
            <div
              key={group.key}
              className={`relative mb-4 w-full rounded-xl pl-7 pr-2 pt-1 pb-2 ${
                shareSelected ? "bg-muted/50" : ""
              }`}
            >
              {group.userMessageId !== undefined && (
                <label className="absolute left-0 top-3 z-10 flex cursor-pointer items-center justify-center">
                  <input
                    type="checkbox"
                    disabled={shareSelectionDisabled}
                    aria-label={t(
                      "chatInterface.selectShareMessages",
                      "请选择要分享的问答"
                    )}
                    checked={shareSelected}
                    onChange={() =>
                      onToggleShareMessage?.(group.userMessageId!)
                    }
                  />
                </label>
              )}
              {group.messageIndexes.map((index) => (
                <ThreadPrimitive.MessageByIndex
                  key={index}
                  index={index}
                  components={messageComponents}
                />
              ))}
            </div>
          );
        })}
      </ThreadMessageRenderProvider>
    );
  }

  return (
    <ThreadMessageRenderProvider {...renderState}>
      {readOnly ? (
        <ThreadPrimitive.Messages components={messageComponents} />
      ) : (
        <ReadAloudProvider key={readAloudThreadId}>
          <ThreadPrimitive.Messages components={messageComponents} />
        </ReadAloudProvider>
      )}
    </ThreadMessageRenderProvider>
  );
};

const ThreadScrollToBottom: FC<{ onReturn?: () => void }> = ({ onReturn }) => {
  const { t } = useTranslation();
  const button = (
    <TooltipIconButton
      type="button"
      tooltip={t("chat.thread.scrollToBottom")}
      side="top"
      onClick={onReturn}
      className={cn(
        "absolute z-10 self-center rounded-full border bg-background shadow-sm disabled:invisible",
        onReturn ? "bottom-4" : "-top-12"
      )}
    >
      <ArrowDownIcon />
    </TooltipIconButton>
  );
  return onReturn ? button : (
    <ThreadPrimitive.ScrollToBottom asChild>{button}</ThreadPrimitive.ScrollToBottom>
  );
};

const MessageError: FC = () => {
  const { t } = useTranslation();
  const hasInlineError = useAuiState((s) =>
    s.message.content.some((part) => (part as { isError?: boolean }).isError)
  );
  const rawError = useAuiState((state) => {
    const status = state.message.status;
    return status?.type === "incomplete" && status.reason === "error"
      ? status.error
      : undefined;
  });
  const localizedMessage = getConversationResourceLimitMessage(rawError, t);
  if (hasInlineError) return null;

  return (
    <MessagePrimitive.Error>
      <ErrorPrimitive.Root className="aui-message-error-root border-destructive bg-destructive/10 text-destructive dark:bg-destructive/5 mt-2 rounded-md border p-3 text-sm dark:text-red-200">
        <ErrorPrimitive.Message className="aui-message-error-message line-clamp-2">
          {localizedMessage ?? undefined}
        </ErrorPrimitive.Message>
      </ErrorPrimitive.Root>
    </MessagePrimitive.Error>
  );
};

const AssistantWorkingIndicator: FC = () => {
  const { t } = useTranslation();
  const isEmpty = useAuiState((s) => s.message.content.length === 0);
  if (isEmpty) {
    return (
      <span
        data-slot="aui_assistant-message-indicator"
        className="text-muted-foreground inline-flex items-center gap-2 align-middle"
      >
        <DotMatrix state="connecting" aria-hidden />
        <span className="text-sm">{t("chat.thread.connecting")}</span>
      </span>
    );
  }
  return (
    <span
      data-slot="aui_assistant-message-indicator"
      className="animate-pulse font-sans"
      aria-label={t("chat.thread.working")}
    >
      {"●"}
    </span>
  );
};

const AssistantCompletionIndicator: FC = () => {
  const { t } = useTranslation();
  const status = useAuiState((s) => s.message.status);
  const isComplete = status?.type === "complete";
  const failed = status?.type === "incomplete" && status.reason === "error";
  const stopped =
    status?.type === "incomplete" && status.reason === "cancelled";

  if (!isComplete && !failed && !stopped) return null;

  return (
    <span
      data-slot="aui_assistant-message-completion-indicator"
      className={cn(
        "inline-flex items-center gap-1 text-xs",
        failed
          ? "text-destructive"
          : stopped
            ? "text-muted-foreground"
            : "text-emerald-600 dark:text-emerald-400"
      )}
      role="status"
    >
      {isComplete && <DotMatrix state="success" aria-hidden />}
      <span>
        {t(
          failed
            ? "chat.thread.failed"
            : stopped
              ? "chat.thread.stopped"
              : "chat.thread.complete"
        )}
      </span>
    </span>
  );
};

const getMessageCreateTime = (
  message: ThreadMessage | undefined
): number | undefined => {
  const databaseCreateTime = message?.metadata?.custom?.databaseCreateTime;
  if (databaseCreateTime === null) return undefined;
  return typeof databaseCreateTime === "number"
    ? databaseCreateTime
    : message?.createdAt?.getTime();
};

const MessageTimestamp: FC = () => {
  const createTime = useAuiState((s) => getMessageCreateTime(s.message));
  const displayTime = formatMessageTime(createTime);

  if (!displayTime) return null;

  return (
    <time
      dateTime={new Date(createTime!).toISOString()}
      className="text-xs text-muted-foreground"
    >
      {displayTime}
    </time>
  );
};

const MessageDateSeparator: FC = () => {
  const { i18n } = useTranslation();
  const createTime = useAuiState((s) => getMessageCreateTime(s.message));
  const previousCreateTime = useAuiState((s) => {
    if (s.message.index <= 0) return undefined;
    return getMessageCreateTime(s.thread.messages.at(s.message.index - 1));
  });

  if (!shouldShowDateSeparator(createTime, previousCreateTime)) return null;

  const label = formatMessageDate(
    createTime,
    i18n.resolvedLanguage ?? i18n.language
  );
  if (!label) return null;

  return (
    <div
      role="separator"
      aria-label={label}
      className="col-span-full !col-start-1 mx-auto my-4 flex w-full max-w-(--thread-max-width) items-center gap-3 px-2 text-xs text-muted-foreground"
    >
      <span className="h-px flex-1 bg-border" aria-hidden />
      <time dateTime={new Date(createTime!).toISOString()}>{label}</time>
      <span className="h-px flex-1 bg-border" aria-hidden />
    </div>
  );
};

const AssistantMessage: FC<{
  agent: Agent | PublishedAgent;
  conversationId?: number;
  showAgentCreationResult?: boolean;
  readOnly?: boolean;
  onSkillFileSelect?: (path: string) => void;
  compactResourceCard?: boolean;
}> = ({
  agent,
  conversationId,
  readOnly = false,
  onSkillFileSelect,
  showAgentCreationResult = true,
  compactResourceCard = false,
}) => {
  const { t } = useTranslation();
  // Reserves space for the action bar; `-mb` compensates so the action bar's
  // hover-revealed position does not shift the message spacing. For pt-[n]
  // use `-mb-[n + 6]` and `min-h-[n + 6]` to preserve the compensation.
  const ACTION_BAR_PT = "pt-1 pb-1 mb-1";
  const ACTION_BAR_HEIGHT = `-mb-7.5 min-h-7.5 ${ACTION_BAR_PT}`;

  const agentName = agent.display_name || agent.name;

  const nl2a = useAuiState(
    (s) =>
      (s.message.metadata?.custom as { nl2a?: Nl2aMessage } | undefined)?.nl2a
  );
  const isLatestMessage = useAuiState(
    (s) => s.thread.messages.at(-1)?.id === s.message.id
  );
  const isLatestResourceCard = useAuiState(
    (s) =>
      s.thread.messages.findLast((message) => {
        const card = (
          message.metadata.custom as { nl2a?: Nl2aMessage } | undefined
        )?.nl2a?.content;
        return (
          card && "protocol_version" in card && card.protocol_version === 2
        );
      })?.id === s.message.id
  );
  const messageId = useAuiState((s) => s.message.id as string | undefined);
  const submittedRefs = useAuiState((s) =>
    nl2a?.content.subtype === "requirement_resources"
      ? findSubmittedResourceRefs(s.thread.messages, s.message.id, nl2a.content)
      : undefined
  );
  const isLatestPromptCard = useAuiState(
    (s) =>
      s.thread.messages.findLast((message) => {
        const metadata = message.metadata.custom as
          | {
              nl2a?: Nl2aMessage;
              nl2agentStates?: Array<{
                event: string;
                updated_fields?: string[];
              }>;
            }
          | undefined;
        return (
          metadata?.nl2a?.content.subtype === "prompt_generation" ||
          metadata?.nl2agentStates?.some(
            (event) =>
              event.event === "agent_draft_fields_saved" &&
              event.updated_fields?.includes("prompt")
          )
        );
      })?.id === s.message.id
  );
  const requirementMessages = useAuiState((s) =>
    nl2a?.content.subtype === "requirement_clarification"
      ? s.thread.messages
      : undefined
  );
  const requirementSubmission = useMemo(
    () =>
      requirementMessages &&
      nl2a?.content.subtype === "requirement_clarification"
        ? findRequirementSubmission(
            requirementMessages,
            messageId,
            nl2a.content
          )
        : undefined,
    [requirementMessages, messageId, nl2a]
  );
  const content = useAuiState((s) => s.message.content) as ReadonlyArray<{
    type?: string;
    name?: string;
    data?: { agentId?: number; completed?: boolean };
    skillFileAttachments?: CompleteAttachment[];
  }>;
  const createdAgent = content.find(
    (part) => part.type === "data" && part.name === "nl2agent-created"
  )?.data;
  const streamedSkillFileAttachments = useMemo(() => {
    for (let index = content.length - 1; index >= 0; index -= 1) {
      const part = content[index];
      if (part.type === "text" && part.skillFileAttachments?.length) {
        return part.skillFileAttachments;
      }
    }
    return undefined;
  }, [content]);
  const skillFileAttachments =
    streamedSkillFileAttachments ??
    (messageId ? skillFileUploadsRegistry.get(messageId) : undefined);
  const resourceCard = nl2a?.content.subtype === "requirement_resources" ? (
    <InstalledResourceBindingCard
      key={`${nl2a.content.card_id}:${submittedRefs ? "submitted" : "draft"}`}
      submittedRefs={submittedRefs}
      payload={nl2a.content}
      unifiedPayload={nl2a.content}
      disabled={readOnly || !isLatestResourceCard}
    />
  ) : null;

  if (compactResourceCard) {
    return (
      <MessagePrimitive.Root className="mx-auto w-full min-w-0 max-w-(--thread-max-width) px-2">
        {resourceCard}
      </MessagePrimitive.Root>
    );
  }

  const footer = (feedback: ReactNode, more?: ReactNode) => (
    <div
      data-slot="aui_assistant-message-footer"
      className={cn("ml-2 flex items-center", ACTION_BAR_HEIGHT)}
    >
      {!readOnly && <BranchPicker />}
      {!readOnly && (
        <AssistantActionBar conversationId={conversationId} more={more}>
          {feedback}
        </AssistantActionBar>
      )}
    </div>
  );

  return (
    <MessagePrimitive.Root
      data-slot="aui_assistant-message-root"
      data-role="assistant"
      className="fade-in slide-in-from-bottom-1 animate-in relative mx-auto min-w-0 w-full max-w-(--thread-max-width) duration-150"
    >
      <MessageDateSeparator />
      <div
        data-slot="aui_assistant-message-content"
        className="text-foreground min-w-0 px-2 pt-3 pb-1 leading-relaxed wrap-break-word"
      >
        <header className="mb-4 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <div
              data-slot="aui_assistant-message-avatar"
              className="flex size-7 shrink-0 items-center justify-center rounded-full bg-primary/10 ring-1 ring-primary/10"
              aria-hidden
            >
              {createElement(getAgentIcon(agent), {
                className: "size-4 text-primary",
              })}
            </div>
            <span className="text-sm font-medium text-foreground">
              {agentName}
            </span>
            <AssistantCompletionIndicator />
          </div>
          <MessageTimestamp />
        </header>
        <MessagePrimitive.GroupedParts
          groupBy={(part) => {
            if (part.type === "source") return [];
            // Sub-agent parts first enter a shared calls summary, then a
            // run-specific group. Distinct `runId` suffixes keep repeated or
            // parallel invocations as separate cards inside the summary.
            // Each card retains the same reasoning/tool grouping as the main
            // message.
            const meta = (
              part as {
                metadata?: { subagentId?: number | string; runId?: string };
              }
            ).metadata;
            const subagentId = meta?.subagentId;
            const runId = meta?.runId;
            const isImagePart =
              Boolean(getSearchThumbnailUrl(part)) ||
              (part.type === "text" &&
                Boolean(
                  (
                    part as {
                      isSearchImage?: boolean;
                      imageSource?: SourcePartLike;
                    }
                  ).isSearchImage &&
                  (part as { imageSource?: SourcePartLike }).imageSource
                ));
            const isExecutionCodePart =
              part.type === "data" &&
              (part as { name?: string }).name === "execution-code";
            const chainPath: `group-${string}`[] = isImagePart
              ? ["group-image"]
              : part.type === "reasoning"
                ? ["group-chainOfThought", "group-reasoning"]
                : isExecutionCodePart
                  ? ["group-chainOfThought", "group-execution-code"]
                  : part.type === "tool-call" && part.toolName !== "search_memory"
                    ? ["group-chainOfThought", "group-tool"]
                    : ["group-default"];
            if (subagentId !== undefined) {
              const groupKey =
                `group-subagent-${subagentId}-${runId ?? "unknown"}` as const;
              return [
                "group-subagent-calls",
                groupKey,
                ...chainPath,
              ] as `group-${string}`[];
            }
            return chainPath;
          }}
        >
          {({ part, children }) => {
            const partType = (part as { type?: string }).type;
            if (partType === "group-subagent-calls") {
              const groupPart = part as unknown as {
                indices: readonly number[];
                status: { type: string };
              };
              return renderSubAgentCallsGroup(groupPart, children);
            }
            if (
              typeof partType === "string" &&
              partType.startsWith("group-subagent-")
            ) {
              const groupPart = part as unknown as {
                type: string;
                indices: readonly number[];
                status: { type: string };
              };
              return renderSubAgentGroup(groupPart, children);
            }

            if (partType === "verification-panel") {
              const verificationPanel = part as typeof part & {
                results?: VerificationContent[];
                completed?: boolean;
              };
              return (
                <VerificationPanel
                  results={verificationPanel.results ?? []}
                  completed={verificationPanel.completed === true}
                />
              );
            }

            const thumbnailUrl = getSearchThumbnailUrl(part);
            if (thumbnailUrl) {
              return (
                <GlobalSearchImage
                  source={{
                    type: "source",
                    sourceType: "url",
                    url: thumbnailUrl,
                    title: thumbnailUrl,
                  }}
                />
              );
            }

            switch (part.type) {
              case "group-image":
                return (
                  <div className="grid grid-cols-1 gap-3 py-2 sm:grid-cols-3">
                    {children}
                  </div>
                );
              case "group-chainOfThought":
                return <div data-slot="aui_chain-of-thought">{children}</div>;
              case "group-tool":
                return (
                  <ToolGroupRoot variant="ghost">
                    <ToolGroupTrigger
                      count={
                        (part as typeof part & { indices?: unknown[] }).indices
                          ?.length ?? 0
                      }
                      active={
                        (part as typeof part & { status?: { type?: string } })
                          .status?.type === "running"
                      }
                    />
                    <ToolGroupContent>{children}</ToolGroupContent>
                  </ToolGroupRoot>
                );
              case "group-reasoning": {
                const running =
                  (part as typeof part & { status?: { type?: string } }).status
                    ?.type === "running";
                return (
                  <Reasoning.Root defaultOpen={running}>
                    <GroupReasoningTrigger active={running} />
                    <Reasoning.Content aria-busy={running}>
                      <Reasoning.Text>{children}</Reasoning.Text>
                    </Reasoning.Content>
                  </Reasoning.Root>
                );
              }
              case "group-execution-code":
                return <div data-slot="aui_execution-code">{children}</div>;
              case "group-default":
                return <>{children}</>;
              case "text": {
                const textPart = part as typeof part & {
                  isError?: boolean;
                  isWarning?: boolean;
                  errorReference?: string;
                  text?: string;
                  isSearchImage?: boolean;
                  imageSource?: SourcePartLike;
                };
                if (textPart.isSearchImage && textPart.imageSource) {
                  return <GlobalSearchImage source={textPart.imageSource} />;
                }
                const reference = textPart.errorReference && (
                  <div className="mt-1 break-all text-xs opacity-80">
                    {t("chat.runError.reference", {
                      id: textPart.errorReference,
                    })}
                  </div>
                );
                if (textPart.isError) {
                  return (
                    <div className="mt-2 flex items-start gap-2 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/30 dark:text-red-300">
                      <XCircleIcon className="mt-0.5 size-4 shrink-0 text-red-500 dark:text-red-400" />
                      <div className="min-w-0 break-words">
                        <span>{textPart.text}</span>
                        {reference}
                      </div>
                    </div>
                  );
                }
                if (textPart.isWarning) {
                  const warningText = formatWarningText(textPart.text ?? "");
                  return (
                    <div className="mt-2 flex items-start gap-2 rounded-md border border-gray-200 bg-gray-50 p-3 text-sm text-gray-600 dark:border-gray-700 dark:bg-gray-800/50 dark:text-gray-300">
                      <AlertTriangleIcon className="mt-0.5 size-4 shrink-0 text-gray-400 dark:text-gray-500" />
                      <div className="min-w-0">
                        <span className="line-clamp-3 break-words">
                          {warningText}
                        </span>
                        {reference}
                      </div>
                    </div>
                  );
                }
                return (
                  <MessageFilesContext.Provider value={skillFileAttachments}>
                    <MarkdownText />
                  </MessageFilesContext.Provider>
                );
              }
              case "reasoning":
                return <Reasoning {...part} />;
              case "tool-call":
                return (
                  (part as typeof part & { toolUI?: unknown }).toolUI ?? (
                    <ToolFallback {...part} />
                  )
                );
              case "indicator":
                return <AssistantWorkingIndicator />;
              case "source":
                return false;
              case "data":
                if (part.name === "memory-search") {
                  return (
                    <div role="status" className="mb-4 text-sm text-muted-foreground">
                      {t(`chatStreamHandler.${part.data}`)}
                    </div>
                  );
                }
                if (
                  (part as typeof part & { name?: string }).name ===
                  "clarification"
                ) {
                  return (
                    <ClarificationMessageCard
                      readOnly={readOnly}
                      data={(part as typeof part & { data?: unknown }).data}
                    />
                  );
                }
                if (
                  (part as typeof part & { name?: string }).name ===
                  "history-summary"
                ) {
                  return (
                    <HistorySummaryCard
                      data={
                        (part as typeof part & { data?: unknown })
                          .data as HistorySummaryData
                      }
                    />
                  );
                }
                if (
                  (part as typeof part & { name?: string }).name ===
                  "execution-code"
                ) {
                  const data = (
                    part as typeof part & {
                      data?: { code?: unknown; language?: string };
                    }
                  ).data;
                  return (
                    <ExecutionCodeBlock
                      code={data?.code}
                      language={data?.language}
                    />
                  );
                }
                if (
                  (part as typeof part & { name?: string }).name ===
                  "nl2skill-file"
                ) {
                  return (
                    <SkillFileCard
                      data={
                        (part as typeof part & { data?: unknown })
                          .data as Nl2SkillFileCardData
                      }
                      onSkillFileSelect={onSkillFileSelect}
                    />
                  );
                }
                if (
                  (part as typeof part & { name?: string }).name ===
                  "automation-proposal"
                ) {
                  return (
                    <AutomationProposalMessage
                      proposal={
                        (part as typeof part & { data?: unknown })
                          .data as AgentAutomationProposalData
                      }
                    />
                  );
                }
                return (
                  ((part as typeof part & { dataRendererUI?: unknown })
                    .dataRendererUI as ReactNode) ?? null
                );
              default:
                return null;
            }
          }}
        </MessagePrimitive.GroupedParts>
        <SearchResultsButton />
        {resourceCard ??
          (nl2a?.content.subtype === "prompt_generation" ? (
            <PromptGenerationCard
              key={nl2a.content.card_id}
              payload={nl2a.content}
              disabled={readOnly || !isLatestPromptCard}
            />
          ) : nl2a?.content.subtype === "requirement_clarification" ? (
            <RequirementClarificationCard
              payload={nl2a.content}
              sourceMessageId={messageId}
              submission={requirementSubmission}
              disabled={readOnly || !isLatestMessage}
            />
          ) : nl2a?.content.subtype === "local_mcp_recommendation" ? (
            <ToolRecommendations payload={nl2a.content} disabled={readOnly} />
          ) : nl2a?.content.subtype === "agent_draft" ? (
            <AgentDraftCard draft={nl2a.content} disabled={readOnly} />
          ) : nl2a?.content.subtype === "suggested_resource_installation" ? (
            <SuggestedResourceInstallationCard
              payload={nl2a.content}
              disabled
            />
          ) : nl2a?.content.subtype === "installed_resource_binding" ? (
            <InstalledResourceBindingCard payload={nl2a.content} disabled />
          ) : null)}
        {skillFileAttachments?.length ? (
          <AssistantMessageAttachments attachments={skillFileAttachments} />
        ) : null}
        {showAgentCreationResult &&
        createdAgent?.completed === true &&
        typeof createdAgent.agentId === "number" &&
        createdAgent.agentId > 0 ? (
          <AgentCreationResultCard
            agentId={createdAgent.agentId}
            completed={createdAgent.completed === true}
          />
        ) : null}
        <MessageError />
      </div>

      {readOnly ? footer(null) : <ReplyActions renderBar={footer} />}
    </MessagePrimitive.Root>
  );
};

const AssistantActionBar: FC<{
  conversationId?: number;
  children: ReactNode;
  more?: ReactNode;
}> = ({ conversationId, children, more }) => {
  const { t } = useTranslation();
  const aui = useAui();
  const creationMode = useAuiState((s) => {
    const custom = s.thread.composer.runConfig.custom as
      | { runtimeMode?: string }
      | undefined;
    return (
      custom?.runtimeMode === "nl2skill" || custom?.runtimeMode === "nl2agent"
    );
  });
  const creationRetryDisabled = useAuiState(
    (s) =>
      s.thread.isRunning || s.thread.isDisabled || !s.thread.capabilities.reload
  );

  const reloadMessage = () => {
    const runConfig = aui.thread.composer().getState().runConfig;
    const custom = runConfig.custom as
      | { runtimeMode?: string; [key: string]: unknown }
      | undefined;
    if (custom?.runtimeMode === "agent-debug") {
      aui.message.reload();
      return;
    }
    const resolveTarget = creationMode
      ? getCreationRetryTarget
      : getConversationRetryTarget;
    const target = resolveTarget(
      aui.thread.getState().messages,
      aui.message.getState().parentId
    );
    if (!target) {
      message.error(t("chat.thread.retryTargetMissing"));
      return;
    }
    aui.message.reload({
      runConfig: { ...runConfig, custom: { ...custom, ...target } },
    });
  };

  return (
    <ActionBarPrimitive.Root
      hideWhenRunning
      autohide="never"
      className="aui-assistant-action-bar-root text-muted-foreground animate-in fade-in col-start-3 row-start-2 -ml-1 flex w-full items-center gap-1 duration-200"
    >
      <div className="flex items-center gap-1">
        <ActionBarPrimitive.Copy asChild>
          <TooltipIconButton tooltip={t("chat.thread.copy")}>
            <AuiIf condition={(s) => s.message.isCopied}>
              <CheckIcon className="animate-in zoom-in-50 fade-in duration-200 ease-out" />
            </AuiIf>
            <AuiIf condition={(s) => !s.message.isCopied}>
              <CopyIcon className="animate-in zoom-in-75 fade-in duration-150" />
            </AuiIf>
          </TooltipIconButton>
        </ActionBarPrimitive.Copy>
        <ReadAloudButton />
        <TooltipIconButton
          tooltip={t("chat.thread.refresh")}
          onClick={reloadMessage}
          disabled={creationRetryDisabled}
        >
          <RefreshCwIcon />
        </TooltipIconButton>
        {children}
        <ActionBarMorePrimitive.Root>
          <ActionBarMorePrimitive.Trigger asChild>
            <TooltipIconButton
              tooltip={t("chat.thread.more")}
              className="data-[state=open]:bg-accent"
            >
              <MoreHorizontalIcon />
            </TooltipIconButton>
          </ActionBarMorePrimitive.Trigger>
          <ActionBarMorePrimitive.Content
            side="bottom"
            align="start"
            sideOffset={6}
            className="aui-action-bar-more-content bg-popover/95 text-popover-foreground data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95 data-[state=open]:animate-in data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95 data-[state=closed]:animate-out data-[side=bottom]:slide-in-from-top-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 z-50 min-w-[8rem] overflow-hidden rounded-xl border p-1.5 shadow-lg backdrop-blur-sm"
          >
            <ConversationShareMenuItem />
            <ConversationBranchMenuItem />
            {more}
            <ActionBarPrimitive.ExportMarkdown asChild>
              <ActionBarMorePrimitive.Item className="aui-action-bar-more-item hover:bg-accent hover:text-accent-foreground focus:bg-accent focus:text-accent-foreground flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-sm outline-none select-none">
                <DownloadIcon className="size-4" />
                {t("chat.thread.exportMarkdown")}
              </ActionBarMorePrimitive.Item>
            </ActionBarPrimitive.ExportMarkdown>
            <ConversationIdMenuItem conversationId={conversationId} />
          </ActionBarMorePrimitive.Content>
        </ActionBarMorePrimitive.Root>
      </div>
      <div className="flex items-center gap-1 ml-auto">
        <TurnMetrics />
      </div>
    </ActionBarPrimitive.Root>
  );
};

const UserMessage: FC<{
  readOnly?: boolean;
  enableSkillDirectives?: boolean;
}> = ({ readOnly = false, enableSkillDirectives = false }) => {
  return (
    <MessagePrimitive.Root
      data-slot="aui_user-message-root"
      data-role="user"
      className="relative fade-in slide-in-from-bottom-1 animate-in mx-auto grid w-full max-w-(--thread-max-width) auto-rows-auto grid-cols-[minmax(72px,1fr)_auto] content-start gap-y-2 px-2 duration-150 [&:where(>*)]:col-start-2"
    >
      <MessageDateSeparator />
      <div className="col-start-2 flex flex-col gap-2">
        <UserMessageAttachments />

        <div className="aui-user-message-content-wrapper group/user-message pointer-events-none flex min-w-0 max-w-full flex-col items-end self-end [&>.aui-user-message-content]:pointer-events-auto">
          {/* Reply annotations ("add to chat") render as a compact badge
              above the message text; data rides the structured metadata. */}
          <MessageAnnotationCards className="pointer-events-auto mb-1.5" />
          <div className="mb-4 flex empty:hidden">
            <MessageTimestamp />
          </div>
          <UserMessageBubble>
            <MessagePrimitive.Quote>
              {(quote) => <QuoteBlock {...quote} />}
            </MessagePrimitive.Quote>
            <MessagePrimitive.Parts
              components={{
                Text: enableSkillDirectives
                  ? SkillDirectiveText
                  : DirectiveText,
              }}
            />
          </UserMessageBubble>
          {!readOnly && (
            <div className="aui-user-action-bar-wrapper pointer-events-none flex w-full justify-end pt-1 opacity-0 group-hover/user-message:pointer-events-auto group-hover/user-message:opacity-100 group-focus-within/user-message:pointer-events-auto group-focus-within/user-message:opacity-100 [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100">
              <UserActionBar />
            </div>
          )}
        </div>
      </div>

      {!readOnly && (
        <BranchPicker
          data-slot="aui_user-branch-picker"
          className="col-span-full col-start-1 row-start-3 -mr-1 justify-end"
        />
      )}
    </MessagePrimitive.Root>
  );
};

const UserActionBar: FC = () => {
  const { t } = useTranslation();

  return (
    <ActionBarPrimitive.Root
      hideWhenRunning
      autohide="never"
      className="aui-user-action-bar-root flex items-center gap-1 text-muted-foreground"
    >
      <ActionBarPrimitive.Copy asChild>
        <TooltipIconButton tooltip={t("chat.thread.copy")}>
          <AuiIf condition={(s) => s.message.isCopied}>
            <CheckIcon className="size-3.5" />
          </AuiIf>
          <AuiIf condition={(s) => !s.message.isCopied}>
            <CopyIcon className="size-3.5" />
          </AuiIf>
        </TooltipIconButton>
      </ActionBarPrimitive.Copy>
      <ActionBarPrimitive.Edit asChild>
        <TooltipIconButton
          tooltip={t("chat.thread.edit")}
          className="aui-user-action-edit"
        >
          <PencilIcon className="size-3.5" />
        </TooltipIconButton>
      </ActionBarPrimitive.Edit>
    </ActionBarPrimitive.Root>
  );
};

/**
 * Loose typing for source parts emitted by remote-chat-model-adapter so we can
 * detect the synthetic `isImage` flag on picture_web entries. The base shape
 * stays compatible with `@assistant-ui/react`'s `SourceMessagePartComponent`.
 */
interface SourcePartLike extends SourceAttributes {
  type: "source";
  sourceType?: "url" | "document";
  url?: string;
  title?: string;
  text?: string;
  publishedDate?: string;
  filename?: string;
  downloadUrl?: string;
  objectName?: string;
  isImage?: boolean;
  citeIndex?: number;
  toolSign?: string;
  messageId?: string;
}

/**
 * Renders a single image source as a thumbnail link, matching the
 * `ToolFallback.SearchContent` image cell so the global "检索结果:" block
 * and the per-tool Sources block share the same look for picture_web entries.
 */
const GlobalSearchImage: FC<{ source: SourcePartLike }> = ({ source }) => {
  const imageUrl = source.url || "";
  if (!imageUrl) return null;
  const displayTitle =
    source.title && source.title !== imageUrl ? source.title : undefined;
  return (
    <figure
      className="aui-global-search-image min-w-0 overflow-hidden rounded-md border bg-muted/30"
      title={imageUrl}
    >
      <AuthenticatedImage
        src={imageUrl}
        alt={displayTitle || imageUrl}
        loading="lazy"
        preview
        proxy
        className="aspect-[4/3] max-h-56 w-full bg-muted/50 object-cover"
      />
      {displayTitle || source.text ? (
        <figcaption className="border-t bg-card px-3 py-2">
          {displayTitle ? (
            <div className="text-sm font-medium text-foreground">
              {displayTitle}
            </div>
          ) : null}
          {source.text ? (
            <div className="mt-1 line-clamp-4 whitespace-pre-wrap text-xs leading-relaxed text-muted-foreground">
              {source.text}
            </div>
          ) : null}
        </figcaption>
      ) : null}
    </figure>
  );
};

function getSearchThumbnailUrl(part: {
  type: string;
  image?: string;
  name?: string;
  data?: unknown;
}): string | undefined {
  if (part.type === "image") return part.image;
  if (
    part.type === "data" &&
    part.name === INDEPENDENT_AIDP_THUMBNAIL_PART &&
    typeof part.data === "string"
  ) {
    return part.data;
  }
}

/**
 * Renders the tool-style summary for all sub-agent invocations in a message.
 * Each invocation is counted once by runId while its existing nested card
 * remains responsible for the task details and streamed execution content.
 */
const renderSubAgentCallsGroup = (
  part: {
    indices: readonly number[];
    status: { type: string };
  },
  children: ReactNode
): ReactElement => (
  <SubAgentCallsGroupRenderer indices={part.indices}>
    {children}
  </SubAgentCallsGroupRenderer>
);

const SubAgentCallsGroupRenderer: FC<{
  indices: readonly number[];
  children: ReactNode;
}> = ({ indices, children }) => {
  const content = useAuiState((s) => s.message.content) as ReadonlyArray<{
    metadata?: { runId?: string; isRunning?: boolean };
  }>;
  const { count, active } = useMemo(() => {
    const runIds = new Set<string>();
    let hasRunningCall = false;
    for (const index of indices) {
      const metadata = content[index]?.metadata;
      if (metadata?.runId) runIds.add(metadata.runId);
      if (metadata?.isRunning) hasRunningCall = true;
    }
    return { count: runIds.size, active: hasRunningCall };
  }, [content, indices]);
  const label = `${count} subagent ${count === 1 ? "call" : "calls"}`;

  return (
    <ToolGroupRoot variant="ghost" defaultOpen={active}>
      <ToolGroupTrigger count={count} active={active} label={label} />
      <ToolGroupContent>{children}</ToolGroupContent>
    </ToolGroupRoot>
  );
};

/**
 * Renders the collapsible card for a `group-subagent-<id>-<runId>` cluster.
 * Reads agent name / task / running state from the group's member parts:
 * the streaming adapter stamps a `data` boundary part on `subagent_start`
 * with the canonical descriptor, and every member part carries matching
 * `metadata` (incl. `isRunning`).
 *
 * `part.indices` indexes into the assistant-ui content array; the first
 * member is the boundary stamp because the adapter pushes it first.
 */
const renderSubAgentGroup = (
  part: {
    type: string;
    indices: readonly number[];
    status: { type: string };
  },
  children: ReactNode
): ReactElement | null => {
  // We can't read s.message.content from inside the children callback
  // because the callback is not a component. Defer to a small inline
  // component so the selector re-runs on each streaming yield.
  return (
    <SubAgentGroupRenderer indices={part.indices}>
      {children}
    </SubAgentGroupRenderer>
  );
};

const SubAgentGroupRenderer: FC<{
  indices: readonly number[];
  children: ReactNode;
}> = ({ indices, children }) => {
  const content = useAuiState((s) => s.message.content) as ReadonlyArray<{
    type?: string;
    metadata?: {
      executionStatus?: "completed" | "failed" | "stopped";
      subagentId?: number | string;
      runId?: string;
      agentName?: string;
      depth?: number;
      task?: string;
      isRunning?: boolean;
    };
    data?: {
      agentName?: string;
      task?: string;
      depth?: number;
      isRunning?: boolean;
    };
    name?: string;
  }>;
  const descriptor = useMemo(() => {
    let agentName = "subagent";
    let task: string | undefined;
    let depth = 1;
    let isRunning = false;
    let runId: string | undefined;
    let subagentId: number | string | undefined;
    for (const index of indices) {
      const member = content[index];
      const meta = member?.metadata;
      if (runId === undefined && meta?.runId) runId = meta.runId;
      if (subagentId === undefined && meta?.subagentId !== undefined) {
        subagentId = meta.subagentId;
      }
      // The first member is the boundary stamp; prefer its `data` field.
      if (
        member?.type === "data" &&
        member.name === "subagent-boundary" &&
        member.data
      ) {
        if (member.data.agentName) agentName = member.data.agentName;
        if (member.data.task) task = member.data.task;
        if (typeof member.data.depth === "number") depth = member.data.depth;
        if (typeof member.data.isRunning === "boolean")
          isRunning = member.data.isRunning;
        break;
      }
      if (meta?.agentName) agentName = meta.agentName;
      if (meta?.task) task = meta.task;
      if (typeof meta?.depth === "number") depth = meta.depth;
      if (typeof meta?.isRunning === "boolean")
        isRunning = isRunning || meta.isRunning;
    }
    if (indices.length > 0) {
      const lastMember = content[indices[indices.length - 1]];
      if (
        lastMember?.metadata &&
        typeof lastMember.metadata.isRunning === "boolean"
      ) {
        isRunning = lastMember.metadata.isRunning;
      }
    }
    return { agentName, task, depth, isRunning, runId, subagentId };
  }, [content, indices]);

  return (
    <SubAgentContainer
      executionStatus={indices
        .map((index) => content[index]?.metadata?.executionStatus)
        .find((status) => status === "failed" || status === "stopped")}
      agentName={descriptor.agentName}
      depth={descriptor.depth}
      isRunning={descriptor.isRunning}
      task={descriptor.task}
      runId={descriptor.runId}
      subagentId={descriptor.subagentId}
    >
      {children}
    </SubAgentContainer>
  );
};

const SearchResultsButton: FC = () => {
  const { t } = useTranslation();
  const { messageId, sources, images } = useMessageSources();
  const hasTrace = useAuiState((s) =>
    s.message.status?.type !== "running" &&
      Boolean(s.message.metadata?.custom?.aidpTraceGraphs)
  );
  const total = sources.length + images.length;

  const { toggle, selection, isOpen } = useSourcesPanel();
  const groupId = "search-results";
  const isActive =
    isOpen &&
    selection !== null &&
    selection.messageId === messageId &&
    selection.groupId === groupId;

  const handleClick = useCallback(() => {
    if (!messageId) return;
    toggle({
      messageId,
      groupId,
      sources,
      images,
    });
  }, [messageId, groupId, sources, images, toggle]);

  if (total === 0 && !hasTrace) return null;

  return (
    <div className="pt-3 pb-2">
      <button
        type="button"
        onClick={handleClick}
        aria-expanded={isActive}
        aria-pressed={isActive}
        className="aui-source-group-button inline-flex items-center gap-2 rounded-md border bg-card px-3 py-1.5 text-xs font-medium text-foreground transition-colors hover:border-primary/40 hover:bg-accent/50"
      >
        <span className="inline-flex items-center gap-1 text-muted-foreground">
          <FileTextIcon className="size-3.5" aria-hidden />
          {t(total ? "chat.thread.searchResults" : "chat.sources.traceGraph")}
        </span>
        <span className="text-foreground">
          {sources.length > 0
            ? t("chat.thread.sourceCount", { count: sources.length })
            : ""}
          {sources.length > 0 && images.length > 0 ? ", " : ""}
          {images.length > 0
            ? t("chat.thread.imageCount", { count: images.length })
            : ""}
        </span>
        {images.length > 0 ? (
          <ImageIcon className="size-3.5 text-muted-foreground" aria-hidden />
        ) : null}
      </button>
    </div>
  );
};
