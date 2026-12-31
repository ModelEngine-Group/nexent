// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  Nl2AgentCardAction,
  Nl2aUnifiedResourcesPayload,
} from "../adapter/remote-chat-model-adapter";
import type { BindingItemState } from "./installed-resource-binding-card";

/** A live optimistic Continue can still be rejected. Replay persisted actions only. */
export function findSubmittedResourceRefs(
  messages: readonly {
    id: string;
    role: string;
    metadata?: { custom?: Record<string, unknown> };
  }[],
  messageId: string,
  card: Pick<
    Nl2aUnifiedResourcesPayload,
    "agent_id" | "card_id" | "state_version"
  >
): string[] | undefined {
  const index = messages.findIndex((message) => message.id === messageId);
  if (index < 0) return;
  for (let i = index + 1; i < messages.length; i++) {
    const message = messages[i];
    const custom = message.metadata?.custom;
    // The history adapter sets this field even for records without a timestamp.
    if (message.role !== "user" || !custom || !("databaseCreateTime" in custom))
      continue;
    const action = custom.nl2agentCardAction as Nl2AgentCardAction | undefined;
    const refs = action?.result?.selected_resource_refs;
    if (
      action?.type === "nl2agent_card_action" &&
      action.subtype === "requirement_resources" &&
      action.action === "continue" &&
      action.agent_id === card.agent_id &&
      action.card_id === card.card_id &&
      action.result?.card_id === card.card_id &&
      action.result?.state_version === card.state_version &&
      Array.isArray(refs) &&
      refs.every((ref) => typeof ref === "string")
    )
      return refs;
  }
}

export interface UnifiedResourceDraft {
  queries: Record<string, string>;
  selections: Record<string, string[]>;
  defaults?: Record<string, string>;
  confirmed?: Record<string, string[]>;
  items: BindingItemState[];
}

/** Migrate only unchanged requirement edges and resources with identical schemas. */
export function restoreUnifiedDraft(
  payload: Nl2aUnifiedResourcesPayload,
  initialized: BindingItemState[],
  previous?: UnifiedResourceDraft,
  submittedRefs?: readonly string[]
): UnifiedResourceDraft {
  if (submittedRefs) {
    const submitted = new Set(submittedRefs);
    return {
      queries: {},
      selections: {},
      items: initialized.map((item) => {
        const selected = submitted.has(item.resource.candidate.candidate_ref);
        return {
          ...item,
          selected,
          knowledgeEdited: false,
          bindingStatus: selected ? "bound" : "idle",
          resource: {
            ...item.resource,
            is_bound: selected,
            readiness: selected ? "ready" : "unbound",
          },
        };
      }),
    };
  }
  const selections: Record<string, string[]> = {};
  const defaults: Record<string, string> = {};
  const confirmed: Record<string, string[]> = {};
  for (const row of payload.requirements) {
    const id = row.requirement_id;
    const refs = row.covered_resources
      .map((resource) => resource.candidate_ref)
      .filter((ref) =>
        initialized.some(
          (item) =>
            item.resource.candidate.candidate_ref === ref &&
            item.resource.readiness !== "not_ready"
        )
      );
    const unchanged = previous?.queries[id] === row.query;
    const ready = initialized
      .filter(
        (item) =>
          item.bindingStatus === "bound" &&
          refs.includes(item.resource.candidate.candidate_ref)
      )
      .map((item) => item.resource.candidate.candidate_ref);
    confirmed[id] = row.covered_resources
      .filter((resource) => resource.user_confirmed === true)
      .map((resource) => resource.candidate_ref);
    const previouslyConfirmed = unchanged
      ? (previous.confirmed?.[id] ?? [])
      : [];
    const added = confirmed[id].filter(
      (ref) => refs.includes(ref) && !previouslyConfirmed.includes(ref)
    );
    let defaultRef = unchanged ? previous.defaults?.[id] : undefined;
    let selected = unchanged
      ? (previous.selections[id] ?? []).filter((ref) => refs.includes(ref))
      : ready;

    if (added.length) {
      selected = selected.filter(
        (ref) => ref !== defaultRef || ready.includes(ref)
      );
      defaultRef =
        added.length === 1 && !selected.includes(added[0])
          ? added[0]
          : undefined;
      if (defaultRef) selected = [...selected, defaultRef];
    } else if (!unchanged && !ready.length && refs.length) {
      defaultRef = refs[0];
      selected = [defaultRef];
    }
    if (defaultRef && selected.includes(defaultRef)) defaults[id] = defaultRef;
    selections[id] = selected;
  }
  const chosen = new Set(Object.values(selections).flat());
  const items = initialized.map((item) => {
    const ref = item.resource.candidate.candidate_ref;
    const old = previous?.items.find(
      (entry) => entry.resource.candidate.candidate_ref === ref
    );
    const retainsUnchangedEdge = payload.requirements.some(
      (row) =>
        previous?.queries[row.requirement_id] === row.query &&
        row.covered_resources.some((resource) => resource.candidate_ref === ref)
    );
    const sameSchema =
      item.resource.configuration_revision &&
      old?.resource.configuration_revision ===
        item.resource.configuration_revision;
    return {
      ...item,
      ...(old &&
      sameSchema &&
      retainsUnchangedEdge &&
      item.bindingStatus !== "bound"
        ? {
            draftParams: old.draftParams,
            configStatus: old.configStatus,
            knowledgeEdited: old.knowledgeEdited,
          }
        : {}),
      selected:
        (item.bindingStatus === "bound" &&
          item.resource.readiness !== "not_ready") ||
        chosen.has(ref),
    };
  });
  return {
    queries: Object.fromEntries(
      payload.requirements.map((row) => [row.requirement_id, row.query])
    ),
    selections,
    defaults,
    confirmed,
    items,
  };
}
