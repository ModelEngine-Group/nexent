// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";

import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { stripAnsiControlSequences } from "@/lib/ansi";
import {
  getAcknowledgedConversationUsers,
  subscribeToAcknowledgedConversationUsers,
} from "@/lib/conversationRetry";
import { conversationService } from "@/services/conversationService";
import type { ApiConversationDetail } from "@/types/conversation";
import {
  mergeQuestionDirectory,
  questionDirectoryId,
  type QuestionDirectoryEntry,
} from "../utils/question-directory";

export function useConversationQuestionDirectory(
  conversationId: number | undefined,
  visible: QuestionDirectoryEntry[]
) {
  const { user } = useAuthorizationContext();
  const { t } = useTranslation();
  const acknowledgedUsers = useSyncExternalStore(
    subscribeToAcknowledgedConversationUsers,
    getAcknowledgedConversationUsers,
    getAcknowledgedConversationUsers
  );
  const queryKey = ["conversation-questions", user?.tenantId, user?.id, conversationId];
  // Refresh the first page on return without replaying previously loaded pages.
  const recent = useQuery({
    queryKey,
    enabled: conversationId != null && Boolean(user),
    queryFn: ({ signal }) => conversationService.getQuestions(conversationId!, undefined, signal),
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
  const olderCursor = recent.data?.next_cursor ?? undefined;
  const older = useInfiniteQuery({
    queryKey: [...queryKey, "older", olderCursor],
    enabled: false,
    initialPageParam: olderCursor,
    queryFn: ({ pageParam, signal }) =>
      conversationService.getQuestions(conversationId!, pageParam, signal),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    retry: false,
  });
  const questions = useMemo(() => {
    if (conversationId == null) return visible;
    const loaded = visible.map((question) => {
      const id = acknowledgedUsers.get(question.messageId)?.retry_user_message_id;
      return id === undefined ? question : { ...question, serverMessageId: String(id) };
    });
    if (!recent.data) return loaded;
    const visibleById = new Map(loaded.map((question) => [questionDirectoryId(question), question]));
    const persisted = new Map<string, QuestionDirectoryEntry>();
    for (const page of [recent.data, ...(older.data?.pages ?? [])].reverse()) {
      for (const question of page.items) {
        const id = String(question.message_id);
        const local = visibleById.get(id);
        const summary = local?.summary || question.summary ||
          t(question.has_attachment ? "chat.questions.attachment" : "chat.questions.userMessage");
        persisted.set(id, {
          key: local?.key ?? id,
          messageId: local?.messageId ?? id,
          serverMessageId: local?.serverMessageId,
          summary,
          fullText: local?.fullText || question.summary || summary,
          replyText: local?.replyText ?? "",
          kind: question.has_attachment && !question.summary ? "attachment" : "text",
          createdAt: question.create_time,
        });
      }
    }
    return mergeQuestionDirectory(persisted, loaded);
  }, [acknowledgedUsers, conversationId, older.data, recent.data, t, visible]);

  const failed = recent.isError || older.isError;
  const busy = recent.isFetching || older.isFetching;
  const canLoadOlder = Boolean(olderCursor && (!older.data || older.hasNextPage));
  return {
    questions,
    paging: conversationId == null ? undefined : {
      canLoad: canLoadOlder || failed,
      busy,
      failed,
      load: () => {
        if (!user || busy) return;
        if (recent.isError) void recent.refetch({ cancelRefetch: false });
        else if (canLoadOlder) void older.fetchNextPage({ cancelRefetch: false });
      },
    },
  };
}

export function QuestionReplyPreview({
  conversationId,
  messageId,
}: {
  conversationId: number;
  messageId: number;
}) {
  const { user } = useAuthorizationContext();
  const { t } = useTranslation();
  const reply = useQuery({
    queryKey: ["conversation-question-preview", user?.tenantId, user?.id, conversationId, messageId],
    // Keep a single small request across quick hover, focus and tooltip remounts.
    queryFn: () => conversationService.getQuestionPreview(conversationId, messageId),
    enabled: Boolean(user),
    staleTime: 60_000,
    refetchOnWindowFocus: false,
    retry: false,
  });
  if (reply.isLoading) return t("common.loading");
  if (reply.isError) return t("chat.questions.previewFailed");
  return stripAnsiControlSequences(reply.data ?? "").trim() || t("chat.questions.noReply");
}

export function useQuestionHistoryWindow(conversationId: number | undefined) {
  const request = useRef<AbortController | null>(null);
  const [selection, setSelection] = useState<{
    conversationId: number;
    target: string;
    detail: ApiConversationDetail;
  } | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  const close = useCallback(() => {
    request.current?.abort();
    request.current = null;
    setSelection(null);
    setLoading(false);
    setFailed(false);
  }, []);

  useEffect(() => {
    close();
    return () => request.current?.abort();
  }, [conversationId, close]);

  const open = useCallback(async (target: string) => {
    if (conversationId == null || !/^[1-9]\d*$/.test(target)) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setFailed(false);
    try {
      const detail = await conversationService.getQuestionWindow(
        conversationId, Number(target), controller.signal
      );
      if (!controller.signal.aborted) setSelection({ conversationId, target, detail });
    } catch {
      if (!controller.signal.aborted) setFailed(true);
    } finally {
      if (request.current === controller) {
        request.current = null;
        setLoading(false);
      }
    }
  }, [conversationId]);

  return {
    selection: selection?.conversationId === conversationId ? selection : null,
    loading,
    failed,
    open,
    close,
  };
}
