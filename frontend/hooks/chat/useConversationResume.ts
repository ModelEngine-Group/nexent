// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { getRuntimePlanStore } from "@/lib/planStore";
import { isPlanningEnabled } from "@/lib/planning";
import { useEffect, useRef, type RefObject } from "react";
import type { AssistantRuntime, ChatModelRunResult } from "@assistant-ui/react";
import type { ConversationDetailReader } from "@/types/conversation";
import type { Agent } from "@/types/agentConfig";
import { conversationService } from "@/services/conversationService";
import {
  remoteChatModelAdapter,
  type PersistedReplay,
} from "@/app/newchat/adapter/remote-chat-model-adapter";
import log from "@/lib/logger";
import { RemoteConversationHistoryAdapter } from "@/app/newchat/adapter/conversation-thread-list-adapter";

const REPLAY_RETRY_DELAYS = [250, 750];

function waitForReplayRetry(delay: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) return Promise.resolve();
  return new Promise((resolve) => {
    const finish = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", finish);
      resolve();
    };
    const timer = setTimeout(finish, delay);
    signal.addEventListener("abort", finish, { once: true });
  });
}

export function useConversationResume({
  runtime,
  activeConversationId,
  activeThreadId,
  ready,
  isThreadRunning,
  selectedAgent,
  chatMode,
  resumedConversationIdsRef,
  handleGenerationStopped,
  loadDetail = conversationService.getById,
  invalidateDetail,
  reconciledSubmission,
}: {
  runtime: AssistantRuntime;
  activeConversationId: string | undefined;
  activeThreadId: string | undefined;
  ready: boolean;
  isThreadRunning: boolean;
  selectedAgent: Agent | null;
  chatMode: "planning" | "execution";
  resumedConversationIdsRef: RefObject<Set<number>>;
  handleGenerationStopped: (id: number) => void;
  loadDetail?: ConversationDetailReader;
  invalidateDetail?: (id: string) => void;
  reconciledSubmission?: { conversationId: string; userId: number };
}) {
  const pendingResumes = useRef(new Set<number>());
  const exhaustedReplay = useRef<
    { threadId: string; messageId: string } | undefined
  >(undefined);
  const runningConversationIdRef = useRef<number | undefined>(undefined);
  // A route change tears down the local stream, while the backend keeps the
  // conversation marked as streaming. Reconnect the assistant-ui runtime when
  // the historical load reports that state.
  useEffect(() => {
    const pending = pendingResumes.current;
    if (exhaustedReplay.current?.threadId !== activeThreadId) {
      exhaustedReplay.current = undefined;
    }
    const numericConversationId = Number(activeConversationId);
    const previousRunningId = runningConversationIdRef.current;
    runningConversationIdRef.current =
      isThreadRunning &&
      Number.isInteger(numericConversationId) &&
      numericConversationId > 0
        ? numericConversationId
        : undefined;
    // Other consumers may cache incomplete history during a live run. Discard
    // it when that run ends or leaves the active conversation, before recovery.
    if (
      previousRunningId !== undefined &&
      previousRunningId !== runningConversationIdRef.current
    ) {
      invalidateDetail?.(String(previousRunningId));
    }
    if (isThreadRunning) {
      resumedConversationIdsRef.current?.delete(numericConversationId);
      if (numericConversationId > 0)
        invalidateDetail?.(String(numericConversationId));
      return;
    }
    if (
      !ready ||
      isThreadRunning ||
      !activeThreadId ||
      !Number.isInteger(numericConversationId) ||
      numericConversationId <= 0 ||
      resumedConversationIdsRef.current!.has(numericConversationId) ||
      pending.has(numericConversationId)
    ) {
      return;
    }

    let cancelled = false;
    void loadDetail(String(numericConversationId))
      .then(async (conversation) => {
        if (cancelled) return;
        const admittedDraft =
          reconciledSubmission?.conversationId === String(numericConversationId)
            ? reconciledSubmission
            : undefined;
        const needsHistory =
          admittedDraft &&
          !runtime.thread
            .getState()
            .messages.some(
              (message) => message.id === String(admittedDraft.userId)
            );
        const hasStream =
          conversation.streaming_message?.status === "streaming";
        // Switching back while a first turn is still pending leaves the
        // runtime behind the persisted detail: the pending snapshot may be
        // empty or contain only the optimistic user message. Once the turn is
        // admitted the detail read recovers, but a turn that already finished
        // is not a live stream, so the stale runtime would remain. Import the
        // persisted messages whenever the refreshed detail has more messages
        // than the runtime currently holds.
        const threadMessages = runtime.thread.getState().messages;
        const needsHistoryImport =
          conversation.message?.length > 0 &&
          threadMessages !== undefined &&
          threadMessages.length < conversation.message.length;
        if (
          (!hasStream && !needsHistory && !needsHistoryImport) ||
          resumedConversationIdsRef.current!.has(numericConversationId)
        ) {
          return;
        }
        pending.add(numericConversationId);
        const remoteId = String(numericConversationId);
        const history = new RemoteConversationHistoryAdapter(
          () => remoteId,
          async () => ({ remoteId }),
          async () => conversation
        );
        const repository = await history.load();
        if (cancelled || runtime.thread.getState().isRunning) return;
        if (!hasStream || !conversation.streaming_message) {
          pending.delete(numericConversationId);
          runtime.thread.import(repository);
          return;
        }
        const streamingId = String(conversation.streaming_message.message_id);
        if (exhaustedReplay.current?.messageId === streamingId) {
          pending.delete(numericConversationId);
          return;
        }
        const streaming = repository.messages.find(
          (entry) => entry.message.id === streamingId
        );
        const parent = repository.messages.find(
          (entry) => entry.message.id === streaming?.parentId
        );
        if (
          streaming?.message.role !== "assistant" ||
          parent?.message.role !== "user"
        ) {
          throw new Error("Streaming answer has no originating user message");
        }
        const streamingMessage = streaming.message;
        const parentId = parent.message.id;
        const creatorMode =
          conversation.agent_system_key === "nl2agent_main" ||
          conversation.workbench_config?.mode === "agent_create"
            ? "nl2agent"
            : conversation.agent_system_key === "nl2skill_main" ||
                conversation.workbench_config?.mode === "skill_create"
              ? "nl2skill"
              : undefined;
        // resumeRun creates a new assistant. Replace only the persisted running
        // branch so it remains a sibling of earlier retries, never their child.
        runtime.thread.import({
          ...repository,
          messages: repository.messages.filter(
            (entry) => entry.message.id !== streamingId
          ),
          // Importing with the user as head would prune all its answer branches.
          headId:
            repository.messages.findLast(
              (entry) =>
                entry.parentId === parentId && entry.message.id !== streamingId
            )?.message.id ?? parentId,
        });
        runtime.thread.resumeRun({
          parentId,
          sourceId: null,
          runConfig: {
            custom: {
              ...(creatorMode
                ? runtime.thread.composer.getState().runConfig.custom
                : {}),
              threadId: String(numericConversationId),
              ...(creatorMode
                ? {
                    runtimeMode: creatorMode,
                    creationTarget: conversation.target,
                    ...(creatorMode === "nl2agent"
                      ? { agentId: conversation.target?.id }
                      : {}),
                  }
                : {}),
              ...(!creatorMode && selectedAgent?.id
                ? { agentId: selectedAgent.id }
                : {}),
              ...(!creatorMode && selectedAgent?.current_version_no
                ? { agentVersionNo: selectedAgent.current_version_no }
                : {}),
              onGenerationStopped: handleGenerationStopped,
              loadPersistedReplay: async (): Promise<
                PersistedReplay | undefined
              > => {
                invalidateDetail?.(remoteId);
                const detail = await loadDetail(remoteId);
                const status = detail.message.find(
                  (message) =>
                    message.role === "assistant" &&
                    String(message.message_id) === streamingId
                )?.status;
                if (
                  status === "streaming" ||
                  status === "pending" ||
                  (!status &&
                    String(detail.streaming_message?.message_id) ===
                      streamingId &&
                    detail.streaming_message?.status === "streaming")
                ) {
                  return { state: "active" };
                }
                if (
                  status !== "completed" &&
                  status !== "failed" &&
                  status !== "stopped"
                ) {
                  return;
                }
                const persistedHistory = new RemoteConversationHistoryAdapter(
                  () => remoteId,
                  async () => ({ remoteId }),
                  async () => detail
                );
                const saved = (await persistedHistory.load()).messages.find(
                  (entry) => entry.message.id === streamingId
                )?.message;
                if (saved?.role === "assistant") {
                  return {
                    state: "terminal",
                    result: {
                      content: saved.content,
                      metadata: saved.metadata,
                      status: saved.status,
                    },
                  };
                }
              },
              planStore: getRuntimePlanStore(
                runtime,
                runtime.threads.getState().mainThreadId
              ),
              enablePlan: isPlanningEnabled(
                chatMode === "planning",
                conversation.workbench_config ? "workbench" : undefined
              ),
              resume: true,
              resumeMessageId: conversation.streaming_message.message_id,
            },
          },
          stream: async function* (options) {
            // Preserve the persisted output until the server replays the stream.
            let content = streamingMessage.content;
            yield {
              content,
              metadata: streamingMessage.metadata,
            };
            for (let attempt = 0; !options.abortSignal.aborted; attempt++) {
              const resumedRun = remoteChatModelAdapter.run({
                ...options,
                runConfig: {
                  ...options.runConfig,
                  custom: {
                    ...options.runConfig.custom,
                    resumePreviouslyActive: attempt > 0,
                  },
                },
              });
              const results:
                | AsyncIterable<ChatModelRunResult>
                | ChatModelRunResult[] =
                Symbol.asyncIterator in resumedRun
                  ? resumedRun
                  : [await resumedRun];
              let reconnect = false;
              for await (const result of results) {
                if (result.content?.length) content = result.content;
                const update = result.content ? { ...result, content } : result;
                const { awaitingReplay, ...custom } =
                  result.metadata?.custom ?? {};
                if (!awaitingReplay) {
                  yield update;
                  continue;
                }
                const metadata = { ...result.metadata, custom };
                if (attempt >= REPLAY_RETRY_DELAYS.length) {
                  // Let re-entry retry without immediately restarting this loop.
                  exhaustedReplay.current = {
                    threadId: activeThreadId,
                    messageId: streamingId,
                  };
                  yield { ...update, metadata };
                  return;
                }
                reconnect = true;
                yield { ...update, status: { type: "running" }, metadata };
                await waitForReplayRetry(
                  REPLAY_RETRY_DELAYS[attempt],
                  options.abortSignal
                );
              }
              if (!reconnect) return;
            }
          },
        });
      })
      .catch((error) => {
        if (!cancelled) {
          pending.delete(numericConversationId);
          log.error(
            `[HomeContent] Failed to resume conversation ${numericConversationId}:`,
            error
          );
        }
      });

    return () => {
      cancelled = true;
      pending.delete(numericConversationId);
    };
  }, [
    activeConversationId,
    activeThreadId,
    chatMode,
    isThreadRunning,
    ready,
    runtime,
    selectedAgent,
    handleGenerationStopped,
    resumedConversationIdsRef,
    loadDetail,
    invalidateDetail,
    reconciledSubmission,
  ]);
}
