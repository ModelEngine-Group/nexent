// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { firstTurnErrorMessage } from "@/lib/conversationRunError";
import { safeUUID } from "@/lib/utils";
import { readWorkbenchDraft, workbenchDraftKey, writeWorkbenchDraft } from "@/lib/workbenchDrafts";
import { conversationService } from "@/services/conversationService";

import { conversationRoute, replaceConversationRoute } from "./conversationRoute";
import { useConversationScopedState } from "./useConversationScopedState";
import type { ConversationDetailLoader } from "@/types/conversation";

type PendingFirstTurn = {
  threadId?: string;
  id: string;
  body: string;
  text: string;
  conversationId?: string;
};

const pendingKey = (identity: string, entrypoint: "workbench" | "chat") =>
  JSON.stringify(["first-conversation", entrypoint, identity]);

export function hasPendingFirstConversation(identity: string, entrypoint: "workbench" | "chat") {
  return readPending(pendingKey(identity, entrypoint)) !== null;
}

function readPending(key: string | undefined): PendingFirstTurn | null {
  if (!key) return null;
  try {
    const record = JSON.parse(sessionStorage.getItem(key) ?? "null");
    return record && typeof record.body === "string" && /^first-[a-f0-9]{32}$/.test(record.id)
      ? record
      : null;
  } catch {
    return null;
  }
}

function writePending(key: string | undefined, record?: PendingFirstTurn) {
  if (!key) return;
  try {
    if (record) sessionStorage.setItem(key, JSON.stringify(record));
    else sessionStorage.removeItem(key);
  } catch {
    /* The active request still keeps its id when the browser denies storage. */
  }
}

