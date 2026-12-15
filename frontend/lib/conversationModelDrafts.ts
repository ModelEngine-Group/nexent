// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { patchConversationModelPreferences } from "@/services/modelProfileService";

import { withoutModelTokenLimits } from "./modelParameterLayers";

// Unsent choices belong to one local thread, never to browser-wide preferences.
const drafts = new Map<
  string,
  { conversationId?: number; models: Map<number, Record<string, unknown>> }
>();
const selections = new Map<
  string,
  { modelId: string; conversationId?: number }
>();
const preferenceSaves = new Map<
  string,
  { tail: Promise<void>; fields: Map<string, Promise<void>> }
>();

export function enqueueConversationPreferenceSave(
  conversationId: number,
  modelId: number,
  fields: string[],
  save: () => Promise<void>
): Promise<void> {
  const key = `${conversationId}:${modelId}`;
  const batch = preferenceSaves.get(key) ?? {
    tail: Promise.resolve(),
    fields: new Map<string, Promise<void>>(),
  };
  const pending = batch.tail.then(save, save);
  batch.tail = pending;
  // A correction supersedes only the fields it writes or removes.
  for (const field of fields) batch.fields.set(field, pending);
  preferenceSaves.set(key, batch);
  const cleanup = () => {
    if (batch.tail === pending) preferenceSaves.delete(key);
  };
  void pending.then(cleanup, cleanup);
  return pending;
}

export async function waitForConversationPreferenceSaves(
  conversationId: number,
  modelId: number | undefined
) {
  const batch = preferenceSaves.get(`${conversationId}:${modelId}`);
  if (!batch) return;
  let tail;
  do {
    tail = batch.tail;
    await tail.catch(() => undefined);
  } while (tail !== batch.tail);
  await Promise.all(batch.fields.values());
}

export function readModelSelectionDraft(
  scope: string,
  conversationId?: number
) {
  const draft = selections.get(scope);
  return draft?.conversationId === conversationId ? draft?.modelId : undefined;
}

export function selectModelDraft(scope: string, modelId: string) {
  selections.set(scope, { modelId });
}

export function bindModelSelectionDraft(scope: string, conversationId: number) {
  const draft = selections.get(scope);
  if (draft) draft.conversationId ??= conversationId;
}

export function acknowledgeModelSelectionDraft(
  scope: string,
  conversationId: number
) {
  if (selections.get(scope)?.conversationId === conversationId)
    selections.delete(scope);
}

/** The first receipt identifies the owner before the server confirms the values. */
export function bindModelDrafts(scope: string, conversationId: number) {
  const draft = drafts.get(scope);
  if (draft) draft.conversationId ??= conversationId;
}

export function readModelDraft(
  scope: string,
  modelId: number,
  conversationId?: number
): Record<string, unknown> {
  const draft = drafts.get(scope);
  if (conversationId && draft?.conversationId !== conversationId) return {};
  return withoutModelTokenLimits({ ...draft?.models.get(modelId) });
}

export function patchModelDraft(
  scope: string,
  modelId: number,
  values: Record<string, unknown>,
  deleted: string[]
) {
  const next = readModelDraft(scope, modelId);
  deleted.forEach((key) => delete next[key]);
  Object.assign(next, values);
  const draft = drafts.get(scope) ?? { models: new Map() };
  const { models } = draft;
  if (Object.keys(next).length) models.set(modelId, next);
  else models.delete(modelId);
  if (models.size) drafts.set(scope, draft);
  else drafts.delete(scope);
}

/** A retained draft for another model must not block this turn. */
export async function persistModelDrafts(
  scope: string,
  conversationId: number | undefined,
  modelId: number | undefined
) {
  if (!conversationId || modelId === undefined) return conversationId;
  const draft = drafts.get(scope);
  if (draft?.conversationId && draft.conversationId !== conversationId)
    return conversationId;
  const values = readModelDraft(scope, modelId);
  if (!Object.keys(values).length) return conversationId;
  await patchConversationModelPreferences(conversationId, modelId, {
    parameter_values: values,
    delete_parameters: [],
  });
  acknowledgeModelDrafts(scope, { [modelId]: values });
  return conversationId;
}

/** Freeze the first-turn intent without creating a conversation of the wrong mode. */
export function snapshotModelDrafts(
  scope: string
): Record<string, Record<string, unknown>> {
  return Object.fromEntries(
    [...(drafts.get(scope)?.models.entries() ?? [])].map(([id, values]) => [
      String(id),
      structuredClone(values),
    ])
  );
}

/** Only confirmed values are removed; edits made during the request remain drafts. */
export function acknowledgeModelDrafts(
  scope: string,
  sent: Record<string, Record<string, unknown>>,
  conversationId?: number
) {
  if (conversationId && drafts.get(scope)?.conversationId !== conversationId)
    return;
  for (const [id, values] of Object.entries(sent)) {
    const current = readModelDraft(scope, Number(id));
    for (const [key, value] of Object.entries(values)) {
      if (JSON.stringify(current[key]) === JSON.stringify(value))
        delete current[key];
    }
    const models = drafts.get(scope)?.models;
    if (Object.keys(current).length) models?.set(Number(id), current);
    else models?.delete(Number(id));
    if (!models?.size) drafts.delete(scope);
  }
}
