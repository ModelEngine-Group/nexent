// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useAui, useAuiState } from "@assistant-ui/react";
import {
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/components/ui/button";
import { ConversationHistoryPagingContext } from "@/lib/conversationDetails";
import log from "@/lib/logger";
import {
  getHistoryPagingAdapter,
  restoreEditedBranches,
  subscribeHistoryPaging,
} from "../adapter/conversation-thread-list-adapter";

export function OlderConversationHistory({
  conversationId,
  suspended,
}: {
  conversationId: string;
  suspended: boolean;
}) {
  const aui = useAui();
  const { t } = useTranslation();
  const threadId = useAuiState((s) => s.threads.mainThreadId);
  const isRunning = useAuiState((s) => s.thread.isRunning);
  const messages = useAuiState((s) => s.thread.messages);
  const pagingScope = useContext(ConversationHistoryPagingContext);
  const cursor = useSyncExternalStore(
    subscribeHistoryPaging,
    () => getHistoryPagingAdapter(pagingScope, conversationId)?.nextCursor ?? null,
    () => null
  );
  const control = useRef<HTMLDivElement>(null);
  const request = useRef<AbortController | null>(null);
  const anchor = useRef<{
    viewport: HTMLElement;
    top: number;
    height: number;
  } | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => () => request.current?.abort(), []);

  useLayoutEffect(() => {
    const position = anchor.current;
    if (!position) return;
    anchor.current = null;
    position.viewport.scrollTop =
      position.top + position.viewport.scrollHeight - position.height;
  }, [messages]);

  const loadOlder = useCallback(async () => {
    const adapter = getHistoryPagingAdapter(pagingScope, conversationId);
    if (!adapter || !cursor || request.current || isRunning || suspended) return;
    const active = new AbortController();
    request.current = active;
    setLoading(true);
    setFailed(false);
    try {
      const page = await adapter.loadOlder(cursor, active.signal);
      if (
        !page ||
        active.signal.aborted ||
        aui.threads.getState().mainThreadId !== threadId ||
        getHistoryPagingAdapter(pagingScope, conversationId) !== adapter ||
        adapter.nextCursor !== cursor
      )
        return;

      const thread = aui.thread();
      // Import replaces local runtime state. Defer the merge if a run started
      // while the request was in flight, and keep this cursor available.
      if (thread.getState().isRunning || thread.getState().isLoading) return;
      if (page.repository.headId) {
        const current = thread.export();
        const viewport = control.current?.closest<HTMLElement>(
          "[data-conversation-history-viewport]"
        );
        if (viewport) {
          anchor.current = {
            viewport,
            top: viewport.scrollTop,
            height: viewport.scrollHeight,
          };
        }
        const olderHead = page.repository.headId;
        thread.import({
          headId: current.headId ?? olderHead,
          messages: restoreEditedBranches([
            ...page.repository.messages,
            ...current.messages.map((entry) =>
              entry.parentId === null
                ? { ...entry, parentId: olderHead }
                : entry
            ),
          ]),
        });
      }
      adapter.advanceCursor(page.nextCursor);
    } catch (error) {
      anchor.current = null;
      if (!active.signal.aborted) {
        log.warn("Could not load earlier conversation history", error);
        setFailed(true);
      }
    } finally {
      if (request.current === active) request.current = null;
      if (!active.signal.aborted) setLoading(false);
    }
  }, [aui, conversationId, cursor, isRunning, pagingScope, suspended, threadId]);

  useEffect(() => {
    if (!cursor || failed || isRunning || suspended) return;
    const viewport = control.current?.closest<HTMLElement>(
      "[data-conversation-history-viewport]"
    );
    if (!viewport) return;
    let previousTop = viewport.scrollTop;
    const onScroll = () => {
      if (viewport.clientHeight === 0) return;
      const top = viewport.scrollTop;
      if (top < previousTop && top <= 32) void loadOlder();
      previousTop = top;
    };
    viewport.addEventListener("scroll", onScroll, { passive: true });
    return () => viewport.removeEventListener("scroll", onScroll);
  }, [cursor, failed, isRunning, loadOlder, suspended]);

  if (!cursor) return null;
  return (
    <div ref={control} className="flex flex-col items-center gap-1 py-2">
      <Button
        type="button"
        variant="ghost"
        size="sm"
        disabled={loading || isRunning}
        onClick={() => void loadOlder()}
      >
        {t(loading ? "common.loading" : "chatInterface.loadEarlier")}
      </Button>
      {failed && (
        <p role="alert" className="text-sm text-muted-foreground">
          {t("chatInterface.loadEarlierFailed")}
        </p>
      )}
    </div>
  );
}