export function useFirstConversationSubmission({
  identity, entrypoint, ready, canRestore, onTitle, activeThreadId, activeConversationId, conversationDetails,
}: {
  identity?: string;
  activeThreadId?: string;
  activeConversationId?: string;
  conversationDetails?: Pick<ConversationDetailLoader, "load" | "refresh" | "invalidate">;
  entrypoint: "workbench" | "chat";
  ready: boolean;
  canRestore: boolean;
  onTitle: (conversationId: string, title: string) => void;
}) {
  const storageKey = identity ? pendingKey(identity, entrypoint) : undefined;
  const [checked, setChecked] = useState<string>();
  const [restoring, setRestoring] = useState<PendingFirstTurn | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [retryAvailable, setRetryAvailable] = useState(false);
  const [finishedId, setFinishedId] = useState<string>();
  const currentSubmission = useRef<string | undefined>(undefined);
  const [firstTurn, setFirstTurn] = useConversationScopedState<{
    conversationId: string;
    local: boolean;
    status: "queued" | "admitted" | "stopped" | "failed";
    configurationSaved?: boolean;
    errorCode?: string;
  } | undefined>(activeThreadId ?? "", undefined);
  const [retryRead, setRetryRead] = useState(0);
  const remoteId = Number(activeConversationId) > 0 ? activeConversationId : undefined;
  const active = firstTurn?.conversationId === remoteId ? firstTurn : undefined;
  const awaitingReceipt = active?.status === "queued";
  const [detailState, setDetailState] = useConversationScopedState<"loading" | "ready" | "error">(
    JSON.stringify([remoteId, awaitingReceipt, retryRead]), "loading"
  );
  const detailFailed = detailState === "error";
  const configurationPending = remoteId && (awaitingReceipt || (conversationDetails && detailState !== "ready"))
    ? active?.local ? "local" as const : "restoring" as const
    : undefined;

  // The active thread owns the URL. Receipt callbacks may finish out of order.
  useLayoutEffect(() => {
    if (ready && remoteId) replaceConversationRoute(remoteId);
  }, [ready, remoteId]);

  useEffect(() => {
    if (!finishedId || !ready) return;
    const record = readPending(storageKey);
    if (record?.id !== finishedId) return;
    // The receipt can finish before the runtime publishes the first server ID.
    const linkedId = new URLSearchParams(window.location.search).get("conversation_id");
    if (linkedId === record.conversationId || linkedId === remoteId) writePending(storageKey);
  }, [ready, remoteId, finishedId, storageKey]);

  // A second new chat can start before the previous worker confirms its drafts.
  // Each receipt finishes its own snapshot, but only the current ID drives the UI.
  const watchers = useRef(new Set<() => void>());
  useEffect(() => {
    const pending = watchers.current;
    return () => {
      pending.forEach((cancel) => cancel());
      pending.clear();
    };
  }, [storageKey]);
  const watchReceipt = useCallback((
    id: string, conversationId: string, confirmDraft?: () => void
  ) => {
    setFirstTurn({ conversationId, local: !!confirmDraft, status: "queued" });
    let timer: ReturnType<typeof setTimeout> | undefined;
    const cancel = () => clearTimeout(timer);
    const pending = watchers.current;
    pending.add(cancel);
    const deadline = Date.now() + 60_000;
    let named = false;
    let settled = false;
    let missingReceipts = 0;
    let delay = 500;
    const refreshReceipt = async () => {
      const receipt = await conversationService.getFirstSubmission(id);
      if (!pending.has(cancel)) return;
      if (receipt && String(receipt.conversation_id) === conversationId) {
        missingReceipts = 0;
        if (!named && receipt.title) {
          named = true;
          onTitle(conversationId, receipt.title);
        }
        if (!settled && receipt.status !== "queued") {
          settled = true;
          const saved = receipt.status === "admitted" || receipt.configuration_saved === true;
          if (saved) confirmDraft?.();
          conversationDetails?.invalidate(conversationId);
          setFirstTurn((turn) => turn?.conversationId === conversationId
            ? { ...turn, status: receipt.status, configurationSaved: saved, errorCode: receipt.error_code }
            : turn);
        }
      } else {
        missingReceipts++;
      }
      // Once an ID exists, the history reader can check readiness without
      // replaying the submission or treating an unavailable receipt as success.
      const useHistory = !settled && missingReceipts >= 2;
      if (useHistory) {
        conversationDetails?.invalidate(conversationId);
        setFirstTurn((turn) => turn?.conversationId === conversationId ? undefined : turn);
      }
      if (useHistory || (settled && (named || Date.now() >= deadline))) {
        pending.delete(cancel);
        if (readPending(storageKey)?.id === id) setFinishedId(id);
        return;
      }
      timer = setTimeout(refreshReceipt, settled ? 2000 : delay);
      delay = Math.min(delay * 2, 4000);
    };
    void refreshReceipt();
  }, [onTitle, storageKey, conversationDetails, setFirstTurn]);

  useEffect(() => {
    if (!storageKey || !ready || checked === storageKey) return;
    setChecked(storageKey);
    const pending = readPending(storageKey);
    const params = new URLSearchParams(window.location.search);
    const linkedId = params.get("thread_id") ?? params.get("conversation_id");
    if (pending?.conversationId && pending.conversationId === linkedId) {
      watchReceipt(pending.id, linkedId);
    } else if (pending && !linkedId && canRestore && !(entrypoint === "chat" && params.has("agent_id"))) setRestoring(pending);
  }, [canRestore, checked, entrypoint, ready, storageKey, watchReceipt]);

  const handle = useMemo(() => ({
    begin(body: string, text: string, threadId?: string) {
      const url = new URL(window.location.href);
      const fresh = entrypoint === "chat" && url.searchParams.has("agent_id");
      if (fresh) {
        // Consume the new-chat request once. A retry or reload can recover this send.
        url.searchParams.delete("agent_id");
        window.history.replaceState(window.history.state, "", url);
      }
      const pending = fresh ? null : readPending(storageKey);

      if (pending?.body === body && !pending.conversationId && pending.threadId === threadId) {
        currentSubmission.current = pending.id;
        return pending.id;
      }
      const record = { id: "first-" + safeUUID().replace(/-/g, ""), body, text, threadId };
      currentSubmission.current = record.id;
      writePending(storageKey, record);
      return record.id;
    },
    acknowledged(id: string, conversationId: string, titleManaged?: boolean, confirmDraft?: () => void) {
      if (currentSubmission.current !== id) return;
      const record = readPending(storageKey);
      if (record?.id === id) writePending(storageKey, { ...record, conversationId });
      if (titleManaged) watchReceipt(id, conversationId, confirmDraft);
    },
    continued(conversationId: string) {
      setFirstTurn((turn) =>
        turn?.conversationId === conversationId && !turn.local && turn.status === "failed"
          ? undefined
          : turn
      );
    },
    rejected(id: string) {
      const record = readPending(storageKey);
      if (record?.id === id && !record.conversationId) writePending(storageKey);
    },
  }), [storageKey, watchReceipt, setFirstTurn]);

  // Another tab may have no receipt. Share the history read with the page and
  // re-read only while the server explicitly reports pending configuration.
  useEffect(() => {
    if (!remoteId || awaitingReceipt || !conversationDetails) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const check = async (refresh: boolean) => {
      const detail = await (refresh ? conversationDetails.refresh : conversationDetails.load)(remoteId)
        .catch(() => undefined);
      if (cancelled) return;
      if (!detail) {
        setDetailState("error");
      } else if (detail.first_turn_pending) {
        timer = setTimeout(() => void check(true), 1000);
      } else {
        setDetailState("ready");
      }
    };
    void check(false);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [remoteId, awaitingReceipt, conversationDetails, setDetailState]);

  useEffect(() => {
    if (!restoring || !storageKey || !canRestore) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let polls = 0;
    const check = async () => {
      try {
        const receipt = await conversationService.getFirstSubmission(restoring.id);
        if (stopped) return;
        if (receipt && receipt.status !== "queued") {
          if (readPending(storageKey)?.id !== restoring.id) return;
          if (entrypoint === "workbench" && identity) {
            const draftKey = workbenchDraftKey(identity);
            if (readWorkbenchDraft(draftKey)?.text.trim() === restoring.text.trim()) writeWorkbenchDraft(draftKey);
          }
          // The normal history route initializes the runtime with this ID before
          // any blank Agent or draft restoration can issue its own switch.
          const destination = conversationRoute(String(receipt.conversation_id));
          writePending(storageKey, { ...restoring, conversationId: String(receipt.conversation_id) });
          window.location.replace(destination);
          return;
        }
      } catch {
        // A failed lookup gives no evidence that the original POST finished.
      }
      if (!stopped) {
        polls++;
        if (polls >= 2) setRetryAvailable(true);
        timer = setTimeout(check, Math.min(500 * 2 ** polls, 4000));
      }
    };
    void check();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [canRestore, entrypoint, identity, restoring, storageKey]);

  const retry = useCallback(async () => {
    if (detailFailed && remoteId) {
      conversationDetails?.invalidate(remoteId);
      setRetryRead((count) => count + 1);
      return;
    }
    if (!restoring || retrying) return;
    setRetrying(true);
    try {
      await conversationService.retryFirstSubmission(restoring.id, restoring.body);
    } catch {
      // The receipt lookup remains authoritative and continues polling.
    } finally {
      setRetrying(false);
    }
  }, [restoring, retrying, detailFailed, remoteId, conversationDetails]);

  const discardReceipt = useCallback(() => {
    currentSubmission.current = undefined;
    writePending(storageKey);
    setRestoring(null);
    setRetryAvailable(false);
  }, [storageKey]);

  return {
    handle,
    configurationPending,
    discardReceipt,
    retainLocalScope: active?.local && active.configurationSaved === false,
    retainLocalMetadata: active?.local && (active.status === "stopped" || active.status === "failed"),
    recoveryError: !active?.local && active?.status === "failed" ? firstTurnErrorMessage(active.errorCode) : undefined,
    waiting: (!!restoring && canRestore) || (!!remoteId && detailFailed),
    checking: !!storageKey && checked !== storageKey && canRestore,
    retry,
    detailFailed,
    retryAvailable: retryAvailable || detailFailed,
    retrying,
  };
}

export function FirstConversationRecovery({
  retry, retryAvailable, retrying, recoveryError, detailFailed,
}: Pick<ReturnType<typeof useFirstConversationSubmission>, "retry" | "retryAvailable" | "retrying" | "recoveryError" | "detailFailed">) {
  const { t } = useTranslation();
  if (recoveryError && !detailFailed) return <div role="alert" className="px-4 py-2 text-sm">{recoveryError}</div>;
  return (
    <div role="status" className="flex items-center justify-between gap-3 border-b px-4 py-2 text-sm">
      {t(detailFailed ? "chatInterface.errorFetchingConversationDetailsError" : "chatInterface.firstSubmissionPending")}
      {retryAvailable && (
        <Button size="sm" variant="outline" disabled={retrying} onClick={() => void retry()}>
          {t("chatInterface.firstSubmissionRetry")}
        </Button>
      )}
    </div>
  );
}
