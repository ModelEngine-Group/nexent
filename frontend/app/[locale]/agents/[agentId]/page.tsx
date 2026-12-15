// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import {
  createElement,
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
  type Ref,
} from "react";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Spin, Tag, Tooltip } from "antd";
import {
  History,
  RefreshCw,
  Sparkles,
  ArrowLeft,
  Tag as TagIcon,
  X,
} from "lucide-react";
import { useParams, useRouter, useSearchParams } from "next/navigation";

import AgentConfig from "./agent-config";
import HostedAgentEditor from "./components/hosted/HostedAgentEditor";
import AgentAvatar from "../components/agent-avatar";
import { getAgentIcon } from "@/lib/chat/agentIconUtils";
import { AgentCreationGuide } from "./components/agent-creation-guide";
import {
  agentCreationGuideKey,
  canStartAgentCreationGuide,
} from "@/lib/agentCreationGuide";
import AgentVersion from "../agent-version";
import AgentDebugPanel from "./components/debug/agent-debug";
import { AgentEditorSplit } from "./components/agent-editor-split";
import {
  Nl2AgentChatPanel,
  type Nl2AgentChatPanelHandle,
} from "../../newchat/assistant-ui/nl2agent-chat-panel";
import {
  Nl2AgentFlowProvider,
  useNl2AgentFlow,
  type Nl2AgentConfigFocusTarget,
} from "@/contexts/nl2AgentFlow";
import { useAgentStore } from "@/stores/agentStore";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useAgentInfo } from "@/hooks/agent/useAgentInfo";
import { useAgentEditorDraft } from "@/hooks/agent/useAgentEditorDraft";
import { draftLoadErrorMessage } from "./draftLoadErrorMessage";
import { useAgentVersionDetail } from "@/hooks/agent/useAgentVersionDetail";
import { searchAgentInfo } from "@/services/agentConfigService";
import type { Agent } from "@/types/agentConfig";
import log from "@/lib/logger";
import { canReturnToAgentEditorReferrer } from "@/lib/agentEditorNavigation";
import { formatAgentVersion } from "@/lib/agentVersionLabel";
import type {
  Nl2AgentDraftField,
  Nl2AgentStateEvent,
} from "../../newchat/adapter/remote-chat-model-adapter";

function resolveDraftFocusTarget(
  updatedFields: readonly Nl2AgentDraftField[]
): Nl2AgentConfigFocusTarget | null {
  if (
    updatedFields.includes("greeting_message") ||
    updatedFields.includes("example_questions")
  ) {
    return { section: "conversation_guide" };
  }
  if (updatedFields.includes("prompt")) {
    return { section: "role_model" };
  }
  if (updatedFields.includes("name") || updatedFields.includes("description")) {
    return { section: "display_info" };
  }
  return null;
}

interface PanelCardProps {
  title: string;
  titleSuffix?: ReactNode;
  children: ReactNode;
  className?: string;
  headerClassName?: string;
  leftAction?: ReactNode;
  rightAction?: ReactNode;
  icon?: ReactNode;
  panelRef?: Ref<HTMLElement>;
  frameless?: boolean;
  showHeader?: boolean;
  headerTestId?: string;
}

function PanelCard({
  title,
  titleSuffix,
  children,
  className = "",
  headerClassName = "",
  leftAction,
  rightAction,
  icon,
  panelRef,
  frameless = false,
  showHeader = true,
  headerTestId,
}: PanelCardProps) {
  return (
    <section
      ref={panelRef}
      className={`flex min-h-0 min-w-0 flex-col overflow-hidden ${frameless ? "bg-[var(--navigation-surface)]" : "border-l border-[#dfdfdf] bg-white"} ${className}`}
    >
      {showHeader && (
        <div
          data-testid={headerTestId}
          className={`flex min-h-12 shrink-0 items-center justify-between border-b border-gray-200 px-4 ${headerClassName}`}
        >
          <div className="flex min-w-0 max-w-full items-center gap-2">
            <div
              className={
                headerTestId === "agent-config-page-tabs"
                  ? "flex h-10 min-w-[140px] items-center gap-2 rounded-lg bg-white px-3 [font-family:'HarmonyOS_Sans_SC',sans-serif]"
                  : "flex min-w-0 items-center gap-2"
              }
            >
              {headerTestId === "agent-config-page-tabs" && leftAction}
              {icon}
              <h3
                title={title}
                className="min-w-0 truncate text-sm font-normal leading-[22px] text-[#191919]"
              >
                {title}
              </h3>
              {headerTestId !== "agent-config-page-tabs" && leftAction}
            </div>
            {titleSuffix}
          </div>
          {rightAction}
        </div>
      )}
      {children}
    </section>
  );
}

