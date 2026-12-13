// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import yaml from "js-yaml";
import { readSkillDraftMetadata, type SkillDraftMetadata } from "@/lib/skillDraftMetadata";
import type { ApiConversationDetail } from "@/types/conversation";
import {
  applySkillCreationEvent,
  initialSkillCreationDraft,
  type SkillCreationDraft,
  type SkillCreationEvent,
} from "./creationRuntime";

/** Old conversation units include the frontmatter inside the file deltas. */
function restoreLegacyMetadata(draft: SkillCreationDraft): SkillCreationDraft {
  const raw = draft.files["SKILL.md"]?.trim();
  const header = raw?.match(/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/);
  if (!raw || !header) return draft;
  try {
    const value = yaml.load(header[1]) as Partial<SkillDraftMetadata> | null;
    if (!value) return draft;
    const metadata = readSkillDraftMetadata({
      ...value,
      tags: Array.isArray(value.tags) ? value.tags.filter((tag) => typeof tag === "string") : [],
    });
    return metadata
      ? { ...draft, metadata, files: { ...draft.files, "SKILL.md": raw.slice(header[0].length).trim() } }
      : draft;
  } catch {
    return draft;
  }
}

/** Rebuild creation UI state from persisted SSE units after opening a session. */
export function restoreCreationHistory(conversation: ApiConversationDetail): {
  skillDraft: SkillCreationDraft;
  agentCompleted: boolean;
} {
  let skillDraft = initialSkillCreationDraft;
  let agentCompleted = false;
  const messages = conversation.message ?? [];
  const selectedVariantByIndex = new Map<number, number>();
  for (const [position, item] of messages.entries()) {
    if (item.role === "assistant" && typeof item.message_index === "number") {
      selectedVariantByIndex.set(item.message_index, position);
    }
  }
  for (const [position, message] of messages.entries()) {
    if (
      typeof message.message_index === "number" &&
      message.role === "assistant" &&
      selectedVariantByIndex.get(message.message_index) !== position
    ) continue;
    if (message.role !== "assistant" || !Array.isArray(message.message))
      continue;
    let hasStructuredMetadata = false;
    for (const part of message.message) {
      if (part.type === "nl2a_state") {
        try {
          const state = JSON.parse(part.content) as { event?: string };
          if (state.event === "agent_generation_completed")
            agentCompleted = true;
        } catch {
          // Ignore malformed historical metadata.
        }
      }
      if (part.type === "skill_metadata" || part.type === "skill_body" || part.type === "file_content") {
        if (part.type === "skill_metadata") hasStructuredMetadata = true;
        try {
          const event = JSON.parse(part.content) as SkillCreationEvent;
          skillDraft = applySkillCreationEvent(skillDraft, event);
        } catch {
          // Ignore malformed file units while retaining other files.
        }
      } else if (
        [
          "agent_new_run",
          "target_files",
          "model_attempt_control",
          "done",
          "error",
        ].includes(part.type)
      ) {
        if (part.type === "done" && !hasStructuredMetadata) {
          skillDraft = restoreLegacyMetadata(skillDraft);
        }
        let attributes: Partial<SkillCreationEvent> = {};
        try {
          attributes = JSON.parse(part.content) as Partial<SkillCreationEvent>;
        } catch {
          // Most non-file units contain plain text.
        }
        skillDraft = applySkillCreationEvent(skillDraft, {
          ...attributes,
          type: part.type,
        });
      }
    }
  }
  return { skillDraft, agentCompleted };
}
