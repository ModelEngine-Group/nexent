// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { load, dump } from "js-yaml";
import {
  applySkillCreationEvent as applyEvent,
  buildSkillSavePayload as buildStructuredPayload,
  type SkillCreationDraft,
  type SkillCreationEvent,
} from "@/lib/skillCreationRuntime";

export {
  initialSkillCreationDraft,
  type SkillCreationDraft,
  type SkillCreationEvent,
} from "@/lib/skillCreationRuntime";

export function applySkillCreationEvent(
  draft: SkillCreationDraft,
  event: SkillCreationEvent
): SkillCreationDraft {
  if (event.type === "agent_new_run" && !draft.metadata) {
    // A targeted edit may keep the previous SKILL.md while replacing metadata.
    const previous = buildSkillSavePayload(draft);
    if (previous) {
      const { name, description, tags, content } = previous;
      draft = {
        ...draft,
        metadata: { name, description, tags },
        files: { ...draft.files, "SKILL.md": content },
      };
    }
  }
  return applyEvent(draft, event);
}

export function buildSkillSavePayload(draft: SkillCreationDraft) {
  if (!draft.complete) return null;
  if (draft.metadata) return buildStructuredPayload(draft);

  // Manual edits and legacy drafts store metadata in SKILL.md frontmatter.
  const raw = draft.files["SKILL.md"]?.trim();
  if (!raw) return null;
  const match = raw.match(/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/);
  if (!match) return null;
  let metadata: Record<string, unknown>;
  try {
    const parsed = load(match[1]);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed))
      return null;
    metadata = parsed as Record<string, unknown>;
  } catch {
    return null;
  }
  const name = typeof metadata.name === "string" ? metadata.name.trim() : "";
  const description =
    typeof metadata.description === "string" ? metadata.description.trim() : "";
  if (!name || !description) return null;
  const tags = Array.isArray(metadata.tags)
    ? metadata.tags.filter((tag): tag is string => typeof tag === "string")
    : [];
  return {
    name,
    description,
    tags,
    source: "custom",
    content: raw.slice(match[0].length).trim(),
    files: Object.entries(draft.files)
      .filter(([path]) => path !== "SKILL.md")
      .map(([path, content]) => ({ path, content })),
  };
}

export type SkillChatPayload = NonNullable<
  ReturnType<typeof buildSkillSavePayload>
>;

export function buildEditedSkillFiles(payload: SkillChatPayload) {
  return {
    ...Object.fromEntries(
      payload.files.map((file) => [file.path, file.content])
    ),
    "SKILL.md": `---\n${dump({ name: payload.name, description: payload.description, tags: payload.tags }, { lineWidth: -1 })}---\n${payload.content}`,
  };
}
