// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { stripAnsiControlSequences } from "@/lib/ansi";
import { conversationService } from "@/services/conversationService";
import type { ApiConversationDetail } from "@/types/conversation";
import { mergeQuestionDirectory, type QuestionDirectoryEntry } from "../utils/question-directory";

export function useConversationQuestionDirectory(
  conversationId: number | undefined,
  visible: QuestionDirectoryEntry[]
) {
  const { user } = useAuthorizationContext();
  const { t } = useTranslation();
  const directory = useInfiniteQuery({
    queryKey: ["conversation-questions", user?.tenantId, user?.id, conversationId],
    enabled: conversationId != null && Boolean(user),
    initialPageParam: undefined as string | undefined,
    // Keep the bounded page request cacheable when a thread remounts during restoration.
    queryFn: ({ pageParam }) =>
      conversationService.getQuestions(conversationId!, pageParam),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchOnMount: false,
    retry: false,
  });
  const questions = useMemo(() => {
    if (!directory.data) return visible;
    const visibleById = new Map(visible.map((question) => [question.messageId, question]));
    const persisted = new Map<string, QuestionDirectoryEntry>();
    for (const page of [...directory.data.pages].reverse()) {
      for (const question of page.items) {
        const id = String(question.message_id);
        const local = visibleById.get(id);
        const summary = local?.summary || question.summary ||
          t(question.has_attachment ? "chat.questions.attachment" : "chat.questions.userMessage");
        persisted.set(id, {
          key: id,
          messageId: id,
          summary,
          fullText: local?.fullText || question.summary || summary,
          replyText: local?.replyText ?? "",
          kind: question.has_attachment && !question.summary ? "attachment" : "text",
          createdAt: question.create_time,
        });
      }
    }
    return mergeQuestionDirectory(persisted, visible);
  }, [directory.data, t, visible]);

  const failed = directory.isFetchNextPageError || (!directory.data && directory.isError);
  return {
    questions,
    paging: conversationId == null ? undefined : {
      canLoad: Boolean(directory.hasNextPage || failed),
      busy: directory.isFetching,
      failed,
      load: () => {
        if (!directory.data) void directory.refetch();
        else void directory.fetchNextPage({ cancelRefetch: false });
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
