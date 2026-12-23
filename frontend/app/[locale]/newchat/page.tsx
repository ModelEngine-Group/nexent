// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type FC,
  type SetStateAction,
} from "react";
import {
  AssistantRuntimeProvider,
  useAuiState,
  useLocalRuntime,
  useRemoteThreadListRuntime,
  type AssistantRuntime,
} from "@assistant-ui/react";
import { Chat } from "./assistant-ui/chat";
import { useDeployment } from "@/components/providers/deploymentProvider";
import { getRuntimePlanStore } from "@/lib/planStore";
import type { ChatMode } from "./assistant-ui/composer";
import { readSessionRecentAgentIds } from "./assistant-ui/recent-agent-ids";
import { ThreadListSidebar } from "./assistant-ui/threadlist-sidebar";
import { HistoryThreadSelectionContext } from "./assistant-ui/history-thread-trigger";
import toolbarStyles from "@/components/common/ConversationToolbar.module.css";
import {
  cacheHistoricalChatMode,
  createConversationThreadListAdapter,
  generateConversationTitle,
  restoreHistoricalChatMode,
  restoreHistoricalPlan,
  setHistoricalChatModeListener,
  setServerConversationIdState,
} from "./adapter/conversation-thread-list-adapter";
import {
  recordThreadActivity,
  startAgentConversation,
} from "./adapter/thread-agent-registry";
import { applyComposerRunConfig } from "./adapter/composer-run-config";
import { remoteChatModelAdapter } from "./adapter/remote-chat-model-adapter";
import { createNewChatAttachmentAdapter } from "./adapter/attachment-adapter";
import {
  clearLastChatView,
  readLastChatViewState,
  writeLastChatViewAgent,
  writeLastChatViewConversation,
  type LastChatViewState,
} from "./last-chat-view";
import { ConversationSidebarProvider } from "@/components/common/ConversationSidebarProvider";
import { TooltipProvider } from "@/components/ui/tooltip";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import {
  ConversationModelControlsProvider,
  useBindConversationModelThread,
} from "@/features/model-controls/ConversationModelControlsProvider";
import { ConversationLoadingBoundary } from "./components/ConversationLoadingBoundary";
import { message } from "antd";
import type { Agent } from "@/types/agentConfig";
import log from "@/lib/logger";
import { ConversationTitleGuard } from "@/lib/conversationTitle";
import { publishedAgentForChatOptions } from "@/hooks/agent/useAgentDiscovery";
import { fetchAgentDiscoveryPage } from "@/services/agentConfigService";
import { useConfig } from "@/hooks/useConfig";
import { ServerDictationAdapter } from "./adapter/server-dictation-adapter";
import {
  createDeletedAgentPlaceholder,
  findCachedHistoryAgentMeta,
  isDeletedAgentSelection,
  useDeletedHistoryAgentMeta,
  type HistoryAgentSelectionMeta,
} from "./deletedAgentHistory";
import { isDictationConfigured } from "@/lib/dictationConfig";
import { conversationService } from "@/services/conversationService";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ConversationDetailContext,
  ConversationHistoryPagingContext,
  createConversationDetailLoader,
} from "@/lib/conversationDetails";
import type { ConversationDetailLoader } from "@/types/conversation";
import { getWorkbenchPinStorageKey } from "./assistant-ui/thread-pins";
import {
  removeDeletedWorkbenchPins,
  workbenchPinsQueryKey,
} from "@/lib/workbenchPins";
import { useTranslation } from "react-i18next";
import { replaceConversationRoute } from "@/hooks/chat/conversationRoute";
import { useConversationResume } from "@/hooks/chat/useConversationResume";
import {
  FirstConversationRecovery,
  hasPendingFirstConversation,
  useFirstConversationSubmission,
} from "@/hooks/chat/useFirstConversationSubmission";
import { useConversationScopedState } from "@/hooks/chat/useConversationScopedState";
import { useConversationRouteGuard } from "@/features/workbench/hooks/useConversationRouteGuard";
import type {
  ConversationKnowledgeScope,
  KnowledgeScopeEffectivePreview,
  KnowledgeScopeResolution,
  KnowledgeScopeWarning,
} from "@/types/knowledgeScope";

function useLocalChatRuntime(
  dictationAdapter: ServerDictationAdapter
): AssistantRuntime {
  const attachmentAdapter = useMemo(() => createNewChatAttachmentAdapter(), []);

  return useLocalRuntime(remoteChatModelAdapter, {
    adapters: {
      attachments: attachmentAdapter,
      dictation: dictationAdapter,
    },
  });
}

export default function Home() {
  return <PersistentChatHome />;
}

