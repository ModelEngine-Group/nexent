// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useMemo, useState } from "react";
import { App } from "antd";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import {
  getConversationModelSelection,
  patchConversationModelSelection,
} from "@/services/modelProfileService";
import type { ModelOption } from "@/app/newchat/ui/model-selector";
import { useConversationScopedState } from "@/hooks/chat/useConversationScopedState";
import { automaticModelId } from "@/lib/modelSelection";
import {
  preferenceChannel,
  preferenceScope,
} from "@/lib/conversationPreferenceSync";
import { subscribeRejectedSelection } from "./rejectedSelection";
import {
  acknowledgeModelDrafts,
  acknowledgeModelSelectionDraft,
  bindModelSelectionDraft,
  readModelSelectionDraft,
  selectModelDraft,
} from "@/lib/conversationModelDrafts";

export function useConversationModelControls(
  models: readonly ModelOption[],
  sessionKey: string,
  defaultModelId?: string,
  controlledModelId?: string,
  conversationId?: number,
  firstTurnPending?: "local" | "restoring",
  parameterScope?: string,
  isRunning = false
) {
  const client = useQueryClient();
  const { message } = App.useApp();
  const { t } = useTranslation();
  const persisted = Boolean(conversationId && controlledModelId === undefined);
  const syncScope = persisted ? preferenceScope(conversationId) : undefined;
  const queryKey = [
    "conversation-model-preferences",
    conversationId,
    "selection",
  ];
  const selection = useQuery({
    queryKey,
    queryFn: ({ signal }) =>
      getConversationModelSelection(conversationId!, signal),
    enabled: persisted && !firstTurnPending,
    retry: false,
    refetchOnWindowFocus: false,
  });
  // A delayed send must update the conversation and cache it started with.
  const saveSelection = async (modelId: string) => {
    await client.cancelQueries({ queryKey });
    const result = await patchConversationModelSelection(
      conversationId!,
      Number(modelId)
    );
    client.setQueryData(queryKey, result);
    await client.invalidateQueries({
      queryKey: ["conversation-model-preferences", conversationId],
    });
  };
  const save = useMutation({
    mutationKey: queryKey,
    mutationFn: saveSelection,
    onError: async () => {
      message.error(t("modelProfile.preferencesFailed"));
      await client.invalidateQueries({ queryKey });
    },
  });
  const owner = JSON.stringify([sessionKey, conversationId]);
  const [menuOpen, setMenuOpen] = useConversationScopedState(owner, false);
  const [refreshRequested, requestRefresh] = useConversationScopedState(
    owner,
    0
  );
  const canRefresh = persisted && !firstTurnPending && !save.isPending;
  useEffect(() => {
    if (!syncScope || firstTurnPending) return;
    const channel = preferenceChannel();
    const onSave = (event: MessageEvent) => {
      if (event.data === syncScope) requestRefresh((n) => n + 1);
    };
    channel?.addEventListener("message", onSave);
    return () => channel?.removeEventListener("message", onSave);
  }, [syncScope, firstTurnPending, requestRefresh]);

  useEffect(() => {
    if (!canRefresh) return;
    const foreground = () => {
      if (document.visibilityState === "visible" && navigator.onLine)
        requestRefresh((n) => n + 1);
    };
    window.addEventListener("focus", foreground);
    document.addEventListener("visibilitychange", foreground);
    return () => {
      window.removeEventListener("focus", foreground);
      document.removeEventListener("visibilitychange", foreground);
    };
  }, [canRefresh, requestRefresh]);

  // Keep the current model while editing its parameters or streaming a reply.
  useEffect(() => {
    if (!refreshRequested || !canRefresh || menuOpen || isRunning) return;
    const queryKey = ["conversation-model-preferences", conversationId];
    // Invalidation alone reuses an in-flight initial read with no cached data.
    void client.cancelQueries({ queryKey, type: "active" });
    let active = true;
    void client.invalidateQueries({ queryKey }).then(() => {
      if (active) requestRefresh((n) => (n === refreshRequested ? 0 : n));
    });
    return () => {
      active = false;
    };
  }, [
    refreshRequested,
    canRefresh,
    menuOpen,
    isRunning,
    client,
    conversationId,
    requestRefresh,
  ]);

  const [, refreshDraft] = useState(0);
  const [rejected, setRejected] = useState<Record<string, boolean>>({});
  const savedId =
    persisted && !firstTurnPending
      ? selection.data?.selected_model_id?.toString()
      : undefined;
  // Binding an existing history must never promote an unrelated local selection.
  useEffect(() => {
    if (!conversationId || !persisted) return;
    if (firstTurnPending === "local")
      bindModelSelectionDraft(sessionKey, conversationId);
    else if (savedId) {
      acknowledgeModelSelectionDraft(sessionKey, conversationId);
      // A lost receipt can leave already-saved parameters in the local draft.
      const saved = selection.data?.model_parameter_preferences;
      if (parameterScope && saved)
        acknowledgeModelDrafts(parameterScope, saved, conversationId);
    }
  }, [
    conversationId,
    persisted,
    firstTurnPending,
    sessionKey,
    savedId,
    parameterScope,
    selection.data,
  ]);
  const draftId = readModelSelectionDraft(sessionKey, conversationId);
  // A cancelled first turn can leave a real conversation with no saved selection.
  // Persist only when the user actually continues this conversation.
  const confirmModelSelection =
    persisted &&
    !firstTurnPending &&
    draftId &&
    selection.data?.selected_model_id === null
      ? async (id: number, modelId: number | undefined) => {
          if (id === conversationId && modelId === Number(draftId))
            await saveSelection(draftId);
        }
      : undefined;
  const canInherit =
    !persisted ||
    firstTurnPending === "local" ||
    (!firstTurnPending && !!selection.data);
  const selectedId =
    controlledModelId ??
    savedId ??
    draftId ??
    (firstTurnPending === "local"
      ? readModelSelectionDraft(sessionKey)
      : undefined) ??
    (!canInherit
      ? undefined
      : models.some((model) => model.id === defaultModelId)
        ? defaultModelId
        : automaticModelId(models));
  const modelId = models.find((item) => item.id === selectedId)?.id;
  const scope = JSON.stringify([sessionKey, selectedId]);
  useEffect(
    () =>
      subscribeRejectedSelection((id) => {
        if (String(id) === selectedId)
          setRejected((current) => ({ ...current, [scope]: true }));
      }),
    [selectedId, scope]
  );
  const snapshot = useMemo(
    () => (modelId ? { model_id: Number(modelId) } : undefined),
    [modelId]
  );
  const modelReady =
    Boolean(modelId) &&
    !firstTurnPending &&
    !rejected[scope] &&
    !save.isPending &&
    (!persisted || (!selection.isError && !!selection.data));
  return {
    models,
    modelReady,
    onMenuOpenChange: setMenuOpen,
    error:
      (selectedId && !modelId) || rejected[scope]
        ? t("modelProfile.modelUnavailable")
        : persisted && !firstTurnPending && selection.isError
          ? t("modelProfile.preferencesFailed")
          : undefined,
    selectedModelId: selectedId,
    confirmModelSelection,
    onModelChange: (modelId: string) => {
      if (firstTurnPending || !models.some((item) => item.id === modelId))
        return;
      if (persisted && selection.isError) {
        void selection.refetch();
        return;
      }
      setRejected((current) => ({
        ...current,
        [JSON.stringify([sessionKey, modelId])]: false,
      }));
      if (persisted) {
        if (selection.data && !save.isPending) {
          requestRefresh(0);
          save.mutate(modelId);
        }
      } else {
        selectModelDraft(sessionKey, modelId);
        refreshDraft((version) => version + 1);
      }
    },
    canSend: modelReady && !refreshRequested,
    snapshot,
  };
}
