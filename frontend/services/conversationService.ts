// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { t as translate } from "i18next";
import { isPlanningEnabled } from "@/lib/planning";
import type { ClarificationResponse } from "@/types/clarification";
import { API_ENDPOINTS, ApiError, fetchWithErrorHandling } from "./api";

import { chatConfig } from "@/const/chatConfig";
import { ErrorCode } from "@/const/errorCode";
import { getConversationResourceLimitMessage } from "@/const/errorMessageI18n";
import type {
  ApiMessageAnnotation,
  ConversationListResponse,
  ConversationListPage,
  ConversationListParams,
  ConversationQuestionPage,
  AgentConversationGroupPage,
  AgentGroupConversationPage,
  ApiConversationDetail,
  ConversationTarget,
  CreatorHistoryPage,
  ApiConversationResponse,
  WorkbenchPins,
} from "@/types/conversation";
import { getAuthHeaders, fetchWithAuth } from "@/lib/auth";
import log from "@/lib/logger";
import type { GenerateConversationTitleParams } from "@/lib/conversationTitle";
import type {
  ConversationKnowledgeScope,
  KnowledgeCapabilities,
  KnowledgeScopeUpdateResult,
} from "@/types/knowledgeScope";

// @ts-ignore
const fetch = fetchWithAuth;

export const CONVERSATION_PAGE_SIZE = 20;
export const CONVERSATION_HISTORY_TURN_LIMIT = 20;

// The browser uses the same public host and port for HTTP and WebSocket connections.
const getWebSocketUrl = (endpoint: string): string => {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const wsUrl = `${protocol}//${window.location.host}${endpoint}`;
  log.log(`[WebSocket] Connecting via server proxy: ${wsUrl}`);
  return wsUrl;
};

