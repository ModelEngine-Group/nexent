// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { safeUUID } from "@/lib/utils";
import { readWorkbenchDraft, workbenchDraftKey, writeWorkbenchDraft } from "@/lib/workbenchDrafts";
import { conversationService } from "@/services/conversationService";

type PendingFirstTurn = {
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

export function clearFirstConversationRoute() {
  const url = new URL(window.location.href);
  if (!url.searchParams.has("thread_id") && !url.searchParams.has("conversation_id")) return;
  url.searchParams.delete("thread_id");
  url.searchParams.delete("conversation_id");
  window.history.replaceState(window.history.state, "", url);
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
  identity, entrypoint, ready, canRestore, onTitle,
}: {
  identity?: string;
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
  const [titleReceipt, setTitleReceipt] = useState<{ id: string; conversationId: string }>();

  useEffect(() => {
    if (!storageKey || !ready || checked === storageKey) return;
    setChecked(storageKey);
    const pending = readPending(storageKey);
    const linkedId = new URLSearchParams(window.location.search).get("conversation_id");
    if (pending?.conversationId && pending.conversationId === linkedId) {
      setTitleReceipt({ id: pending.id, conversationId: linkedId });
    } else if (canRestore && !(entrypoint === "chat" && new URLSearchParams(window.location.search).has("agent_id"))) {
      setRestoring(pending);
    }
  }, [canRestore, checked, entrypoint, ready, storageKey]);

  const handle = useMemo(() => ({
    begin(body: string, text: string) {
      if (entrypoint === "chat") clearFirstConversationRoute();
      const url = new URL(window.location.href);
      const fresh = entrypoint === "chat" && url.searchParams.has("agent_id");
      if (fresh) {
        // Consume the new-chat request once. A retry or reload can recover this send.
        url.searchParams.delete("agent_id");
        window.history.replaceState(window.history.state, "", url);
      }
      const pending = fresh ? null : readPending(storageKey);
      if (pending?.body === body) return pending.id;
      const record = { id: "first-" + safeUUID().replace(/-/g, ""), body, text };
      writePending(storageKey, record);
      return record.id;
    },
    acknowledged(id: string, conversationId: string, titleManaged?: boolean) {
      const record = readPending(storageKey);
      if (record?.id === id) writePending(storageKey, { ...record, conversationId });
      if (titleManaged) setTitleReceipt({ id, conversationId });
    },
    rejected(id: string) {
      const record = readPending(storageKey);
      if (record?.id === id && !record.conversationId) writePending(storageKey);
    },
  }), [entrypoint, storageKey]);

  useEffect(() => {
    if (!titleReceipt) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const deadline = Date.now() + 60_000;
    const refreshTitle = async () => {
      const receipt = await conversationService.getFirstSubmission(titleReceipt.id);
      if (stopped) return;
      const title = receipt && String(receipt.conversation_id) === titleReceipt.conversationId ? receipt.title : null;
      if (title) onTitle(titleReceipt.conversationId, title);
      if (title || Date.now() >= deadline) {
        const linkedId = new URLSearchParams(window.location.search).get("conversation_id");
        if (linkedId === titleReceipt.conversationId && readPending(storageKey)?.id === titleReceipt.id) {
          writePending(storageKey);
        }
        return;
      }
      timer = setTimeout(refreshTitle, 2000);
    };
    void refreshTitle();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [onTitle, storageKey, titleReceipt]);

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
          const destination = new URL(window.location.href);
          destination.searchParams.delete("thread_id");
          destination.searchParams.delete("agent_id");
          destination.searchParams.set("conversation_id", String(receipt.conversation_id));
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
    if (!restoring || retrying) return;
    setRetrying(true);
    try {
      await conversationService.retryFirstSubmission(restoring.id, restoring.body);
    } catch {
      // The receipt lookup remains authoritative and continues polling.
    } finally {
      setRetrying(false);
    }
  }, [restoring, retrying]);

  const discardReceipt = useCallback(() => {
    writePending(storageKey);
    setRestoring(null);
    setRetryAvailable(false);
  }, [storageKey]);

  return {
    handle,
    discardReceipt,
    waiting: !!restoring && canRestore,
    checking: !!storageKey && checked !== storageKey && canRestore,
    retry,
    retryAvailable,
    retrying,
  };
}

export function FirstConversationRecovery({
  retry, retryAvailable, retrying,
}: Pick<ReturnType<typeof useFirstConversationSubmission>, "retry" | "retryAvailable" | "retrying">) {
  const { t } = useTranslation();
  return (
    <div role="status" className="flex items-center justify-between gap-3 border-b px-4 py-2 text-sm">
      {t("chatInterface.firstSubmissionPending")}
      {retryAvailable && (
        <Button size="sm" variant="outline" disabled={retrying} onClick={() => void retry()}>
          {t("chatInterface.firstSubmissionRetry")}
        </Button>
      )}
    </div>
  );
}