function AgentSetupContent({
  agentInfo,
  refetchAgentInfo,
  onBack,
  onManageVersions,
}: {
  agentInfo: Agent | null;
  refetchAgentInfo: () => Promise<Agent | null>;
  onBack: () => void;
  onManageVersions: () => void;
}) {
  const { t } = useTranslation("common");
  const searchParams = useSearchParams();
  const workspaceRef = useRef<HTMLDivElement>(null);
  const { agentId } = useParams<{ agentId: string }>();
  const queryClient = useQueryClient();
  const snapshotRefreshQueue = useRef<Promise<boolean>>(Promise.resolve(true));
  const nl2AgentChatPanelRef = useRef<Nl2AgentChatPanelHandle>(null);
  const actionAreaRef = useRef<HTMLDivElement>(null);
  const [isGenerationVisible, setIsGenerationVisible] = useState(true);
  const [isDebugVisible, setIsDebugVisible] = useState(false);
  const [isPublicationVisible, setIsPublicationVisible] = useState(false);
  const [isCompareMode, setIsCompareMode] = useState(false);
  const [isDebugFullscreen, setIsDebugFullscreen] = useState(false);
  const generationBeforeFullscreen = useRef<boolean | null>(null);
  const restoreDebugLayout = () => {
    if (generationBeforeFullscreen.current !== null) {
      setIsGenerationVisible(generationBeforeFullscreen.current);
      generationBeforeFullscreen.current = null;
    }
    setIsDebugFullscreen(false);
  };
  const closeDebug = () => {
    restoreDebugLayout();
    setIsDebugVisible(false);
  };
  const currentAgentId = useAgentStore((state) => state.currentAgentId);
  const draftIconUrl = useAgentStore((state) => state.editedAgent?.icon_url);
  const draftDescription = useAgentStore(
    (state) => state.editedAgent?.description
  );
  const resetAgentStore = useAgentStore((state) => state.reset);
  const { user } = useAuthorizationContext();
  const tenantId = user?.tenantId ?? null;
  const previousTenantIdRef = useRef<string | null | undefined>(undefined);
  const requestedAgentId = Number(agentId);
  const isRequestedAgentLoading =
    Number.isInteger(requestedAgentId) &&
    requestedAgentId > 0 &&
    requestedAgentId !== currentAgentId;
  const currentVersionNo =
    Number(agentInfo?.id) === currentAgentId
      ? (agentInfo?.current_version_no ?? 0)
      : 0;
  const shouldFetchVersionDetail =
    !isRequestedAgentLoading && currentVersionNo > 0;
  const { agentVersionDetail } = useAgentVersionDetail(
    currentAgentId,
    currentVersionNo || null,
    shouldFetchVersionDetail
  );
  const currentVersionDisplay = shouldFetchVersionDetail
    ? formatAgentVersion(currentVersionNo, agentVersionDetail?.version.version_name)
    : null;
  const currentVersionLabel = currentVersionDisplay
    ? `${t("agent.version.current")}: ${currentVersionDisplay}`
    : undefined;
  const permissionReadOnly = useAgentStore((state) => state.isReadOnly);
  const {
    agentId: flowAgentId,
    completionSyncFailed,
    isComposerDisabled,
    isFormLocked,
    markCompletionSynced,
    markCompletionSyncFailed,
    markGenerationCompleted,
    markGenerationStopped,
    markRunFinished,
    markRunStarted,
    markPromptGenerationFailed,
    requestConfigFocus,
    resetFlow,
    sessionGeneration,
  } = useNl2AgentFlow();
  const isNl2AgentUnavailable = currentAgentId === null || permissionReadOnly;
  const canManualUnlock =
    !isNl2AgentUnavailable &&
    flowAgentId === currentAgentId &&
    !isRequestedAgentLoading &&
    (isFormLocked || isComposerDisabled);
  const showOptimizationSuggestions =
    !isRequestedAgentLoading && !isNl2AgentUnavailable;
  const showCreationGuide = canStartAgentCreationGuide({
    creationEntry: searchParams.get("onboarding") === "1",
    ready:
      !isRequestedAgentLoading &&
      currentAgentId === requestedAgentId &&
      isGenerationVisible &&
      !isDebugVisible,
    readOnly: permissionReadOnly,
    tenantId,
    userId: user?.id,
  });

  useEffect(() => {
    resetFlow(currentAgentId);
  }, [currentAgentId, resetFlow]);

  useEffect(() => {
    if (previousTenantIdRef.current === undefined) {
      previousTenantIdRef.current = tenantId;
      return;
    }

    if (previousTenantIdRef.current === tenantId) return;

    // Discard the previous tenant's draft before an agent id can be reused.
    previousTenantIdRef.current = tenantId;
    resetAgentStore();
    snapshotRefreshQueue.current = Promise.resolve(true);
    queryClient.removeQueries({ queryKey: ["agents"] });
    queryClient.removeQueries({ queryKey: ["tools"] });
  }, [queryClient, resetAgentStore, tenantId]);

  const enqueueSnapshotRefresh = useCallback(
    (agentId: number, focusTarget: Nl2AgentConfigFocusTarget | null = null) => {
      snapshotRefreshQueue.current = snapshotRefreshQueue.current
        .then(async () => {
          const initialState = useAgentStore.getState();
          if (initialState.currentAgentId !== agentId) return false;

          const autosaveSucceeded = await initialState.waitForIdle();
          if (!autosaveSucceeded) {
            throw new Error("Pending Agent edits could not be saved");
          }
          if (useAgentStore.getState().currentAgentId !== agentId) return false;

          const result = await searchAgentInfo(agentId, undefined, 0);
          if (!result.success || !result.data) {
            throw new Error(result.message);
          }
          const currentState = useAgentStore.getState();
          if (currentState.currentAgentId !== agentId) return false;
          if (!currentState.replaceServerSnapshot(agentId, result.data)) {
            throw new Error("Agent context changed during synchronization");
          }

          await queryClient.invalidateQueries({ queryKey: ["agents"] });
          if (focusTarget) requestConfigFocus(agentId, focusTarget);
          return true;
        })
        .catch((error) => {
          log.warn("[NL2Agent] Failed to refresh saved draft fields", {
            agentId,
            error,
          });
          return false;
        });
      return snapshotRefreshQueue.current;
    },
    [queryClient, requestConfigFocus]
  );

  const synchronizeCompletion = useCallback(
    (agentId: number) => {
      void enqueueSnapshotRefresh(agentId).then((synchronized) => {
        if (synchronized) markCompletionSynced(agentId);
        else markCompletionSyncFailed(agentId);
      });
    },
    [enqueueSnapshotRefresh, markCompletionSyncFailed, markCompletionSynced]
  );

  const handleStateEvent = useCallback(
    (event: Nl2AgentStateEvent) => {
      if (event.event === "resource_retrieval_progress") return;
      if (event.event === "prompt_generation_failed") {
        markPromptGenerationFailed(event.agent_id, event.failed_fields);
        return;
      }
      if (event.event === "agent_generation_completed") {
        markGenerationCompleted(event.agent_id);
        synchronizeCompletion(event.agent_id);
        return;
      }
      if (event.updated_fields.includes("tags")) {
        void queryClient.invalidateQueries({ queryKey: ["resourceTagAssignments", "agent"] });
      }
      void enqueueSnapshotRefresh(
        event.agent_id,
        resolveDraftFocusTarget(event.updated_fields)
      );
    },
    [
      enqueueSnapshotRefresh,
      markGenerationCompleted,
      markPromptGenerationFailed,
      queryClient,
      synchronizeCompletion,
    ]
  );

  const handleGenerationStopped = useCallback(
    (agentId: number) => markGenerationStopped(agentId),
    [markGenerationStopped]
  );

  const handleManualUnlock = useCallback(() => {
    if (!canManualUnlock || currentAgentId === null) return;
    nl2AgentChatPanelRef.current?.cancelRun();
    markGenerationStopped(currentAgentId);
  }, [canManualUnlock, currentAgentId, markGenerationStopped]);

  const retryCompletionSync = useCallback(() => {
    if (currentAgentId !== null) synchronizeCompletion(currentAgentId);
  }, [currentAgentId, synchronizeCompletion]);

  const handleAgentPublished = () => {
    if (currentAgentId === null) return;

    void Promise.all([
      refetchAgentInfo(),
      queryClient.invalidateQueries({
        queryKey: ["agentVersions", currentAgentId],
      }),
    ]).catch((error) => {
      log.warn("[AgentVersion] Failed to refresh version information", {
        agentId: currentAgentId,
        error,
      });
    });
    closeDebug();
    setIsGenerationVisible(false);
    setIsPublicationVisible(true);
  };

  return (
    <div
      ref={workspaceRef}
      className="flex h-full w-full min-h-0 flex-col bg-[var(--navigation-surface)]"
    >
      {showCreationGuide && user?.id && tenantId && (
        <AgentCreationGuide
          key={`${agentCreationGuideKey(tenantId, user.id)}/${requestedAgentId}`}
          preferenceKey={agentCreationGuideKey(tenantId, user.id)}
          workspaceRef={workspaceRef}
        />
      )}
      <main
        data-testid="agent-config-workspace"
        className="relative flex min-h-0 flex-1 flex-row overflow-hidden"
      >
        <div
          className="flex min-w-0 min-h-0 flex-1 flex-row"
          style={{ visibility: isRequestedAgentLoading ? "hidden" : "visible" }}
        >
          <AgentEditorSplit
            side="start"
            visible={isGenerationVisible && !isPublicationVisible}
            defaultSize="32%"
            min={20}
            max={55}
            contentMin={800}
            testId="agent-generation-split"
            panel={
              <PanelCard
                frameless
                showHeader={false}
                title={t("agent.page.panel.nl2agent")}
                className="flex-1"
                rightAction={
                  <button
                    type="button"
                    aria-label={t("agent.page.panel.nl2agent.closeAria")}
                    onClick={() => setIsGenerationVisible(false)}
                    className="rounded p-1 text-gray-500 hover:bg-gray-100 hover:text-gray-700"
                  >
                    <X size={18} />
                  </button>
                }
              >
                <div
                  data-testid="agent-config-conversation-panel"
                  data-agent-guide="assistant"
                  className="flex min-h-0 flex-1 flex-col overflow-hidden bg-white"
                >
                  {completionSyncFailed ? (
                    <div
                      className="flex shrink-0 items-center justify-between gap-3 border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900"
                      role="alert"
                    >
                      <span>
                        {t(
                          "nl2agent.completion.syncFailed",
                          "The Agent was generated, but the form could not be refreshed."
                        )}
                      </span>
                      <Button
                        icon={<RefreshCw size={14} />}
                        onClick={retryCompletionSync}
                        size="small"
                      >
                        {t("nl2agent.completion.retry", "Retry")}
                      </Button>
                    </div>
                  ) : null}
                  <Nl2AgentChatPanel
                    ref={nl2AgentChatPanelRef}
                    key={`${currentAgentId ?? "unselected"}-${sessionGeneration}`}
                    agentId={currentAgentId}
                    agentDescription={
                      draftDescription ?? agentInfo?.description
                    }
                    showOptimizationSuggestions={showOptimizationSuggestions}
                    disabled={
                      isComposerDisabled ||
                      isRequestedAgentLoading ||
                      isNl2AgentUnavailable
                    }
                    onStateEvent={handleStateEvent}
                    onStopped={handleGenerationStopped}
                    onRunStart={markRunStarted}
                    onRunEnd={markRunFinished}
                    onConversationChange={handleGenerationStopped}
                  />
                </div>
              </PanelCard>
            }
          >
            <div className="flex min-h-0 min-w-0 flex-1">
              <PanelCard
                frameless
                headerTestId="agent-config-page-tabs"
                icon={
                  agentInfo ? (
                    <AgentAvatar
                      agent={{
                        ...agentInfo,
                        icon_url: draftIconUrl ?? agentInfo.icon_url,
                      }}
                      size={16}
                      iconSize={12}
                    />
                  ) : (
                    createElement(
                      getAgentIcon({ agent_id: currentAgentId ?? 0 }),
                      {
                        size: 16,
                      }
                    )
                  )
                }
                title={t("agent.highFidelity.pageTab", {
                  name:
                    agentInfo?.display_name ||
                    agentInfo?.name ||
                    t("agent.page.panel.config"),
                })}
                titleSuffix={
                  currentVersionDisplay && (
                    <Tag
                      color="blue"
                      icon={<TagIcon size={12} aria-hidden="true" />}
                      className="!m-0 min-w-0 max-w-[55%] !whitespace-normal [overflow-wrap:anywhere]"
                      title={currentVersionLabel}
                      aria-label={currentVersionLabel}
                    >
                      {currentVersionDisplay}
                    </Tag>
                  )
                }
                className={"flex-1"}
                headerClassName="min-h-16 flex-wrap gap-x-3 gap-y-2 border-[#dfdfdf] px-6 py-3"
                leftAction={
                  <Button
                    type="text"
                    aria-label={t("common.back")}
                    icon={<ArrowLeft size={14} />}
                    onClick={onBack}
                    className="!size-[14px] !p-0 !text-[#191919]"
                  />
                }
                rightAction={
                  <div className="flex min-w-0 max-w-full grow items-center gap-2">
                    <Button
                      icon={<Sparkles size={16} />}
                      onClick={() =>
                        setIsGenerationVisible((visible) => !visible)
                      }
                      type="text"
                      aria-label={t("agent.page.panel.nl2agent")}
                      className="ml-auto shrink-0"
                    ></Button>
                  </div>
                }
              >
                <div className="min-h-0 flex-1 overflow-hidden">
                  <AgentConfig
                    publicationVisible={isPublicationVisible}
                    onPublication={() => {
                      closeDebug();
                      setIsPublicationVisible(true);
                    }}
                    published={currentVersionNo > 0}
                    actionAreaRef={actionAreaRef}
                    versionAction={
                      <Tooltip
                        title={
                          currentVersionLabel ?? t("agent.version.manage")
                        }
                      >
                        <Button
                          icon={<History size={16} />}
                          aria-label={t("agent.version.manage")}
                          disabled={currentAgentId === null}
                          onClick={onManageVersions}
                        />
                      </Tooltip>
                    }
                    canManualUnlock={canManualUnlock}
                    onManualUnlock={handleManualUnlock}
                    onToggleDebug={() => {
                      setIsPublicationVisible(false);
                      if (isDebugVisible) {
                        closeDebug();
                      } else {
                        setIsDebugVisible(true);
                        setIsGenerationVisible(false);
                      }
                    }}
                    debugVisible={isDebugVisible}
                    debugExpanded={isDebugFullscreen || isCompareMode}
                    debugPanel={
                      <div
                        data-testid="agent-debug-pane"
                        className={
                          !isDebugVisible ? "hidden" : "min-h-0 min-w-0 flex-1"
                        }
                      >
                        <AgentDebugPanel
                          key={currentAgentId ?? "unselected"}
                          isCompareMode={isCompareMode}
                          isFullscreen={isDebugFullscreen}
                          onCompareModeChange={setIsCompareMode}
                          onClose={closeDebug}
                          onToggleFullscreen={() => {
                            if (isDebugFullscreen) {
                              restoreDebugLayout();
                            } else {
                              generationBeforeFullscreen.current =
                                isGenerationVisible;
                              setIsGenerationVisible(false);
                              setIsDebugFullscreen(true);
                            }
                          }}
                        />
                      </div>
                    }
                    onConfigure={() => {
                      setIsPublicationVisible(false);
                      closeDebug();
                      setIsGenerationVisible(true);
                    }}
                    onOptimizePrompt={() => {
                      setIsGenerationVisible(true);
                      return (
                        nl2AgentChatPanelRef.current?.fillPrompt(
                          t("nl2agent.optimization.prompt.input")
                        ) ?? false
                      );
                    }}
                    onPublished={handleAgentPublished}
                  />
                </div>
              </PanelCard>

            </div>
          </AgentEditorSplit>
        </div>
        {isRequestedAgentLoading ? (
          <div
            className="absolute inset-0 z-10 flex items-center justify-center gap-3 bg-gray-50"
            role="status"
          >
            <Spin size="large" />
            <span className="text-sm text-gray-500">{t("common.loading")}</span>
          </div>
        ) : null}
      </main>
    </div>
  );
}