export const conversationService = {
  async getQuestions(id: number, cursor?: string, signal?: AbortSignal) {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.conversation.questions(id, cursor),
      { headers: getAuthHeaders(), signal }
    );
    const payload = (await response.json()) as {
      code: number;
      message: string;
      data?: ConversationQuestionPage;
    };
    if (
      payload.code !== 0 ||
      !Array.isArray(payload.data?.items) ||
      (payload.data.next_cursor !== null &&
        typeof payload.data.next_cursor !== "string")
    ) {
      throw new ApiError(
        payload.code,
        payload.message || "Invalid question directory response"
      );
    }
    return payload.data;
  },

  async getQuestionPreview(
    id: number,
    messageId: number,
    signal?: AbortSignal
  ) {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.conversation.questionPreview(id, messageId),
      { headers: getAuthHeaders(), signal }
    );
    const payload = (await response.json()) as {
      code: number;
      message: string;
      data?: { reply_excerpt: string };
    };
    if (payload.code !== 0 || typeof payload.data?.reply_excerpt !== "string") {
      throw new ApiError(
        payload.code,
        payload.message || "Invalid question preview response"
      );
    }
    return payload.data.reply_excerpt;
  },

  async getQuestionWindow(id: number, messageId: number, signal?: AbortSignal) {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.conversation.historyWindow(id, messageId),
      { headers: getAuthHeaders(), signal }
    );
    const payload = (await response.json()) as ApiConversationResponse;
    const detail = payload.data?.[0];
    if (payload.code !== 0 || !detail) {
      throw new ApiError(payload.code, payload.message);
    }
    return detail;
  },
  async getCreatorHistories(
    kind: ConversationTarget["type"],
    targetId: number
  ): Promise<CreatorHistoryPage> {
    const query = new URLSearchParams({
      kind,
      target_id: String(targetId),
    });
    const response = await fetchWithErrorHandling(
      `${API_ENDPOINTS.conversation.creatorHistories}?${query}`,
      {
        headers: getAuthHeaders(),
      }
    );
    const payload = await response.json();
    if (payload.code !== 0) throw new ApiError(payload.code, payload.message);
    return payload.data;
  },
  async bindTarget(id: number, target: ConversationTarget): Promise<void> {
    const response = await fetch(API_ENDPOINTS.conversation.target(id), {
      method: "PATCH",
      headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify(target),
    });
    if (!response.ok) throw new Error("Failed to bind conversation target");
  },
  async getAgentGroups(
    params: {
      limit?: number;
      cursor?: string | null;
      search?: string;
      includeAgentIds?: readonly number[];
      includeOther?: boolean;
    } = {}
  ): Promise<AgentConversationGroupPage> {
    const query = new URLSearchParams({ limit: String(params.limit ?? 10) });
    if (params.cursor) query.set("cursor", params.cursor);
    if (params.search?.trim()) query.set("search", params.search.trim());
    for (const agentId of params.includeAgentIds ?? []) {
      query.append("include_agent_id", String(agentId));
    }
    if (params.includeOther) query.set("include_other", "true");
    const response = await fetch(
      `${API_ENDPOINTS.conversation.agentGroups}?${query.toString()}`
    );
    const data = await response.json();
    if (!response.ok || data.code !== 0) {
      throw new ApiError(
        data.code || response.status,
        data.message || data.detail
      );
    }
    return data.data as AgentConversationGroupPage;
  },

  async getAgentGroupConversations(params: {
    groupKey: string;
    limit?: number;
    cursor?: string | null;
    search?: string;
  }): Promise<AgentGroupConversationPage> {
    const query = new URLSearchParams({ limit: String(params.limit ?? 10) });
    if (params.cursor) query.set("cursor", params.cursor);
    if (params.search?.trim()) query.set("search", params.search.trim());
    const response = await fetch(
      `${API_ENDPOINTS.conversation.agentGroupConversations(params.groupKey)}?${query.toString()}`
    );
    const data = await response.json();
    if (!response.ok || data.code !== 0) {
      throw new ApiError(
        data.code || response.status,
        data.message || data.detail
      );
    }
    return data.data as AgentGroupConversationPage;
  },

  async getAgentConversationIds(agentId: number): Promise<string[]> {
    const response = await fetch(
      API_ENDPOINTS.conversation.agentGroupConversationIds(agentId)
    );
    const data = await response.json();
    if (!response.ok || data.code !== 0) {
      throw new ApiError(
        data.code || response.status,
        data.message || data.detail
      );
    }
    return Array.isArray(data.data?.items)
      ? data.data.items.map((id: number | string) => String(id))
      : [];
  },

  async getWorkbenchPins(): Promise<WorkbenchPins> {
    const response = await fetch(API_ENDPOINTS.conversation.workbenchPins);
    const data = await response.json();
    if (!response.ok || data.code !== 0) {
      throw new ApiError(
        data.code || response.status,
        data.message || data.detail
      );
    }
    return data.data;
  },

  async setWorkbenchPin(
    conversationId: number,
    pinned: boolean
  ): Promise<WorkbenchPins> {
    const response = await fetch(
      API_ENDPOINTS.conversation.workbenchPin(conversationId),
      {
        method: "PUT",
        headers: getAuthHeaders(),
        body: JSON.stringify({ pinned }),
      }
    );
    const data = await response.json();
    if (!response.ok || data.code !== 0) {
      throw new ApiError(
        data.code || response.status,
        data.message || data.detail
      );
    }
    return data.data;
  },

  // Get conversation list
  async getList(
    params: ConversationListParams & {
      todayStartMs: number;
      weekStartMs: number;
    }
  ): Promise<ConversationListPage> {
    const query = new URLSearchParams({
      offset: String(params.offset),
      limit: String(params.limit),
      today_start_ms: String(params.todayStartMs),
      week_start_ms: String(params.weekStartMs),
    });
    if (params.conversationType) {
      query.set("conversation_type", params.conversationType);
    }
    if (params.cursor) query.set("cursor", params.cursor);
    const response = await fetch(
      `${API_ENDPOINTS.conversation.list}?${query.toString()}`
    );

    const data = (await response.json()) as ConversationListResponse;

    if (data.code === 0) {
      return data.data;
    }

    throw new ApiError(data.code, data.message);
  },

  // Get conversation detail
  async getById(
    conversationId: string,
    page?: {
      turnLimit: number;
      cursor?: string;
      newerCursor?: string;
      signal?: AbortSignal;
    }
  ): Promise<ApiConversationDetail> {
    const response = await fetch(
      page
        ? API_ENDPOINTS.conversation.historyPage(
            Number(conversationId),
            page.turnLimit,
            page.cursor,
            page.newerCursor
          )
        : API_ENDPOINTS.conversation.detail(Number(conversationId)),
      {
        method: "GET",
        headers: getAuthHeaders(),
        signal: page?.signal,
      }
    );

    const data = (await response.json()) as ApiConversationResponse;
    const conversationData = data.data?.[0];

    if (data.code === 0 && conversationData) {
      return conversationData;
    }

    throw new Error(`Conversation ${conversationId} not found`);
  },
  async updateKnowledgeScope(
    conversationId: number,
    scope: ConversationKnowledgeScope | null
  ): Promise<KnowledgeScopeUpdateResult> {
    const response = await fetch(
      API_ENDPOINTS.conversation.knowledgeScope(conversationId),
      {
        method: "PUT",
        headers: getAuthHeaders(),
        body: JSON.stringify({ scope }),
      }
    );

    const data = await response.json();

    if (!response.ok || data.code !== 0) {
      throw new ApiError(
        data.code || response.status,
        data.message || data.detail
      );
    }

    return data.data;
  },
  async updateWorkbenchConfig(
    conversationId: number,
    config: import("@/features/workbench").WorkbenchSessionConfig,
    expectedVersion: number
  ): Promise<{
    workbench_config: import("@/features/workbench").WorkbenchSessionConfig;
    workbench_config_version: number;
  }> {
    const response = await fetch(
      API_ENDPOINTS.conversation.workbenchConfig(conversationId),
      {
        method: "PATCH",
        headers: getAuthHeaders(),
        body: JSON.stringify({ config, expected_version: expectedVersion }),
      }
    );
    const data = await response.json();
    if (!response.ok || data.code !== 0) {
      throw new ApiError(
        data.detail?.code || data.code || response.status,
        data.detail?.message ||
          data.message ||
          "Workbench config update failed",
        data.detail
      );
    }
    return data.data;
  },

  async getKnowledgeCapabilities(
    agentId: number,
    versionNo?: number
  ): Promise<KnowledgeCapabilities> {
    const url = new URL(
      API_ENDPOINTS.agent.knowledgeCapabilities(agentId),
      globalThis.location.origin
    );

    if (versionNo !== undefined) {
      url.searchParams.set("version_no", String(versionNo));
    }

    const response = await fetch(url.toString(), {
      headers: getAuthHeaders(),
    });
    const data = await response.json();

    if (!response.ok || data.code !== 0) {
      throw new ApiError(
        data.code || response.status,
        data.message || data.detail
      );
    }

    return data.data;
  },

  // Create new conversation
  async create(title?: string) {
    const response = await fetch(API_ENDPOINTS.conversation.create, {
      method: "PUT",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        title: title || "new conversation",
      }),
    });

    const data = await response.json();

    if (data.code === 0) {
      return data.data;
    }

    throw new ApiError(data.code, data.message);
  },

  // Rename conversation
  async rename(
    conversationId: number,
    name: string,
    onlyIfDefaultTitle = false
  ) {
    const response = await fetch(API_ENDPOINTS.conversation.rename, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        conversation_id: conversationId,
        name,
        ...(onlyIfDefaultTitle ? { only_if_default_title: true } : {}),
      }),
    });

    const data = await response.json();

    if (data.code === 0) {
      return data.data;
    }

    throw new ApiError(data.code, data.message);
  },

  // Branch a conversation into a new one up to and including the given turn
  // (1-based). Returns the new conversation payload.
  async branch(
    conversationId: number,
    turnIndex: number,
    assistantMessageId?: string,
    answerIndex?: number,
    firstUserMessageId?: number
  ) {
    // Restored messages carry database IDs; live messages carry runtime UUIDs.
    const sourceMessageId =
      assistantMessageId && /^[1-9]\d*$/.test(assistantMessageId)
        ? Number(assistantMessageId)
        : undefined;
    const response = await fetch(API_ENDPOINTS.conversation.branch, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        conversation_id: conversationId,
        turn_index: turnIndex,
        source_message_id: Number.isSafeInteger(sourceMessageId)
          ? sourceMessageId
          : undefined,
        answer_index: answerIndex,
        first_user_message_id: firstUserMessageId,
      }),
    });

    const data = await response.json();

    if (data.code === 0) {
      return data.data;
    }

    throw new ApiError(data.code, data.message);
  },

  // Get conversation details
  async getDetail(
    conversationId: number,
    signal?: AbortSignal
  ): Promise<ApiConversationResponse> {
    try {
      const response = await fetch(
        API_ENDPOINTS.conversation.detail(conversationId),
        {
          method: "GET",
          headers: getAuthHeaders(),
          signal,
        }
      );

      // If the signal is aborted before the request returns, return early
      if (signal?.aborted) {
        return {
          code: -1,
          message: translate("ui.localization.requestCancelled"),
          data: [],
        };
      }

      const data = await response.json();

      if (data.code === 0) {
        return data;
      }

      throw new ApiError(data.code, data.message);
    } catch (error: any) {
      // If the error is caused by canceling the request, return a specific response instead of throwing an error
      if (
        (error instanceof Error && error.name === "AbortError") ||
        signal?.aborted
      ) {
        return {
          code: -1,
          message: translate("ui.localization.requestCancelled"),
          data: [],
        };
      }
      throw error;
    }
  },

  async createShare(params: {
    conversationId: number;
    mode: "all" | "selected";
    selected_user_message_ids?: number[];
    expire_time?: string | null;
    render_version?: "legacy" | "newchat";
  }) {
    const response = await fetch(
      API_ENDPOINTS.share.createConversation(params.conversationId),
      {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify({
          mode: params.mode,
          selected_user_message_ids: params.selected_user_message_ids || [],
          expire_time: params.expire_time || null,
          render_version: params.render_version || "legacy",
        }),
      }
    );

    const data = await response.json();
    if (data.code === 0) {
      return data.data;
    }
    throw new ApiError(
      data.code || -1,
      data.message || data.detail || "Failed to create share"
    );
  },

  async getShare(shareId: string, signal?: AbortSignal) {
    const response = await fetch(API_ENDPOINTS.share.detail(shareId), {
      method: "GET",
      signal,
    });
    const data = await response.json();
    if (data.code === 0) {
      return data.data;
    }
    throw new ApiError(
      data.code || -1,
      data.message || data.detail || "Failed to load share"
    );
  },

  // Delete conversation
  async delete(conversationId: number) {
    const response = await fetch(
      API_ENDPOINTS.conversation.delete(conversationId),
      {
        method: "DELETE",
        headers: getAuthHeaders(),
      }
    );

    const data = await response.json();

    if (data.code === 0) {
      return true;
    }

    throw new ApiError(data.code, data.message);
  },

  // Batch delete conversations
  async deleteBatch(conversationIds: number[]) {
    const response = await fetch(API_ENDPOINTS.conversation.batchDelete, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ conversation_ids: conversationIds }),
    });

    const data = await response.json();

    if (data.code === 0) {
      return data.data as { deleted_count: number; failed_ids: number[] };
    }

    throw new ApiError(data.code, data.message);
  },

  // Stop conversation agent
  async stop(runId: string | number, generation?: string, signal?: AbortSignal) {
    const url = API_ENDPOINTS.agent.stop(runId);
    const response = await fetch(
      generation ? `${url}?generation=${encodeURIComponent(generation)}` : url,
      {
        method: "GET",
        headers: getAuthHeaders(),
        signal,
      }
    );

    const data = await response.json();

    if (data.status === "success") {
      return true;
    }

    throw new ApiError(
      data.code || -1,
      data.message || data.detail || translate("ui.localization.stopFailed")
    );
  },

  // STT related functionality
  stt: {
    // Create WebSocket connection
    createWebSocket(): WebSocket {
      return new WebSocket(getWebSocketUrl(API_ENDPOINTS.stt.ws));
    },

    // Process audio data
    processAudioData(inputData: Float32Array): Int16Array {
      const pcmData = new Int16Array(inputData.length);
      for (let i = 0; i < inputData.length; i++) {
        const s = Math.max(-1, Math.min(1, inputData[i]));
        pcmData[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      return pcmData;
    },

    // Get audio configuration
    getAudioConstraints() {
      return {
        audio: {
          sampleRate: 16000,
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      };
    },

    // Get audio context configuration
    getAudioContextOptions() {
      return {
        sampleRate: 16000,
      };
    },
  },

  // Add TTS related functionality
  tts: {
    // Create WebSocket connection
    // TODO: explain why we need to create a WebSocket connection for TTS
    createWebSocket(): WebSocket {
      return new WebSocket(getWebSocketUrl(API_ENDPOINTS.tts.ws));
    },

    /** Use the authenticated tenant's default TTS model and collect its audio frames. */
    synthesize(text: string, signal: AbortSignal): Promise<Blob> {
      return new Promise((resolve, reject) => {
        signal.throwIfAborted();
        const socket = this.createWebSocket();
        socket.binaryType = "arraybuffer";
        const chunks: ArrayBuffer[] = [];
        let timer: ReturnType<typeof setTimeout>;

        const cleanup = () => {
          clearTimeout(timer);
          signal.removeEventListener("abort", abort);
          socket.onopen = null;
          socket.onmessage = null;
          socket.onerror = null;
          socket.onclose = null;
          socket.close();
        };
        const fail = (error: unknown) => {
          cleanup();
          reject(error);
        };
        const abort = () => fail(signal.reason);
        const resetTimeout = () => {
          clearTimeout(timer);
          timer = setTimeout(
            () => fail(new Error("TTS response timed out")),
            60_000
          );
        };

        signal.addEventListener("abort", abort, { once: true });
        resetTimeout();
        socket.onopen = () => {
          try {
            socket.send(JSON.stringify({ text }));
          } catch (error) {
            fail(error);
          }
        };
        socket.onmessage = ({ data }) => {
          if (data instanceof ArrayBuffer) {
            if (data.byteLength) {
              chunks.push(data);
              resetTimeout();
            }
            return;
          }
          try {
            const event = JSON.parse(data);
            if (event.error) {
              fail(new Error("TTS service returned an error"));
            } else if (event.status === "completed") {
              if (!chunks.length) {
                fail(new Error("TTS service returned no audio"));
                return;
              }
              cleanup();
              resolve(new Blob(chunks, { type: "audio/mpeg" }));
            }
          } catch (error) {
            fail(error);
          }
        };
        socket.onerror = () =>
          fail(new Error("TTS WebSocket connection failed"));
        socket.onclose = () =>
          fail(new Error("TTS WebSocket closed before completion"));
      });
    },

    // TTS playback status management
    createTTSService() {
      const audioRef = { current: null as HTMLAudioElement | null };
      const wsRef = { current: null as WebSocket | null };
      const audioChunksRef = { current: [] as Uint8Array[] };
      const mediaSourceRef = { current: null as MediaSource | null };
      const sourceBufferRef = { current: null as SourceBuffer | null };
      const isStreamingPlaybackRef = { current: false };
      const pendingChunksRef = { current: [] as Uint8Array[] };

      // Play audio (main entry)
      const playAudio = async (
        text: string,
        onStatusChange?: (
          status: (typeof chatConfig.ttsStatus)[keyof typeof chatConfig.ttsStatus]
        ) => void,
        ttsConfig?: {
          tenant_id?: string;
          model_name?: string;
          model_factory?: string;
          api_key?: string;
          model_appid?: string;
          access_token?: string;
          base_url?: string;
        }
      ): Promise<void> => {
        if (!text) return;

        try {
          onStatusChange?.(chatConfig.ttsStatus.GENERATING);
          audioChunksRef.current = [];
          pendingChunksRef.current = [];

          if (!window.MediaSource) {
            await playAudioTraditional(text, onStatusChange, ttsConfig);
            return;
          }

          await initStreamingPlayback(onStatusChange);

          const wsUrl = getWebSocketUrl(API_ENDPOINTS.tts.ws);
          const ws = new WebSocket(wsUrl);
          wsRef.current = ws;

          ws.onopen = () => {
            if (ws.readyState === WebSocket.OPEN) {
              ws.send(JSON.stringify({ text, ...ttsConfig }));
            }
          };

          ws.onmessage = async (event) => {
            try {
              if (event.data instanceof Blob) {
                const arrayBuffer = await event.data.arrayBuffer();
                const uint8Array = new Uint8Array(arrayBuffer);
                if (uint8Array.length > 0) {
                  if (isStreamingPlaybackRef.current) {
                    await handleStreamingAudioChunk(uint8Array, onStatusChange);
                  } else {
                    audioChunksRef.current.push(uint8Array);
                  }
                }
              } else if (event.data instanceof ArrayBuffer) {
                const uint8Array = new Uint8Array(event.data);
                if (uint8Array.length > 0) {
                  if (isStreamingPlaybackRef.current) {
                    await handleStreamingAudioChunk(uint8Array, onStatusChange);
                  } else {
                    audioChunksRef.current.push(uint8Array);
                  }
                }
              } else if (typeof event.data === "string") {
                try {
                  const data = JSON.parse(event.data);
                  if (data.status === "completed") {
                    if (isStreamingPlaybackRef.current) {
                      await finalizeStreamingPlayback();
                    } else {
                      if (audioChunksRef.current.length > 0) {
                        playAudioChunks(onStatusChange);
                      } else {
                        onStatusChange?.(chatConfig.ttsStatus.ERROR);
                        setTimeout(
                          () => onStatusChange?.(chatConfig.ttsStatus.IDLE),
                          2000
                        );
                      }
                    }

                    setTimeout(() => {
                      if (wsRef.current) {
                        wsRef.current.close();
                        wsRef.current = null;
                      }
                    }, 100);
                  } else if (data.error) {
                    onStatusChange?.(chatConfig.ttsStatus.ERROR);
                    setTimeout(
                      () => onStatusChange?.(chatConfig.ttsStatus.IDLE),
                      2000
                    );
                    cleanupStreamingPlayback();
                    if (wsRef.current) {
                      wsRef.current.close();
                      wsRef.current = null;
                    }
                  }
                } catch (e) {
                  // JSON parse error
                }
              }
            } catch (error) {
              // Message handling error
            }
          };

          ws.onerror = () => {
            onStatusChange?.(chatConfig.ttsStatus.ERROR);
            setTimeout(() => onStatusChange?.(chatConfig.ttsStatus.IDLE), 2000);
            cleanupStreamingPlayback();
          };

          ws.onclose = (event) => {
            wsRef.current = null;
            if (event.code !== 1000) {
              onStatusChange?.(chatConfig.ttsStatus.ERROR);
              setTimeout(
                () => onStatusChange?.(chatConfig.ttsStatus.IDLE),
                2000
              );
              cleanupStreamingPlayback();
            }
          };
        } catch (error) {
          onStatusChange?.(chatConfig.ttsStatus.ERROR);
          setTimeout(() => onStatusChange?.(chatConfig.ttsStatus.IDLE), 2000);
          cleanupStreamingPlayback();
        }
      };

      // Initialize streaming playback
      const initStreamingPlayback = async (
        onStatusChange?: (
          status: (typeof chatConfig.ttsStatus)[keyof typeof chatConfig.ttsStatus]
        ) => void
      ): Promise<void> => {
        return new Promise((resolve, reject) => {
          try {
            const mediaSource = new MediaSource();
            mediaSourceRef.current = mediaSource;

            if (audioRef.current) {
              audioRef.current.pause();
              audioRef.current = null;
            }

            const audio = new Audio();
            audio.src = URL.createObjectURL(mediaSource);
            audioRef.current = audio;

            audio.oncanplay = () => {
              onStatusChange?.("playing");
            };

            audio.onended = () => {
              onStatusChange?.("idle");
              cleanupStreamingPlayback();
            };

            audio.onerror = () => {
              onStatusChange?.("error");
              setTimeout(() => onStatusChange?.("idle"), 2000);
              cleanupStreamingPlayback();
            };

            mediaSource.addEventListener("sourceopen", () => {
              try {
                const sourceBuffer = mediaSource.addSourceBuffer("audio/mpeg");
                sourceBufferRef.current = sourceBuffer;

                sourceBuffer.addEventListener("updateend", () => {
                  processPendingChunks();
                });

                sourceBuffer.addEventListener("error", () => {
                  onStatusChange?.("error");
                  setTimeout(() => onStatusChange?.("idle"), 2000);
                });

                isStreamingPlaybackRef.current = true;
                resolve();
              } catch (error) {
                reject(error);
              }
            });

            mediaSource.addEventListener("sourceclose", () => {
              isStreamingPlaybackRef.current = false;
            });

            mediaSource.addEventListener("error", (e) => {
              reject(e);
            });
          } catch (error) {
            reject(error);
          }
        });
      };

      // Process streaming audio chunks
      const handleStreamingAudioChunk = async (
        chunk: Uint8Array,
        onStatusChange?: (
          status: (typeof chatConfig.ttsStatus)[keyof typeof chatConfig.ttsStatus]
        ) => void
      ) => {
        if (!isStreamingPlaybackRef.current || !sourceBufferRef.current) {
          pendingChunksRef.current.push(chunk);
          return;
        }

        try {
          if (sourceBufferRef.current.updating) {
            pendingChunksRef.current.push(chunk);
          } else {
            sourceBufferRef.current.appendBuffer(
              chunk.buffer.slice(0) as ArrayBuffer
            );

            if (
              audioRef.current &&
              audioRef.current.paused &&
              audioRef.current.readyState >= 2
            ) {
              try {
                await audioRef.current.play();
                onStatusChange?.("playing");
              } catch (playError) {
                // Auto-play failed
              }
            }
          }
        } catch (error) {
          cleanupStreamingPlayback();
          audioChunksRef.current.push(chunk);
          audioChunksRef.current.push(...pendingChunksRef.current);
          pendingChunksRef.current = [];
          isStreamingPlaybackRef.current = false;
        }
      };

      // Process pending audio chunks
      const processPendingChunks = () => {
        if (
          !sourceBufferRef.current ||
          sourceBufferRef.current.updating ||
          pendingChunksRef.current.length === 0
        ) {
          return;
        }

        try {
          const chunk = pendingChunksRef.current.shift();
          if (chunk) {
            sourceBufferRef.current.appendBuffer(
              chunk.buffer.slice(0) as ArrayBuffer
            );
          }
        } catch (error) {
          // Processing error
        }
      };

      // Complete streaming playback
      const finalizeStreamingPlayback = async () => {
        if (pendingChunksRef.current.length > 0 && sourceBufferRef.current) {
          const waitForPending = () => {
            return new Promise<void>((resolve) => {
              const checkPending = () => {
                if (
                  pendingChunksRef.current.length === 0 ||
                  !sourceBufferRef.current?.updating
                ) {
                  resolve();
                } else {
                  setTimeout(checkPending, 100);
                }
              };
              checkPending();
            });
          };

          await waitForPending();
        }

        if (
          mediaSourceRef.current &&
          mediaSourceRef.current.readyState === "open"
        ) {
          try {
            mediaSourceRef.current.endOfStream();
          } catch (error) {
            // End stream error
          }
        }
      };

      // Clean up streaming playback resources
      const cleanupStreamingPlayback = () => {
        isStreamingPlaybackRef.current = false;
        pendingChunksRef.current = [];

        if (sourceBufferRef.current) {
          sourceBufferRef.current = null;
        }

        if (mediaSourceRef.current) {
          try {
            if (mediaSourceRef.current.readyState === "open") {
              mediaSourceRef.current.endOfStream();
            }
          } catch (error) {
            // Already closed
          }
          mediaSourceRef.current = null;
        }

        if (audioRef.current && audioRef.current.src.startsWith("blob:")) {
          URL.revokeObjectURL(audioRef.current.src);
        }
      };

      // Traditional playback method
      const playAudioTraditional = async (
        text: string,
        onStatusChange?: (
          status: (typeof chatConfig.ttsStatus)[keyof typeof chatConfig.ttsStatus]
        ) => void,
        ttsConfig?: {
          tenant_id?: string;
          model_name?: string;
          model_factory?: string;
          api_key?: string;
          model_appid?: string;
          access_token?: string;
          base_url?: string;
        }
      ) => {
        audioChunksRef.current = [];
        const wsUrl = getWebSocketUrl(API_ENDPOINTS.tts.ws);
        const ws = new WebSocket(wsUrl);
        wsRef.current = ws;

        ws.onopen = () => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ text, ...ttsConfig }));
          }
        };

        ws.onmessage = async (event) => {
          try {
            if (event.data instanceof Blob) {
              const arrayBuffer = await event.data.arrayBuffer();
              const uint8Array = new Uint8Array(arrayBuffer);
              if (uint8Array.length > 0) {
                audioChunksRef.current.push(uint8Array);
              }
            } else if (event.data instanceof ArrayBuffer) {
              const uint8Array = new Uint8Array(event.data);
              if (uint8Array.length > 0) {
                audioChunksRef.current.push(uint8Array);
              }
            } else if (typeof event.data === "string") {
              try {
                const data = JSON.parse(event.data);
                if (data.status === "completed") {
                  setTimeout(() => {
                    if (wsRef.current) {
                      wsRef.current.close();
                      wsRef.current = null;
                    }
                  }, 100);

                  if (audioChunksRef.current.length > 0) {
                    playAudioChunks(onStatusChange);
                  } else {
                    onStatusChange?.(chatConfig.ttsStatus.ERROR);
                    setTimeout(
                      () => onStatusChange?.(chatConfig.ttsStatus.IDLE),
                      2000
                    );
                  }
                } else if (data.error) {
                  onStatusChange?.(chatConfig.ttsStatus.ERROR);
                  setTimeout(
                    () => onStatusChange?.(chatConfig.ttsStatus.IDLE),
                    2000
                  );
                  if (wsRef.current) {
                    wsRef.current.close();
                    wsRef.current = null;
                  }
                }
              } catch (e) {
                // Parse error
              }
            }
          } catch (error) {
            // Message error
          }
        };

        ws.onerror = () => {
          onStatusChange?.(chatConfig.ttsStatus.ERROR);
          setTimeout(() => onStatusChange?.(chatConfig.ttsStatus.IDLE), 2000);
        };

        ws.onclose = () => {
          wsRef.current = null;
        };
      };

      // Play audio chunks (traditional mode)
      const playAudioChunks = (
        onStatusChange?: (
          status: (typeof chatConfig.ttsStatus)[keyof typeof chatConfig.ttsStatus]
        ) => void
      ) => {
        if (audioChunksRef.current.length === 0) {
          onStatusChange?.("idle");
          return;
        }

        try {
          const validChunks = audioChunksRef.current.filter(
            (chunk) => chunk && chunk.length > 0
          );

          if (validChunks.length === 0) {
            onStatusChange?.(chatConfig.ttsStatus.ERROR);
            setTimeout(() => onStatusChange?.(chatConfig.ttsStatus.IDLE), 2000);
            return;
          }

          const chunkHashes = new Set();
          const uniqueChunks = [];

          for (let i = 0; i < validChunks.length; i++) {
            const chunk = validChunks[i];
            const hashData =
              chunk.length > 32
                ? Array.from(chunk.slice(0, 16)).concat(
                    Array.from(chunk.slice(-16))
                  )
                : Array.from(chunk);
            const hash = hashData.join(",");

            if (!chunkHashes.has(hash)) {
              chunkHashes.add(hash);
              uniqueChunks.push(chunk);
            }
          }

          const totalLength = uniqueChunks.reduce(
            (sum, chunk) => sum + chunk.length,
            0
          );
          const combinedArray = new Uint8Array(totalLength);
          let offset = 0;

          for (let i = 0; i < uniqueChunks.length; i++) {
            const chunk = uniqueChunks[i];

            if (offset + chunk.length > totalLength) {
              continue;
            }

            combinedArray.set(chunk, offset);
            offset += chunk.length;
          }

          const finalArray =
            offset === totalLength
              ? combinedArray
              : combinedArray.slice(0, offset);

          if (finalArray.length < 100) {
            onStatusChange?.(chatConfig.ttsStatus.ERROR);
            setTimeout(() => onStatusChange?.(chatConfig.ttsStatus.IDLE), 2000);
            return;
          }

          const hasValidMP3Header =
            finalArray.length >= 3 &&
            ((finalArray[0] === 0xff && (finalArray[1] & 0xe0) === 0xe0) ||
              (finalArray[0] === 0x49 &&
                finalArray[1] === 0x44 &&
                finalArray[2] === 0x33));

          if (!hasValidMP3Header) {
            onStatusChange?.(chatConfig.ttsStatus.ERROR);
            setTimeout(() => onStatusChange?.(chatConfig.ttsStatus.IDLE), 2000);
            return;
          }

          const audioBlob = new Blob([finalArray], { type: "audio/mpeg" });
          const audioUrl = URL.createObjectURL(audioBlob);

          if (audioRef.current) {
            audioRef.current.pause();
            audioRef.current = null;
          }

          const audio = new Audio(audioUrl);
          audioRef.current = audio;

          audio.oncanplay = () => {
            onStatusChange?.("playing");
          };

          audio.onended = () => {
            onStatusChange?.(chatConfig.ttsStatus.IDLE);
            URL.revokeObjectURL(audioUrl);
            audioRef.current = null;
            audioChunksRef.current = [];
          };

          audio.onerror = () => {
            onStatusChange?.(chatConfig.ttsStatus.ERROR);
            setTimeout(() => onStatusChange?.(chatConfig.ttsStatus.IDLE), 2000);
            URL.revokeObjectURL(audioUrl);
            audioRef.current = null;
            audioChunksRef.current = [];
          };

          audio
            .play()
            .then(() => {
              onStatusChange?.("playing");
            })
            .catch(() => {
              onStatusChange?.(chatConfig.ttsStatus.ERROR);
              setTimeout(
                () => onStatusChange?.(chatConfig.ttsStatus.IDLE),
                2000
              );
              URL.revokeObjectURL(audioUrl);
              audioChunksRef.current = [];
            });
        } catch (error) {
          onStatusChange?.(chatConfig.ttsStatus.ERROR);
          setTimeout(() => onStatusChange?.(chatConfig.ttsStatus.IDLE), 2000);
          audioChunksRef.current = [];
        }
      };

      // stop audio
      const stopAudio = () => {
        if (wsRef.current) {
          wsRef.current.close();
          wsRef.current = null;
        }

        if (audioRef.current) {
          audioRef.current.pause();
          audioRef.current = null;
        }

        cleanupStreamingPlayback();
        audioChunksRef.current = [];
      };

      // clean up resources
      const cleanup = () => {
        stopAudio();
        cleanupStreamingPlayback();
      };

      return {
        playAudio,
        stopAudio,
        cleanup,
      };
    },
  },

  // Add file preprocess method
  async preprocessFiles(
    query: string,
    files: File[],
    conversationId?: number,
    signal?: AbortSignal
  ): Promise<ReadableStreamDefaultReader<Uint8Array>> {
    try {
      // Use FormData to handle file upload
      const formData = new FormData();
      formData.append("query", query);

      // Add files
      if (files && files.length > 0) {
        files.forEach((file) => {
          formData.append("files", file);
        });
      }

      // Build URL with conversation_id as query parameter
      let url = API_ENDPOINTS.storage.preprocess;
      if (conversationId !== undefined && conversationId !== null) {
        url += `?conversation_id=${conversationId}`;
      }

      const response = await fetch(url, {
        method: "POST",
        body: formData,
        signal,
      });

      // Check if the response is successful
      if (!response.ok) {
        // Handle specific HTTP status codes with error codes for internationalization
        if (response.status === 413) {
          throw new Error("REQUEST_ENTITY_TOO_LARGE");
        } else {
          throw new Error("FILE_PARSING_FAILED");
        }
      }

      if (!response.body) {
        throw new Error("Response body is null");
      }

      return response.body.getReader();
    } catch (error) {
      // If the error is caused by canceling the request, return a specific response instead of throwing an error
      if (error instanceof Error && error.name === "AbortError") {
        throw new Error("Request has been aborted");
      }
      // Other errors are thrown normally
      throw error;
    }
  },

  async getFirstSubmission(id: string, signal?: AbortSignal): Promise<{
    conversation_id: number;
    run_id: string;
    status: "queued" | "admitted" | "failed" | "stopped";
    /** A stopped or failed first turn saved model and knowledge choices before admission. */
    configuration_saved?: boolean;
    error_code?: string;
    title?: string | null;
  } | null> {
    try {
      const response = await fetch(API_ENDPOINTS.agent.firstSubmission, {
        headers: { ...getAuthHeaders(), "Idempotency-Key": id },
        cache: "no-store",
        signal: signal ?? AbortSignal.timeout(5_000),
      });
      if (!response.ok) return null;
      return await response.json();
    } catch {
      return null;
    }
  },

  async retryFirstSubmission(id: string, body: string) {
    const response = await fetch(API_ENDPOINTS.agent.run, {
      method: "POST",
      headers: { ...getAuthHeaders(), "Idempotency-Key": id },
      body,
    });
    await response.body?.cancel();
  },

  async runAgent(
    params: {
      query: string;
      clarification_response?: ClarificationResponse;
      annotations?: ApiMessageAnnotation[];
      conversation_id?: number;
      history: Array<{ role: string; content: string }>;
      files?: File[];
      minio_files?: Array<{
        object_name?: string;
        name: string;
        type: string;
        size: number;
        url?: string;
        presigned_url?: string;
        description?: string;
      }>;
      agent_id?: number; // Add agent_id parameter
      target?: ConversationTarget;
      model_id?: number; // Optional model override
      model_parameter_preferences?: Record<string, Record<string, unknown>>;
      version_no?: number; // Optional version override
      is_debug?: boolean; // Add debug mode parameter
      is_resume?: boolean; // Add resume mode parameter for streaming recovery
      resume_message_id?: number;
      enable_plan?: boolean;
      knowledge_scope?: ConversationKnowledgeScope;
      metadata?: Record<string, unknown> | null;
      expected_metadata_version?: number;
      entrypoint?: "workbench" | "automation";
      workbench?: import("@/features/workbench").WorkbenchSessionConfig;
      expected_workbench_config_version?: number;
      runtime_mode?: "nl2agent" | "nl2skill";
      persist_history?: boolean;
      creation_confirmation_message_id?: number;
      request_id?: string;
      retry_message_index?: number;
      retry_user_message_id?: number;
      workbench_config?: import("@/features/workbench").WorkbenchSessionConfig;
      draft_snapshot?: Record<string, unknown>;
      language?: "zh" | "en";
    },
    signal?: AbortSignal,
    onConversationId?: (id: string, titleManaged?: boolean) => void,
    onRuntimeMetadataVersion?: (version: number) => void,
    onRunId?: (id: string) => void,
    onWorkbenchConfigVersion?: (version: number) => void,
    onUserMessage?: (id: number, index: number) => void,
    prepareSubmission?: (body: string) => string
  ): Promise<
    ReadableStreamDefaultReader<Uint8Array> | { type: "json"; data: unknown }
  > {
    try {
      // Construct request parameters
      const requestParams: any = {
        query: params.query,
        conversation_id: params.conversation_id,
        history: params.history,
        minio_files: params.minio_files || null,
        is_debug: params.is_debug || false,
        enable_plan: isPlanningEnabled(
          params.enable_plan,
          params.entrypoint,
          params.runtime_mode
        ),
      };
      if (
        !params.is_resume &&
        !params.runtime_mode &&
        params.clarification_response
      ) {
        requestParams.clarification_response = params.clarification_response;
      }
      if (
        !params.is_resume &&
        !params.runtime_mode &&
        params.annotations?.length
      ) {
        requestParams.annotations = params.annotations;
      }
      if (params.runtime_mode === "nl2skill") {
        requestParams.draft_snapshot = params.draft_snapshot;
        requestParams.language = params.language;
      }
      if (params.runtime_mode) {
        if (!params.is_resume && params.request_id)
          requestParams.request_id = params.request_id;
        requestParams.persist_history = true;
        requestParams.workbench_config = params.workbench_config;
      }
      if (params.retry_message_index !== undefined) {
        requestParams.retry_message_index = params.retry_message_index;
      }
      if (params.retry_user_message_id !== undefined) {
        requestParams.retry_user_message_id = params.retry_user_message_id;
      }
      // Only include conversation_id if it has a value
      if (
        params.conversation_id !== undefined &&
        params.conversation_id !== null
      ) {
        requestParams.conversation_id = params.conversation_id;
      }

      if (params.target) requestParams.target = params.target;
      if (params.creation_confirmation_message_id !== undefined) {
        requestParams.creation_confirmation_message_id =
          params.creation_confirmation_message_id;
      }

      // Only include agent_id if it has a value
      if (params.agent_id !== undefined && params.agent_id !== null) {
        requestParams.agent_id = params.agent_id;
      }
      if (params.model_id !== undefined && params.model_id !== null) {
        requestParams.model_id = params.model_id;
      }
      if (params.model_parameter_preferences !== undefined) {
        requestParams.model_parameter_preferences =
          params.model_parameter_preferences;
      }
      if (params.version_no !== undefined && params.version_no !== null) {
        requestParams.version_no = params.version_no;
      }
      if (params.knowledge_scope !== undefined) {
        requestParams.knowledge_scope = params.knowledge_scope;
      }
      if (params.metadata !== undefined) {
        requestParams.metadata = params.metadata;
      }
      if (params.expected_metadata_version !== undefined) {
        requestParams.expected_metadata_version =
          params.expected_metadata_version;
      }
      if (params.entrypoint !== undefined) {
        requestParams.entrypoint = params.entrypoint;
      }
      if (params.workbench !== undefined) {
        requestParams.workbench = params.workbench;
      }
      if (params.expected_workbench_config_version !== undefined) {
        requestParams.expected_workbench_config_version =
          params.expected_workbench_config_version;
      }

      // Build URL with query parameters for resume mode
      let url = API_ENDPOINTS.agent.run;
      if (params.runtime_mode === "nl2agent") {
        url = API_ENDPOINTS.agent.nl2agentRun;
      } else if (params.runtime_mode === "nl2skill") {
        url = API_ENDPOINTS.skills.nl2skillRun;
      }
      const queryParams = new URLSearchParams();
      if (params.is_resume) {
        queryParams.append("resume", "true");
        if (params.resume_message_id !== undefined) {
          requestParams.resume_message_id = params.resume_message_id;
        }
      }
      if (queryParams.toString()) {
        url = `${url}?${queryParams.toString()}`;
      }

      const body = JSON.stringify(requestParams);
      const submissionId = prepareSubmission?.(body);
      const response = await fetch(url, {
        method: "POST",
        headers: {
          ...getAuthHeaders(),
          ...(submissionId ? { "Idempotency-Key": submissionId } : {}),
        },
        body,
        signal,
      });

      if (response.headers.get("X-Stream-Status") === "conflict") {
        await response.body?.cancel();
        throw new Error("agent_run_conflict");
      }

      const conversationId = response.headers.get("conversation_id");
      if (conversationId && onConversationId) {
        if (response.headers.get("X-Conversation-Title-Managed") === "true") {
          onConversationId(conversationId, true);
        } else {
          onConversationId(conversationId);
        }
      }
      const runId = response.headers.get("run_id");
      const userId = response.headers.get("X-User-Message-Id");
      const userIndex = response.headers.get("X-User-Message-Index");
      if (response.ok && userId !== null && userIndex !== null) {
        const id = Number(userId),
          index = Number(userIndex);
        if (
          Number.isSafeInteger(id) &&
          id > 0 &&
          Number.isSafeInteger(index) &&
          index >= 0
        ) {
          onUserMessage?.(id, index);
        }
      }
      if (runId && onRunId) {
        onRunId(runId);
      }
      const runtimeMetadataVersion = response.headers.get(
        "X-Runtime-Metadata-Version"
      );
      if (runtimeMetadataVersion !== null && onRuntimeMetadataVersion) {
        const parsedVersion = Number(runtimeMetadataVersion);
        if (Number.isInteger(parsedVersion) && parsedVersion >= 0) {
          onRuntimeMetadataVersion(parsedVersion);
        }
      }
      const workbenchConfigVersion = response.headers.get(
        "X-Workbench-Config-Version"
      );
      if (workbenchConfigVersion !== null && onWorkbenchConfigVersion) {
        const parsedVersion = Number(workbenchConfigVersion);
        if (Number.isInteger(parsedVersion) && parsedVersion >= 0) {
          onWorkbenchConfigVersion(parsedVersion);
        }
      }

      if (!response.ok) {
        let errorMessage = `HTTP ${response.status}: ${response.statusText}`;
        let code: string | number = response.status;
        let details: Record<string, unknown> | undefined;
        try {
          const errorData = await response.json();
          const detail = errorData.detail;
          const payload =
            detail && typeof detail === "object" && !Array.isArray(detail)
              ? detail
              : errorData.message &&
                  typeof errorData.message === "object" &&
                  !Array.isArray(errorData.message)
                ? errorData.message
                : errorData;
          const payloadCode = payload?.code ?? errorData?.code;
          if (
            typeof payloadCode === "string" ||
            typeof payloadCode === "number"
          ) {
            code = payloadCode;
          }
          const payloadMessage = payload?.message ?? errorData?.message;
          if (typeof payloadMessage === "string") {
            errorMessage = payloadMessage;
          } else if (typeof detail === "string") {
            errorMessage = detail;
          }

          if (payload?.details && typeof payload.details === "object") {
            details = payload.details as Record<string, unknown>;
          } else if (typeof payload?.current_version === "number") {
            details = { current_version: payload.current_version };
          }
        } catch {
          // Preserve the HTTP status when the error response is not JSON.
        }
        throw new ApiError(code, errorMessage, details);
      }

      if (!response.body) {
        throw new Error("Response body is null");
      }

      // Check content-type to distinguish JSON response from SSE stream
      const contentType = response.headers.get("content-type") || "";
      if (contentType.includes("application/json")) {
        // JSON response (e.g., from resume mode when agent finished)
        const data = await response.json();
        return { type: "json", data };
      }

      return response.body.getReader();
    } catch (error: any) {
      if (error instanceof ApiError) {
        if (
          params.is_debug &&
          (error.code === 403 || error.code === ErrorCode.FORBIDDEN)
        ) {
          throw new ApiError(
            error.code,
            translate("agent.debug.permissionDenied"),
            error.details
          );
        }
        if (error.code === "THREAD_POOL_CAPACITY_FULL") {
          throw new ApiError(
            error.code,
            translate("chat.threadPoolCapacityFull"),
            error.details
          );
        }
        if (error.code === "THREAD_POOL_QUEUE_TIMEOUT") {
          throw new ApiError(
            error.code,
            translate("chat.threadPoolQueueTimeout"),
            error.details
          );
        }
        const limitMessage = getConversationResourceLimitMessage(
          error,
          translate
        );
        if (limitMessage) {
          throw new ApiError(error.code, limitMessage, error.details);
        }
      }
      if (
        error instanceof ApiError &&
        error.code === "analysis_model_not_available"
      ) {
        throw new ApiError(
          error.code,
          translate("agent.error.analysisModelUnavailable"),
          error.details
        );
      }
      if (
        error instanceof ApiError &&
        error.code === "model_capacity_not_configured"
      ) {
        throw new ApiError(
          error.code,
          translate("modelProfile.capacityNotConfigured")
        );
      }
      if (error instanceof ApiError && error.code === "model_not_available") {
        // The shared request interceptor rejects HTTP errors before response parsing.
        const agentName = error.details?.agent_name;
        throw new ApiError(
          error.code,
          typeof agentName === "string" && agentName.trim()
            ? translate("agent.error.noAvailableModel", { agentName })
            : translate("agent.error.modelUnavailable"),
          error.details
        );
      }
      // If the error is caused by canceling the request, return a specific response instead of throwing an error
      if (error instanceof Error && error.name === "AbortError") {
        log.log("Agent请求已被取消");
        throw new Error(translate("ui.localization.requestWasCancelled"));
      }
      // Other errors are thrown normally
      throw error;
    }
  },

  // Generate conversation title from user question
  async generateTitle(params: GenerateConversationTitleParams) {
    const response = await fetch(API_ENDPOINTS.conversation.generateTitle, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify(params),
    });

    const data = await response.json();

    if (data.code === 0) {
      return data.data;
    }

    throw new ApiError(data.code, data.message);
  },

  async setOnlineEvolution(
    id: number,
    enabled: boolean,
    expected_epoch: number
  ): Promise<{ conversation_id: number; enabled: boolean; epoch: number }> {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.conversation.onlineEvolution(id),
      {
        method: "PATCH",
        headers: getAuthHeaders(),
        body: JSON.stringify({ enabled, expected_epoch }),
      }
    );
    return response.json();
  },
  // Like/dislike message
  async updateOpinion(params: {
    message_id: number;
    opinion: "Y" | "N" | null;
    reply_revision?: number;
    feedback_revision?: number;
    comment?: string | null;
  }) {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.conversation.opinion,
      {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify(params),
      }
    );
    const data = await response.json();
    if (data.code === 0) {
      return true;
    }
    throw new ApiError(data.code, data.message);
  },

  // Get message_id by conversationId and messageIndex
  async getMessageId(conversationId: number, messageIndex: number) {
    const response = await fetch(API_ENDPOINTS.conversation.messageId, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        conversation_id: conversationId,
        message_index: messageIndex,
      }),
    });

    const data = await response.json();

    if (data.code === 0) {
      return data.data;
    }

    throw new ApiError(data.code, data.message);
  },
};