const PersistentChatHome: FC = () => {
  const { user } = useAuthorizationContext();
  const queryClient = useQueryClient();
  const identity = JSON.stringify([user?.tenantId, user?.id]);
  const conversationDetails = useMemo(
    () => createConversationDetailLoader(queryClient, identity),
    [queryClient, identity]
  );
  useConversationRouteGuard("agent_chat", conversationDetails.load);
  const detailLeases = useRef(new Map<ConversationDetailLoader, number>());
  useEffect(() => {
    const leases = detailLeases.current;
    leases.set(conversationDetails, (leases.get(conversationDetails) ?? 0) + 1);
    return () => {
      leases.set(
        conversationDetails,
        (leases.get(conversationDetails) ?? 1) - 1
      );
      // Strict Mode replays setup before this cleanup of the shared snapshot.
      queueMicrotask(() => {
        if (leases.get(conversationDetails) === 0) {
          conversationDetails.clear();
          leases.delete(conversationDetails);
        }
      });
    };
  }, [conversationDetails]);
  const pinScope = user
    ? getWorkbenchPinStorageKey(user.id, user.tenantId)
    : undefined;
  const threadListAdapter = useMemo(
    () =>
      createConversationThreadListAdapter(
        "agent_chat",
        pinScope,
        () =>
          queryClient.ensureQueryData({
            queryKey: workbenchPinsQueryKey(pinScope),
            queryFn: () => conversationService.getWorkbenchPins(),
          }),
        (id) => {
          conversationDetails.invalidate(String(id));
          return removeDeletedWorkbenchPins(queryClient, [id]);
        },
        conversationDetails
      ),
    [pinScope, queryClient, conversationDetails]
  );
  const [automationEntry, setAutomationEntry] = useState(false);
  const [selectedAgent, setSelectedAgent] = useState<Agent | null>(null);
  const [requestedThreadId, setRequestedThreadId] = useState<
    string | undefined
  >(undefined);
  const [deepLinkedAgentId, setDeepLinkedAgentId] = useState<number | null>(
    null
  );
  const [restoreViewTarget, setRestoreViewTarget] = useState<
    LastChatViewState | null | undefined
  >(undefined);
  const [linkedThreadReady, setLinkedThreadReady] = useState(false);
  const [linkFailed, setLinkFailed] = useState(false);
  const consumedDeepLinkRef = useRef(false);
  // Read once at mount: what (if anything) should this refresh restore? Deep
  // links win, so this is null whenever the URL carries linking parameters.
  const [lastChatView] = useState<LastChatViewState | null>(
    readLastChatViewState
  );
  const didRestoreLastAgentRef = useRef(false);
  const { modelConfig } = useConfig();
  const dictationAdapter = useMemo(
    () => new ServerDictationAdapter(() => modelConfig?.stt),
    [modelConfig?.stt]
  );

  useEffect(() => {
    const searchParams = new URLSearchParams(window.location.search);
    setAutomationEntry(searchParams.get("entry") === "automation");
    const threadId =
      searchParams.get("thread_id") ?? searchParams.get("conversation_id");
    conversationDetails.activate(threadId || lastChatView?.conversationId);
    setRequestedThreadId(threadId || undefined);
    const agentId = searchParams.get("agent_id");
    const validAgentId =
      agentId && Number.isInteger(Number(agentId)) && Number(agentId) > 0
        ? Number(agentId)
        : null;
    setDeepLinkedAgentId(threadId ? null : validAgentId);
    setRestoreViewTarget(
      threadId
        ? { conversationId: threadId }
        : validAgentId
          ? { agentId: String(validAgentId) }
          : lastChatView
    );
  }, [conversationDetails, lastChatView]);

  const handleThreadIdChange = useCallback(
    (threadId: string | undefined) => {
      conversationDetails.activate(threadId);
      setRequestedThreadId(threadId);
      replaceConversationRoute(threadId);
    },
    [conversationDetails]
  );

  const runtime: AssistantRuntime = useRemoteThreadListRuntime({
    runtimeHook: function useChatRuntime() {
      return useLocalChatRuntime(dictationAdapter);
    },
    adapter: threadListAdapter,
    threadId: requestedThreadId,
    onThreadIdChange: handleThreadIdChange,
    // Return to the conversation the user was viewing before the refresh.
    // The runtime switches to it once the adapter is ready; when the stored
    // conversation no longer exists the switch fails silently and the page
    // shows the default landing view.
    initialThreadId: lastChatView?.conversationId,
  });

  const blankRestoreId =
    lastChatView && !lastChatView.conversationId
      ? Number(lastChatView.agentId)
      : null;
  const startupAgentId = deepLinkedAgentId ?? blankRestoreId;
  const startupAgent = useQuery({
    ...publishedAgentForChatOptions(identity, startupAgentId),
    // The link may immediately follow a release or rollback.
    ...(deepLinkedAgentId !== null ? { refetchOnMount: "always" as const, staleTime: 0 } : {}),
  });

  const linkedAgentUnavailable = deepLinkedAgentId !== null && !linkedThreadReady &&
    !startupAgent.isFetching && (startupAgent.isError || Number(startupAgent.data?.id) !== deepLinkedAgentId);

  const handleAgentSelected = useCallback(
    async (agent: Agent) => {
      // Keep manual selection responsive while the runtime switches threads.
      setSelectedAgent(agent);
      log.log(`[Home] Agent selected: ${agent.display_name || agent.name}`);
      try {
        await startAgentConversation(runtime, Number(agent.id));
      } catch (error) {
        log.error("[Home] Failed to switch to a new agent thread:", error);
      }
    },
    [runtime]
  );

  useEffect(() => {
    if (deepLinkedAgentId == null || consumedDeepLinkRef.current || startupAgent.isFetching) return;
    const agent = startupAgent.data;
    if (!agent || linkedAgentUnavailable) return;
    consumedDeepLinkRef.current = true;
    void startAgentConversation(runtime, deepLinkedAgentId).then(() => {
      setSelectedAgent(agent);
      setLinkedThreadReady(true);
    }).catch((error) => {
      log.error("[Home] Failed to open linked agent:", error);
      setLinkFailed(true);
    });
  }, [deepLinkedAgentId, linkedAgentUnavailable, runtime, startupAgent.data, startupAgent.isFetching]);

  useEffect(() => {
    if (
      blankRestoreId == null ||
      didRestoreLastAgentRef.current ||
      startupAgent.isLoading
    )
      return;
    didRestoreLastAgentRef.current = true;
    if (hasPendingFirstConversation(identity, "chat")) return;
    if (startupAgent.data) void handleAgentSelected(startupAgent.data);
  }, [
    blankRestoreId,
    handleAgentSelected,
    identity,
    startupAgent.data,
    startupAgent.isLoading,
  ]);

  const handleBack = useCallback(() => {
    setSelectedAgent(null);
    setRestoreViewTarget(null);
    log.log(`[Home] Back to agent list`);
  }, []);

  return (
    <ConversationDetailContext.Provider value={conversationDetails}>
      <AssistantRuntimeProvider runtime={runtime}>
        <TooltipProvider>
          <ConversationModelControlsProvider
            key={JSON.stringify([user?.tenantId, user?.id])}
          >
            <ConversationHistoryPagingContext.Provider
              value={conversationDetails.load}
            >
              <HomeContent
                conversationDetails={conversationDetails}
                automationEntry={automationEntry}
                runtime={runtime}
                selectedAgent={
                  deepLinkedAgentId !== null && !linkedThreadReady
                    ? startupAgent.data ?? null
                    : selectedAgent
                }
                restoreViewTarget={restoreViewTarget}
                linkedAgentId={deepLinkedAgentId}
                linkedThreadReady={linkedThreadReady}
                linkFailed={linkFailed || linkedAgentUnavailable}
                setSelectedAgent={setSelectedAgent}
                isLoadingStartupAgent={
                  restoreViewTarget === undefined || startupAgent.isLoading
                }
                identity={identity}
                onAgentSelected={handleAgentSelected}
                onBack={handleBack}
                isDictationConfigured={isDictationConfigured(modelConfig?.stt)}
              />
            </ConversationHistoryPagingContext.Provider>
          </ConversationModelControlsProvider>
        </TooltipProvider>
      </AssistantRuntimeProvider>
    </ConversationDetailContext.Provider>
  );
};