export default function AgentEditor() {
  const { t, i18n } = useTranslation("common");
  const { message } = App.useApp();
  const router = useRouter();
  const { agentId, locale } = useParams<{ agentId: string; locale: string }>();
  const requestedAgentId = Number(agentId);
  const isValidAgentId =
    Number.isInteger(requestedAgentId) && requestedAgentId > 0;
  const currentAgentId = useAgentStore((state) => state.currentAgentId);
  const reset = useAgentStore((state) => state.reset);
  const [isVersionManageOpen, setIsVersionManageOpen] = useState(false);
  const [isReturning, setIsReturning] = useState(false);
  const { agentInfo, refetch: refetchAgentInfo } = useAgentInfo(currentAgentId);
  const { isLoading: isDraftLoading, error: draftLoadError, hostedAgent } =
    useAgentEditorDraft(requestedAgentId);

  useEffect(() => {
    if (isReturning) return;

    if (!isValidAgentId) {
      router.replace(`/${locale}/agents`);
      return;
    }
    if (draftLoadError) {
      message.error(draftLoadErrorMessage(draftLoadError, t, i18n));
      router.replace(`/${locale}/agents`);
    }
  }, [
    draftLoadError,
    isReturning,
    isValidAgentId,
    locale,
    message,
    router,
    t,
    i18n,
  ]);

  useEffect(() => {
    if (!isReturning) return;

    // Let the editor unmount before clearing the Agent ID used as the assistant key.
    reset();
    if (
      canReturnToAgentEditorReferrer(
        window.history.length,
        document.referrer,
        window.location.origin
      )
    ) {
      router.back();
    } else {
      router.replace(`/${locale}/agents`);
    }
  }, [isReturning, locale, reset, router]);

  if (!isValidAgentId) return null;

  if (isReturning || isDraftLoading || draftLoadError) {
    return (
      <div
        className="flex h-full items-center justify-center gap-3"
        role="status"
      >
        <Spin size="large" />
        <span>{t("common.loading")}</span>
      </div>
    );
  }

  if (hostedAgent) {
    return (
      <HostedAgentEditor key={requestedAgentId} agent={hostedAgent}
        onBack={() => router.push(`/${locale}/agents`)}
        onChat={() => router.push(`/${locale}/newchat?agent_id=${requestedAgentId}`)}
      />
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-[var(--navigation-surface)]">
      <div className="min-h-0 flex-1">
        <Nl2AgentFlowProvider>
          <AgentSetupContent
            agentInfo={agentInfo}
            refetchAgentInfo={refetchAgentInfo}
            onBack={() => setIsReturning(true)}
            onManageVersions={() => setIsVersionManageOpen(true)}
          />
        </Nl2AgentFlowProvider>
      </div>
      <AgentVersion
        currentVersionNo={agentInfo?.current_version_no}
        onRefreshAgentInfo={refetchAgentInfo}
        open={isVersionManageOpen}
        onClose={() => setIsVersionManageOpen(false)}
      />
    </div>
  );
}
