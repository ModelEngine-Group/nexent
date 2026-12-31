// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { AssistantRuntime } from "@assistant-ui/react";
import type { ApiConversationDetail } from "@/types/conversation";
import {
  readWorkbenchDraft,
  workbenchDraftKey,
  writeWorkbenchDraft,
} from "@/lib/workbenchDrafts";

type Mode = "planning" | "execution";
const ADMISSION_RECHECK_DELAYS = [0, 250, 750, 2000, 4000, 8000, 16000];

function findSubmittedUser(
  detail: ApiConversationDetail,
  text: string,
  afterUserId: number
): number | undefined {
  return detail.message.find((message) => {
    if (message.role !== "user" || (message.message_id ?? 0) <= afterUserId)
      return false;
    const content =
      typeof message.message === "string"
        ? message.message
        : message.message
            .filter((part) => part.type === "text")
            .map((part) => part.content)
            .join("\n");
    return content.trim() === text.trim();
  })?.message_id;
}

export function useWorkbenchComposerDraft({
  runtime,
  identity,
  threadId,
  conversationId,
  enabled,
  isRunning,
  mode,
  setMode,
  refreshDetail,
}: {
  runtime: AssistantRuntime;
  identity?: string;
  threadId?: string;
  conversationId?: string;
  enabled: boolean;
  isRunning: boolean;
  mode: Mode;
  setMode: (mode: Mode) => void;
  refreshDetail?: (id: string) => Promise<ApiConversationDetail>;
}) {
  const current = useRef<{ key: string; threadId: string } | undefined>(
    undefined
  );
  const previous = useRef<
    { key: string; threadId: string; identity: string } | undefined
  >(undefined);
  const modeRef = useRef(mode);
  const [reconciledSubmission, setReconciledSubmission] = useState<{
    conversationId: string;
    userId: number;
  }>();
  useEffect(() => {
    modeRef.current = mode;
  }, [mode]);
  const key = identity
    ? workbenchDraftKey(identity, conversationId)
    : undefined;

  useEffect(() => {
    if (!enabled || !identity || !key || !threadId) return;
    const last = previous.current;
    if (last && last.identity !== identity) runtime.thread.composer.setText("");
    if (
      !conversationId &&
      last?.identity === identity &&
      last.threadId !== threadId
    ) {
      writeWorkbenchDraft(key);
    }
    if (
      conversationId &&
      last?.identity === identity &&
      last.threadId === threadId &&
      last.key !== key
    ) {
      const pending = readWorkbenchDraft(last.key);
      if (pending?.owner === threadId) {
        writeWorkbenchDraft(key, pending);
        writeWorkbenchDraft(last.key);
      }
    }
    previous.current = { key, threadId, identity };
    const scope = { key, threadId };
    current.current = scope;
    const composer = runtime.thread.composer;
    const restored = readWorkbenchDraft(key);
    const restore = (draft: NonNullable<typeof restored>) => {
      if (runtime.thread.getState().isRunning || composer.getState().text) return;
      modeRef.current = draft.mode;
      setMode(draft.mode);
      composer.setText(draft.text);
    };
    let checkTimer: ReturnType<typeof setTimeout> | undefined;
    const afterUserId = restored?.submittedAfterUserId;
    if (restored && afterUserId !== undefined && conversationId && refreshDetail) {
      const check = async (attempt: number) => {
        let userId: number | undefined;
        try {
          userId = findSubmittedUser(
            await refreshDetail(conversationId),
            restored.text,
            afterUserId
          );
        } catch {
          // A failed history read does not mean the submission was rejected.
        }
        const latest = readWorkbenchDraft(key);
        if (
          current.current !== scope ||
          latest?.text !== restored.text ||
          latest.submittedAfterUserId !== afterUserId
        ) return;
        if (userId !== undefined) {
          writeWorkbenchDraft(key);
          setReconciledSubmission({ conversationId, userId });
        } else if (attempt + 1 < ADMISSION_RECHECK_DELAYS.length) {
          checkTimer = setTimeout(
            () => void check(attempt + 1),
            ADMISSION_RECHECK_DELAYS[attempt + 1]
          );
        } else {
          const unsent = {
            ...latest,
            submittedAfterUserId: undefined,
            owner: threadId,
          };
          writeWorkbenchDraft(key, unsent);
          restore(unsent);
        }
      };
      checkTimer = setTimeout(() => void check(0), ADMISSION_RECHECK_DELAYS[0]);
    } else if (restored) {
      restore(restored);
    }
    let previousText = composer.getState().text;
    const save = () => {
      if (current.current !== scope) return;
      if (
        runtime.threads?.getState().mainThreadId !== undefined &&
        runtime.threads.getState().mainThreadId !== threadId
      )
        return;
      const text = composer.getState().text;
      const stored = readWorkbenchDraft(key);
      const cleared = !text && previousText === stored?.text;
      previousText = text;
      if (!text && runtime.thread.getState().isRunning) return;
      // An empty composer on reload is not an edit. Clearing restored text is.
      if (stored?.submittedAfterUserId !== undefined && !cleared && (!text || text === stored.text)) return;
      writeWorkbenchDraft(key, {
        text,
        mode: modeRef.current,
        owner: threadId,
      });
    };
    save();
    const unsubscribe = composer.subscribe(() => queueMicrotask(save));
    return () => {
      clearTimeout(checkTimer);
      save();
      unsubscribe();
      if (current.current === scope) current.current = undefined;
    };
  }, [runtime, identity, key, threadId, conversationId, enabled, setMode, refreshDetail]);

  useEffect(() => {
    const scope = current.current;
    if (!scope) return;
    const text = runtime.thread.composer.getState().text;
    const pending = readWorkbenchDraft(scope.key);
    if (pending?.submittedAfterUserId !== undefined && (!text || text === pending.text))
      return;
    if (text)
      writeWorkbenchDraft(scope.key, { text, mode, owner: scope.threadId });
    else if (!isRunning) {
      if (pending?.owner === scope.threadId)
        runtime.thread.composer.setText(pending.text);
    }
  }, [runtime, mode, isRunning, enabled]);

  const acknowledge = useCallback(
    (submittedText: string) => {
      if (!key || !threadId) return;
      if (
        current.current?.threadId === threadId &&
        runtime.thread.composer.getState().text
      )
        return;
      for (const candidate of new Set([
        key,
        current.current?.threadId === threadId ? current.current.key : key,
      ])) {
        const draft = readWorkbenchDraft(candidate);
        if (draft?.owner === threadId && draft.text === submittedText)
          writeWorkbenchDraft(candidate);
      }
    },
    [key, threadId, runtime]
  );
  const markSubmitted = useCallback((text: string, afterUserId: number) => {
    if (!conversationId || !key || !threadId || !refreshDetail || !text.trim()) return;
    if (current.current?.key !== key || current.current.threadId !== threadId) return;
    const draft = readWorkbenchDraft(key);
    if (draft && (draft.owner !== threadId || draft.text.trim() !== text.trim())) return;
    writeWorkbenchDraft(key, {
      text: draft?.text ?? text,
      mode: draft?.mode ?? modeRef.current,
      owner: threadId,
      submittedAfterUserId: afterUserId,
    });
  }, [conversationId, key, threadId, refreshDetail]);

  const reject = useCallback((text: string) => {
    if (!key || !threadId) return;
    const draft = readWorkbenchDraft(key);
    if (draft?.owner === threadId && draft.text.trim() === text.trim())
      writeWorkbenchDraft(key, { ...draft, submittedAfterUserId: undefined });
  }, [key, threadId]);

  return { acknowledge, markSubmitted, reject, reconciledSubmission };
}