/**
 * Inner component that has access to the AuiState via useAuiState hook.
 * Must be rendered inside AssistantRuntimeProvider.
 */
const HomeContent: FC<{
  conversationDetails: ConversationDetailLoader;
  automationEntry: boolean;
  runtime: AssistantRuntime;
  selectedAgent: Agent | null;
  linkedAgentId: number | null;
  linkedThreadReady: boolean;
  linkFailed: boolean;
  restoreViewTarget: LastChatViewState | null | undefined;
  setSelectedAgent: Dispatch<SetStateAction<Agent | null>>;
  isLoadingStartupAgent: boolean;
  identity: string;
  onAgentSelected: (agent: Agent) => Promise<void>;
  onBack: () => void;
  isDictationConfigured: boolean;
}> = ({
  conversationDetails,
  automationEntry,
  runtime,
  selectedAgent,
  restoreViewTarget,
  linkedAgentId,
  linkedThreadReady,
  linkFailed,
  setSelectedAgent,
  isLoadingStartupAgent,
  identity,
  onAgentSelected,
  onBack,
  isDictationConfigured,
}) => {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const bindModelThread = useBindConversationModelThread();
  const { supportsPlanning } = useDeployment();
  const [chatMode, setChatMode] = useState<ChatMode>("execution");
  const resumedConversationIdsRef = useRef(new Set<number>());
  const knowledgeScopesRef = useRef<
    Map<string, ConversationKnowledgeScope | null>
  >(new Map());
  const knowledgePreviewsRef = useRef<
    Map<string, KnowledgeScopeEffectivePreview | null>
  >(new Map());
  // Skip resync during saves and discard reads started before a newer read or save.
  const savingKnowledgeScopesRef = useRef(new Set<string>());
  const knowledgeScopeSyncRevisionRef = useRef(0);

  // All hooks must be called before any early returns
  const runtimeMainThreadId = useAuiState((s) => s.threads.mainThreadId);
  const isThreadLoading = useAuiState((s) => s.thread.isLoading);
  const isThreadRunning = useAuiState((s) => s.thread.isRunning);
  useEffect(() => {
    if (isThreadRunning && runtimeMainThreadId) {
      recordThreadActivity(runtimeMainThreadId);
    }
  }, [isThreadRunning, runtimeMainThreadId]);
  const threadItems = useAuiState((s) => s.threads.threadItems);
  // Sidebar metadata reloads must not unmount the active chat and composer.
  const threadReady = runtimeMainThreadId !== undefined && !isThreadLoading;
  const pendingSelection = useRef<{ id: string; loaded: boolean } | null>(null);
  const [switchingTo, setSwitchingTo] = useState<string | null>(null);
  const [linkConfigured, setLinkConfigured] = useState(false);
  const openingLink = linkedAgentId !== null && !linkConfigured;
  const ready = threadReady && switchingTo === null && restoreViewTarget !== undefined && !openingLink;
  const selectHistoryThread = useCallback(async (id: string, selected?: () => void) => {
    const request = { id, loaded: false };
    pendingSelection.current = request;
    setSwitchingTo(id);
    try {
      await runtime.threads.switchToThread(id);
      if (pendingSelection.current !== request) return;
      await selected?.();
      if (pendingSelection.current !== request) return;
      request.loaded = true;
      setSelectionVersion((version) => version + 1);
    } catch (error) {
      if (pendingSelection.current !== request) return;
      pendingSelection.current = null;
      setSwitchingTo(null);
      log.error("[HomeContent] Failed to open conversation:", error);
      message.error(t("chat.threadList.historyLoadFailed"));
    }
  }, [runtime, t]);
  const [selectionVersion, setSelectionVersion] = useState(0);
  const historySelection = useMemo(
    () => ({
      select: selectHistoryThread,
      blocksSubmit: () => pendingSelection.current !== null,
    }),
    [selectHistoryThread]
  );

  // Maintain thread ID state to pass conversation_id to the adapter reliably
  const [activeThreadId, setActiveThreadId] = useState<string | undefined>(
    runtimeMainThreadId
  );

  // Update local state when the runtime's active thread changes
  useEffect(() => {
    setActiveThreadId(runtimeMainThreadId);
  }, [runtimeMainThreadId]);

  // Server-side conversation IDs, keyed by assistant-ui thread id.
  //
  // When the user sends the first message in a new thread, the remote-chat
  // adapter makes a `POST /api/agent/run` request without `conversation_id`.
  // The backend auto-creates the conversation and returns the new id via the
  // `conversation_id` response header. The adapter forwards that id here, and
  // we cache it so that:
  //   1. Subsequent messages in the same thread send `conversation_id` and
  //      reuse the existing conversation instead of creating a new one.
  //   2. Switching back and forth between threads keeps each thread bound to
  //      its own server-side conversation.
  const serverConversationIdsRef = useRef<Map<string, string>>(new Map());
  const automationConversations = useRef(new Set<string>());
  const titleGuard = useRef(new ConversationTitleGuard());
  const [generatedTitles, setGeneratedTitles] = useState<Map<string, string>>(
    new Map()
  );
  const [serverConversationIds, setServerConversationIds] = useState<
    Map<string, string>
  >(new Map());

  const handleServerConversationId = useCallback(
    (
      threadId: string,
      serverId: string,
      initialQuestion?: string,
      titleManaged = false
    ) => {
      const map = serverConversationIdsRef.current;
      const previous = map.get(threadId);
      const numericId = String(Number(serverId));
      if (previous !== numericId) {
        // The existing callback marks new runs even when the query is empty.
        // Historical runs already use a server key and must not be rebound.
        if (initialQuestion !== undefined) {
          bindModelThread?.(threadId, numericId);
          if (automationEntry) automationConversations.current.add(numericId);
        }
        map.set(threadId, numericId);
        cacheHistoricalChatMode(numericId, chatMode);
        // Keep the sidebar and run configuration in sync with the server id.
        setServerConversationIds(new Map(map));
      }

      if (initialQuestion && previous !== numericId && !titleManaged) {
        const revision = titleGuard.current.capture(threadId);
        void generateConversationTitle(numericId, initialQuestion)
          .then((title) => {
            setGeneratedTitles((titles) => {
              if (!titleGuard.current.isCurrent(threadId, revision))
                return titles;
              const next = new Map(titles);
              next.set(threadId, title);
              next.set(numericId, title);
              return next;
            });
          })
          .catch((error) => {
            log.error(
              `[HomeContent] Failed to generate title for ${numericId}:`,
              error
            );
          });
      }
    },
    [chatMode, bindModelThread, automationEntry]
  );

  const handleConversationRenamed = useCallback(
    (threadId: string, remoteId: string | undefined, title: string) => {
      titleGuard.current.renamed(threadId);
      setGeneratedTitles((titles) => {
        const next = new Map(titles);
        next.set(threadId, title);
        if (remoteId) next.set(remoteId, title);
        return next;
      });
    },
    []
  );

  const handleGenerationStopped = useCallback((conversationId: number) => {
    // A user-initiated stop transitions assistant-ui to idle before the
    // backend has persisted the terminal message. Do not mistake that short
    // window for a disconnected stream and replay its existing chunks.
    resumedConversationIdsRef.current.add(conversationId);
  }, []);

  const activeThread = (
    threadItems as ReadonlyArray<{
      id: string;
      remoteId?: string;
      custom?: { agentId?: number | string };
    }>
  ).find(
    (item) => item.id === activeThreadId || item.remoteId === activeThreadId
  );
  const activeAgentId = activeThread?.custom?.agentId;
  const serverConversationIdForActiveThread = activeThreadId
    ? serverConversationIdsRef.current.get(activeThreadId)
    : undefined;
  // Prefer the server-issued id (set after the backend auto-creates the
  // conversation), then fall back to the thread's `remoteId` (used when the
  // user opens an existing conversation from the sidebar), then finally the
  // local assistant-ui thread id as a temporary placeholder.
  const activeRemoteId =
    serverConversationIdForActiveThread ?? activeThread?.remoteId;
  const activeConversationId = activeRemoteId ?? activeThreadId;
  const showSavedTitle = useCallback((id: string, title: string) => {
    setGeneratedTitles((titles) =>
      titles.has(id) ? titles : new Map(titles).set(id, title)
    );
  }, []);
  const {
    handle: firstSubmissionHandle,
    discardReceipt,
    configurationPending,
    ...firstSubmission
  } = useFirstConversationSubmission({
    activeThreadId,
    activeConversationId,
    conversationDetails,
    identity,
    entrypoint: "chat",
    ready: ready && activeThreadId === runtimeMainThreadId && restoreViewTarget !== undefined,
    canRestore:
      linkedAgentId === null && !restoreViewTarget?.conversationId && !(Number(activeConversationId) > 0),
    onTitle: showSavedTitle,
  });
  const scopeKey = activeThreadId ?? "";
  const [runtimeMetadata, setRuntimeMetadata] = useConversationScopedState<Record<string, unknown>>(scopeKey, {});
  const [runtimeMetadataVersion, setRuntimeMetadataVersion] = useConversationScopedState(scopeKey, 0);
  const [runtimeMetadataDirty, setRuntimeMetadataDirty] = useConversationScopedState(scopeKey, false);
  const knowledgeScopeKey = JSON.stringify([
    activeThreadId,
    configurationPending === "local" ? activeThreadId : activeConversationId,
  ]);
  const [knowledgeScope, setKnowledgeScope] = useConversationScopedState<
    ConversationKnowledgeScope | null | undefined
  >(knowledgeScopeKey, undefined);
  const [knowledgeScopeSaved, setKnowledgeScopeSaved] =
    useConversationScopedState(knowledgeScopeKey, false);
  const hasUnsavedScope =
    firstSubmission.retainLocalScope && !!knowledgeScope && !knowledgeScopeSaved;
  const [knowledgePreview, setKnowledgePreview] =
    useConversationScopedState<KnowledgeScopeEffectivePreview | null>(
      knowledgeScopeKey,
      null
    );
  const restoredAgentId = restoreViewTarget?.agentId
    ? Number(restoreViewTarget.agentId)
    : restoreViewTarget?.conversationId &&
        String(activeConversationId) === restoreViewTarget.conversationId &&
        activeAgentId != null
      ? Number(activeAgentId)
      : null;
  const historyAgentId =
    activeAgentId == null ? restoredAgentId : Number(activeAgentId);
  const knowledgeScopeReady =
    knowledgeScope !== undefined &&
    (historyAgentId == null || historyAgentId === Number(selectedAgent?.id));
  const lookupAgentId =
    historyAgentId &&
    Number.isSafeInteger(historyAgentId) &&
    historyAgentId > 0 &&
    Number(selectedAgent?.id) !== historyAgentId
      ? historyAgentId
      : null;
  const historyAgent = useQuery(
    publishedAgentForChatOptions(identity, lookupAgentId)
  );
  const restoredSidebarAgent =
    restoredAgentId === lookupAgentId ? historyAgent.data : null;
  const isLoadingAgents = isLoadingStartupAgent || historyAgent.isLoading;
  const sidebarSelectedAgent = selectedAgent ?? restoredSidebarAgent;
  const [restoreFallbackReady, setRestoreFallbackReady] = useState(false);
  useEffect(() => {
    if (
      !restoreViewTarget?.conversationId ||
      sidebarSelectedAgent ||
      isLoadingAgents
    ) {
      return;
    }
    const timer = setTimeout(() => setRestoreFallbackReady(true), 3000);
    return () => clearTimeout(timer);
  }, [
    isLoadingAgents,
    restoreViewTarget?.conversationId,
    sidebarSelectedAgent,
  ]);
  const isRestoringSidebar =
    restoreViewTarget === undefined ||
    Boolean(
      restoreViewTarget?.agentId && !sidebarSelectedAgent && isLoadingAgents
    ) ||
    Boolean(
      restoreViewTarget?.conversationId &&
      !sidebarSelectedAgent &&
      !restoreFallbackReady
    );

  useEffect(() => {
    if (!activeThreadId || configurationPending) return;
    if (firstSubmission.retainLocalScope) {
      setKnowledgeScope(knowledgeScopesRef.current.get(activeThreadId) ?? null);
      setKnowledgePreview(knowledgePreviewsRef.current.get(activeThreadId) ?? null);
      return;
    }

    const numericConversationId = Number(activeConversationId);
    if (
      !Number.isInteger(numericConversationId) ||
      numericConversationId <= 0
    ) {
      setKnowledgeScope(knowledgeScopesRef.current.get(activeThreadId) ?? null);
      setKnowledgePreview(
        knowledgePreviewsRef.current.get(activeThreadId) ?? null
      );
      return;
    }

    let cancelled = false;
    const revision = ++knowledgeScopeSyncRevisionRef.current;
    void conversationDetails
      .load(String(numericConversationId))
      .then((conversation) => {
        if (
          cancelled ||
          savingKnowledgeScopesRef.current.has(knowledgeScopeKey) ||
          revision !== knowledgeScopeSyncRevisionRef.current
        )
          return;
        const restoredScope = conversation.knowledge_scope ?? null;
        knowledgeScopesRef.current.set(activeThreadId, restoredScope);
        knowledgePreviewsRef.current.set(activeThreadId, null);
        setKnowledgeScope(restoredScope);
        setKnowledgePreview(null);
      })
      .catch((error) => {
        if (!cancelled) {
          log.error("[HomeContent] Failed to restore knowledge scope:", error);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [
    activeConversationId,
    activeThreadId,
    configurationPending,
    firstSubmission.retainLocalScope,
    conversationDetails,
    knowledgeScopeKey,
    setKnowledgeScope,
    setKnowledgePreview,
  ]);

  // Resync the conversation's saved knowledge selection whenever the page
  // becomes visible again. Deletion cascades on the server, so a knowledge
  // base removed from another page or browser is already gone from the stored
  // scope; this read makes it disappear from the composer without a refresh.
  useEffect(() => {
    let cancelled = false;
    // A cancelled or failed first turn may not have stored the draft yet.
    if (configurationPending || hasUnsavedScope) return;
    const resyncKnowledgeScope = () => {
      if (document.visibilityState !== "visible") return;
      if (savingKnowledgeScopesRef.current.has(knowledgeScopeKey)) return;
      const numericConversationId = Number(activeConversationId);
      if (
        !Number.isInteger(numericConversationId) ||
        numericConversationId <= 0
      ) {
        return;
      }
      const revision = ++knowledgeScopeSyncRevisionRef.current;
      void conversationDetails
        .refresh(String(numericConversationId))
        .then((conversation) => {
          if (
            cancelled ||
            savingKnowledgeScopesRef.current.has(knowledgeScopeKey) ||
            revision !== knowledgeScopeSyncRevisionRef.current
          ) {
            return;
          }
          const serverScope = conversation.knowledge_scope ?? null;
          if (activeThreadId) {
            knowledgeScopesRef.current.set(activeThreadId, serverScope);
            knowledgePreviewsRef.current.set(activeThreadId, null);
          }
          setKnowledgeScope(serverScope);
          setKnowledgePreview(null);
        })
        .catch((error) => {
          log.warn("[HomeContent] Failed to resync knowledge scope:", error);
        });
    };
    document.addEventListener("visibilitychange", resyncKnowledgeScope);
    return () => {
      cancelled = true;
      document.removeEventListener("visibilitychange", resyncKnowledgeScope);
    };
  }, [
    activeConversationId,
    activeThreadId,
    configurationPending,
    hasUnsavedScope,
    conversationDetails,
    knowledgeScopeKey,
    setKnowledgeScope,
    setKnowledgePreview,
  ]);

  useEffect(() => {
    if (configurationPending || firstSubmission.retainLocalMetadata) return;
    const numericConversationId = Number(activeConversationId);
    setRuntimeMetadata({});
    setRuntimeMetadataVersion(0);
    setRuntimeMetadataDirty(false);
    if (
      !Number.isInteger(numericConversationId) ||
      numericConversationId <= 0
    ) {
      return;
    }

    let cancelled = false;
    void conversationDetails
      .load(String(numericConversationId))
      .then((conversation) => {
        if (cancelled) return;
        setRuntimeMetadata(conversation.runtime_metadata ?? {});
        setRuntimeMetadataVersion(conversation.runtime_metadata_version ?? 0);
      })
      .catch((error) => {
        if (!cancelled) {
          log.error("[HomeContent] Failed to restore runtime metadata:", error);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [activeConversationId, configurationPending, firstSubmission.retainLocalMetadata,
    conversationDetails, setRuntimeMetadata, setRuntimeMetadataDirty, setRuntimeMetadataVersion]);

  const handleRuntimeMetadataChange = useCallback(
    (value: Record<string, unknown>) => {
      setRuntimeMetadata(value);
      setRuntimeMetadataDirty(true);
    },
    [setRuntimeMetadata, setRuntimeMetadataDirty]
  );

  const handleRuntimeMetadataSent = useCallback((version?: number) => {
    setRuntimeMetadataDirty(false);
    if (version !== undefined) {
      setRuntimeMetadataVersion(version);
    } else {
      setRuntimeMetadataVersion((currentVersion) => currentVersion + 1);
    }
  }, [setRuntimeMetadataDirty, setRuntimeMetadataVersion]);

  const showKnowledgeScopeWarnings = useCallback(
    (warnings: KnowledgeScopeWarning[]) => {
      warnings.forEach((warning) => {
        const source =
          warning.source === "local"
            ? t("chat.knowledgeScope.localTab")
            : warning.source === "aidp"
              ? t("chat.knowledgeScope.aidpTab")
              : t("chat.knowledgeScope.title");
        if (warning.code === "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE") {
          message.warning(
            t("chat.knowledgeScope.itemUnavailableWarning", {
              source,
              count: warning.count,
            })
          );
          return;
        }
        if (warning.code === "KNOWLEDGE_SCOPE_CAPABILITY_UNSUPPORTED") {
          message.warning(
            t("chat.knowledgeScope.capabilityUnsupportedWarning", { source })
          );
          return;
        }
        message.warning(t("chat.knowledgeScope.partialWarning"));
      });
    },
    [t]
  );

  const handleKnowledgeScopeChange = useCallback(
    async (
      scope: ConversationKnowledgeScope | null,
      preview?: KnowledgeScopeEffectivePreview | null
    ) => {
      const numericConversationId = Number(activeConversationId);
      let nextPreview = preview ?? null;
      knowledgeScopeSyncRevisionRef.current += 1;
      savingKnowledgeScopesRef.current.add(knowledgeScopeKey);
      try {
        if (
          Number.isInteger(numericConversationId) &&
          numericConversationId > 0
        ) {
          const result = await conversationService.updateKnowledgeScope(
            numericConversationId,
            scope
          );
          setKnowledgeScopeSaved(true);
          conversationDetails.invalidate(String(numericConversationId));
          nextPreview = result.effective_preview ?? nextPreview;
          showKnowledgeScopeWarnings(result.warnings);
        }
        if (activeThreadId) {
          knowledgeScopesRef.current.set(activeThreadId, scope);
          knowledgePreviewsRef.current.set(activeThreadId, nextPreview);
        }
        setKnowledgeScope(scope);
        setKnowledgePreview(nextPreview);
      } catch (error) {
        log.error("[HomeContent] Failed to update knowledge scope:", error);
        message.error(t("chat.knowledgeScope.saveFailed"));
        throw error;
      } finally {
        savingKnowledgeScopesRef.current.delete(knowledgeScopeKey);
      }
    },
    [
      activeConversationId,
      activeThreadId,
      knowledgeScopeKey,
      setKnowledgeScope,
      setKnowledgePreview,
      setKnowledgeScopeSaved,
      showKnowledgeScopeWarnings,
      t,
      conversationDetails,
    ]
  );

  const handleKnowledgeScopeResolved = useCallback(
    (resolution: KnowledgeScopeResolution) => {
      setKnowledgeScopeSaved(true);
      if (activeThreadId) {
        knowledgePreviewsRef.current.set(activeThreadId, resolution.effective);
      }
      setKnowledgePreview(resolution.effective);
      showKnowledgeScopeWarnings(resolution.warnings);
    },
    [activeThreadId, setKnowledgePreview, setKnowledgeScopeSaved, showKnowledgeScopeWarnings]
  );

  const handleChatModeChange = useCallback((mode: ChatMode) => {
    setChatMode(mode);
  }, []);

  const shouldRestoreAgentRef = useRef(true);
  const selectionRevisionRef = useRef(0);
  const previousActiveThreadIdRef = useRef(activeThreadId);

  useEffect(() => {
    if (
      previousActiveThreadIdRef.current !== activeThreadId &&
      activeThreadId
    ) {
      shouldRestoreAgentRef.current = true;
    }
    previousActiveThreadIdRef.current = activeThreadId;
  }, [activeThreadId]);

  // Restore from a thread change or newly available metadata. A card click
  // can update the selected Agent before the runtime leaves the old thread.
  const deletedHistoryMeta = useDeletedHistoryAgentMeta(
    queryClient,
    activeAgentId
  );
  useEffect(() => {
    if (openingLink || !shouldRestoreAgentRef.current || !activeThreadId) return;

    const agentId = activeAgentId;
    if (agentId === undefined || agentId === null) return;

    const matchedAgent =
      historyAgent.data?.id === String(agentId) ? historyAgent.data : null;
    if (matchedAgent) {
      setSelectedAgent((current) =>
        current?.id === matchedAgent.id ? current : matchedAgent
      );
      return;
    }
    // A soft-deleted Agent is absent from the selectable list; restore its
    // history read-only with a placeholder once the group cache confirms it.
    if (deletedHistoryMeta?.agentDeleted) {
      const placeholder = createDeletedAgentPlaceholder(
        Number(agentId),
        deletedHistoryMeta.agentName
      );
      setSelectedAgent((current) =>
        current?.id === placeholder.id && isDeletedAgentSelection(current)
          ? current
          : placeholder
      );
    }
  }, [
    activeThreadId,
    activeAgentId,
    historyAgent.data,
    openingLink,
    deletedHistoryMeta,
    setSelectedAgent,
  ]);

  // Whether the user has entered any view during this page load. The agent
  // selection is transiently empty while the saved view is still being
  // restored at startup; clearing the marker in that window would lose the
  // restore target if the user refreshed again before initialization
  // finished.
  const viewEstablishedRef = useRef(false);

  // Keep the "return here after a refresh" marker in sync with what the user
  // is actually viewing: a saved conversation (restorable by id), the agent
  // of an unsent blank conversation, or nothing on the landing page.
  useEffect(() => {
    if (!selectedAgent) {
      // Only clear after a view was established in this page load.
      if (viewEstablishedRef.current) {
        clearLastChatView();
      }
      return;
    }
    viewEstablishedRef.current = true;
    const numericConversationId = Number(activeConversationId);
    if (Number.isInteger(numericConversationId) && numericConversationId > 0) {
      writeLastChatViewConversation(String(numericConversationId));
      return;
    }
    // No server-side conversation yet: remember the agent so the refresh can
    // reopen a blank conversation with the same selection.
    writeLastChatViewAgent(String(selectedAgent.id));
  }, [selectedAgent, activeConversationId]);

  // Leaving the chat route via navigation (e.g. to the agent workbench)
  // ends the "return here" session the marker tracks: returning through
  // the menu then starts on the agent landing page again. A browser
  // refresh never runs this cleanup because the document is destroyed
  // without unmounting, so only a refresh keeps the marker and restores
  // the previous view.
  useEffect(() => {
    return () => clearLastChatView();
  }, []);

  // Sync selected agent and active thread into composer's runConfig so the
  // ChatModelAdapter can forward both agent_id and conversation_id reliably.
  // `onServerConversationId` lets the adapter report back the server-issued
  // conversation_id returned in the response header, which we then reuse as
  // `threadId` for future runs in the same thread.
  useEffect(() => {
    // The remote thread list also gives unsent drafts a synthetic remote ID.
    const numericRemoteId = Number(activeRemoteId);
    const hasServerConversation =
      Number.isInteger(numericRemoteId) && numericRemoteId > 0;
    const selection = pendingSelection.current;
    if (selection && (
      !selection.loaded || !threadReady ||
      (activeConversationId !== selection.id && activeThreadId !== selection.id) ||
      (activeAgentId != null && Number(activeAgentId) !== Number(selectedAgent?.id))
    )) return;
    if (openingLink && (!linkedThreadReady || !threadReady || hasServerConversation ||
      Number(selectedAgent?.id) !== linkedAgentId || Number(activeAgentId) !== linkedAgentId)) return;
    const applied = applyComposerRunConfig(runtime, activeThreadId, {
      firstSubmission: firstSubmissionHandle,
      ...(selectedAgent?.id ? { agentId: selectedAgent.id } : {}),
      ...(selectedAgent?.current_version_no
        ? {
            agentVersionNo: selectedAgent.current_version_no,
          }
        : {}),
      ...(activeConversationId ? { threadId: activeConversationId } : {}),
      ...(knowledgeScope ? { knowledgeScope } : {}),
      ...(runtimeMetadataDirty ? { runtimeMetadata } : {}),
      ...(runtimeMetadataDirty && Number(activeConversationId) > 0
        ? { runtimeMetadataVersion }
        : {}),
      onRuntimeMetadataSent: handleRuntimeMetadataSent,
      onKnowledgeScopeResolved: handleKnowledgeScopeResolved,
      onGenerationStopped: handleGenerationStopped,

      automationEntry:
        automationEntry &&
        (!hasServerConversation ||
          automationConversations.current.has(String(numericRemoteId))),
      enablePlan: supportsPlanning,
      planStore: getRuntimePlanStore(
        runtime,
        activeThreadId ?? runtime.threads.getState().mainThreadId
      ),
      ...(activeThreadId
        ? {
            onServerConversationId: (
              serverId: string,
              initialQuestion?: string,
              titleManaged?: boolean
            ) =>
              handleServerConversationId(
                activeThreadId,
                serverId,
                initialQuestion,
                titleManaged
              ),
          }
        : {}),
    });
    if (applied && openingLink) setLinkConfigured(true);
    if (applied && selection && pendingSelection.current === selection) {
      pendingSelection.current = null;
      setSwitchingTo(null);
    }
  }, [
    runtime,
    selectedAgent,
    activeAgentId,
    threadReady,
    selectionVersion,
    linkedAgentId,
    linkedThreadReady,
    openingLink,
    firstSubmissionHandle,
    activeConversationId,
    activeThreadId,
    activeRemoteId,
    automationEntry,
    supportsPlanning,
    chatMode,
    knowledgeScope,
    runtimeMetadata,
    runtimeMetadataDirty,
    runtimeMetadataVersion,
    handleRuntimeMetadataSent,
    handleKnowledgeScopeResolved,
    handleGenerationStopped,
    handleServerConversationId,
  ]);

  // Restore historical plan and chat mode from the same conversation detail
  // response that the history adapter uses to load messages.
  useEffect(() => {
    setHistoricalChatModeListener((mode) => {
      setChatMode(mode);
    });
    return () => setHistoricalChatModeListener(undefined);
  }, [activeThreadId]);

  useEffect(() => {
    const conversationId = activeConversationId
      ? String(activeConversationId)
      : undefined;
    restoreHistoricalPlan(
      conversationId,
      getRuntimePlanStore(
        runtime,
        activeThreadId ?? runtime.threads.getState().mainThreadId
      ),
      activeThreadId ?? runtime.threads.getState().mainThreadId
    );

    restoreHistoricalChatMode(conversationId);
    return () => restoreHistoricalPlan(undefined);
  }, [runtime, activeConversationId, activeThreadId]);

  useConversationResume({
    runtime,
    activeConversationId,
    activeThreadId,
    ready: ready && (isThreadRunning || !configurationPending),
    isThreadRunning,
    selectedAgent,
    chatMode,
    resumedConversationIdsRef,
    handleGenerationStopped,
    loadDetail: conversationDetails.load,
    invalidateDetail: conversationDetails.invalidate,
  });

  // Let adapter operations resolve the server ID for threads that still have
  // their local draft ID in the runtime.
  useEffect(() => {
    setServerConversationIdState({
      idsRef: serverConversationIdsRef,
      getActiveThreadId: () => activeThreadId,
    });
    return () => setServerConversationIdState(null);
  }, [serverConversationIdsRef, activeThreadId]);

  const handleThreadBack = useCallback(async () => {
    selectionRevisionRef.current += 1;
    shouldRestoreAgentRef.current = false;
    try {
      await runtime.threads.switchToNewThread();
      discardReceipt();
      await runtime.threads.reload();
    } catch (error) {
      log.error("[HomeContent] Failed to return to agent list:", error);
    } finally {
      onBack();
    }
  }, [discardReceipt, onBack, runtime]);

  const handlePrepareNewConversation = useCallback(() => {
    discardReceipt();
    replaceConversationRoute();
    pendingSelection.current = null;
    setSwitchingTo(null);
    // Do not restore the agent from the thread that is being left.
    shouldRestoreAgentRef.current = false;
    onBack();
  }, [discardReceipt, onBack]);

  const handleNewConversation = useCallback(async () => {
    shouldRestoreAgentRef.current = false;
    try {
      if (!selectedAgent) {
        const { items } = await fetchAgentDiscoveryPage({
          tab: "recent",
          page: 1,
          pageSize: 1,
          agentIds: readSessionRecentAgentIds(),
        });
        const first = items[0];
        if (first) {
          const agent = await queryClient.fetchQuery(
            publishedAgentForChatOptions(identity, first.agent_id)
          );
          if (agent) setSelectedAgent(agent);
        }
      }
      await runtime.threads.switchToNewThread();
      discardReceipt();
      await runtime.threads.reload();
    } catch (error) {
      log.error("[HomeContent] Failed to start a new conversation:", error);
    }
  }, [discardReceipt, identity, queryClient, runtime, selectedAgent, setSelectedAgent]);

  const handleHistoryAgentSelected = useCallback(
    (agentId: number, meta?: HistoryAgentSelectionMeta) => {
      selectionRevisionRef.current += 1;
      shouldRestoreAgentRef.current = true;
      // The history group carries the deletion flag; fall back to the cached
      // groups for callers (legacy list) that pass only the id.
      const effectiveMeta = meta?.agentDeleted
        ? meta
        : findCachedHistoryAgentMeta(queryClient, agentId);
      if (effectiveMeta?.agentDeleted) {
        setSelectedAgent(
          createDeletedAgentPlaceholder(agentId, effectiveMeta.agentName)
        );
        return;
      }
      const cached = queryClient.getQueryData(
        publishedAgentForChatOptions(identity, agentId).queryKey
      );
      if (cached) setSelectedAgent(cached);
    },
    [identity, queryClient, setSelectedAgent]
  );

  const handleStartAgentConversation = useCallback(
    async (agentId: number) => {
      const revision = ++selectionRevisionRef.current;
      try {
        const agent = await queryClient.fetchQuery(
          publishedAgentForChatOptions(identity, agentId)
        );
        if (revision !== selectionRevisionRef.current) return;
        if (agent) {
          shouldRestoreAgentRef.current = false;
          discardReceipt();
          await onAgentSelected(agent);
          return;
        }
      } catch (error) {
        if (revision !== selectionRevisionRef.current) return;
        log.error("[HomeContent] Failed to load a published Agent:", error);
      }
      message.error(t("chatInterface.errorFetchingConversationDetailsError"));
    },
    [discardReceipt, identity, onAgentSelected, queryClient, t]
  );

  const handleAgentSwitched = useCallback(
    async (agent: Agent) => {
      try {
        shouldRestoreAgentRef.current = false;
        discardReceipt();
        await startAgentConversation(runtime, Number(agent.id));
        setSelectedAgent(agent);
      } catch (error) {
        log.error("[HomeContent] Failed to switch agent conversation:", error);
        message.error(t("chatInterface.errorFetchingConversationDetailsError"));
      }
    },
    [discardReceipt, runtime, setSelectedAgent, t]
  );

  if (linkFailed) {
    return <div role="alert" className="p-6">{t("chatInterface.errorFetchingConversationDetailsError")}</div>;
  }

  return (
    <HistoryThreadSelectionContext.Provider value={historySelection}>
      <div
        inert={openingLink}
        data-agent-chat-page
        className={`relative flex w-full h-full [&:has([data-floating-sidebar-trigger])_[data-agent-landing-title]]:pl-10 [&:has([data-agent-landing-title])_[data-floating-sidebar-trigger]]:top-[22px] ${toolbarStyles.page}`}
      >
        <div className="shrink-0 h-full">
          <ConversationSidebarProvider className="w-auto h-full">
            <ThreadListSidebar
              onHistoryAgentSelected={handleHistoryAgentSelected}
              collapseToFloatingButton
              newChatDesign
              activeThreadId={
                sidebarSelectedAgent ? runtimeMainThreadId : undefined
              }
              generatedTitles={generatedTitles}
              serverConversationIds={serverConversationIds}
              onRenameSuccess={handleConversationRenamed}
              onPrepareNewConversation={handlePrepareNewConversation}
              onNewConversation={handleNewConversation}
              onStartAgentConversation={handleStartAgentConversation}
              selectedAgent={sidebarSelectedAgent}
              isRestoringView={isRestoringSidebar}
              onAgentSelected={handleAgentSwitched}
            />
          </ConversationSidebarProvider>
        </div>

        <div className="flex min-h-0 flex-1 min-w-0 flex-col">
          <ConversationLoadingBoundary loading={!ready}>
            {(firstSubmission.waiting || firstSubmission.recoveryError) && (
              <FirstConversationRecovery {...firstSubmission} />
            )}
            <Chat
              firstTurnPending={configurationPending}
              readOnly={
                !ready ||
                firstSubmission.waiting ||
                firstSubmission.checking ||
                isDeletedAgentSelection(selectedAgent)
              }
              readOnlyReason={
                isDeletedAgentSelection(selectedAgent)
                  ? t("chatInterface.deletedAgentReadOnly")
                  : undefined
              }
              newChatDesign
              generatedTitle={
                (activeThreadId
                  ? generatedTitles.get(activeThreadId)
                  : undefined) ??
                (activeConversationId
                  ? generatedTitles.get(activeConversationId)
                  : undefined)
              }
              conversationId={
                activeConversationId && Number(activeConversationId) > 0
                  ? Number(activeConversationId)
                  : undefined
              }
              isLoadingAgents={isLoadingAgents}
              selectedAgent={selectedAgent}
              onAgentSelected={(agent) =>
                handleStartAgentConversation(Number(agent.id))
              }
              onBack={handleThreadBack}
              chatMode={chatMode}
              onChatModeChange={handleChatModeChange}
              inputTools={{
                attachments: true,
                dictationConfigured: isDictationConfigured,
              }}
              knowledgeScope={knowledgeScope}
              knowledgePreview={knowledgePreview}
              onKnowledgeScopeChange={
                knowledgeScopeReady ? handleKnowledgeScopeChange : undefined
              }
              runtimeMetadata={runtimeMetadata}
              onRuntimeMetadataChange={handleRuntimeMetadataChange}
            />
          </ConversationLoadingBoundary>
        </div>
      </div>
    </HistoryThreadSelectionContext.Provider>
  );
};
