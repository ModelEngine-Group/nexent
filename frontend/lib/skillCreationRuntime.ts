// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  readSkillDraftMetadata,
  type SkillDraftMetadata,
} from "@/lib/skillDraftMetadata";

export interface SkillCreationDraft {
  files: Record<string, string>;
  complete: boolean;
  metadata: SkillDraftMetadata | null;
  /** Selected paths still waiting for their first chunk. Null means a full generation. */
  targets: string[] | null;
  started: boolean;
  checkpoints: Record<
    string,
    {
      files: Record<string, string>;
      started: boolean;
      metadata: SkillDraftMetadata | null;
      targets: string[] | null;
    }
  >;
}

export const initialSkillCreationDraft: SkillCreationDraft = {
  files: {},
  complete: false,
  metadata: null,
  targets: null,
  started: false,
  checkpoints: {},
};

export interface SkillCreationEvent extends Partial<SkillDraftMetadata> {
  type: string;
  content?: string;
  path?: string;
  paths?: string[];
  phase?: string;
  attempt_id?: string;
}

/** Keep generated files separate from the generic Agent's conversation state. */
export function applySkillCreationEvent(
  draft: SkillCreationDraft,
  event: SkillCreationEvent
): SkillCreationDraft {
  if (event.type === "model_attempt_control" && event.attempt_id) {
    const checkpoints = { ...draft.checkpoints };
    if (event.phase === "begin") {
      checkpoints[event.attempt_id] = {
        files: { ...draft.files },
        started: draft.started,
        metadata: draft.metadata,
        targets: draft.targets,
      };
      return { ...draft, checkpoints };
    }
    const saved = checkpoints[event.attempt_id];
    delete checkpoints[event.attempt_id];
    return event.phase === "rollback" && saved
      ? { ...draft, ...saved, checkpoints }
      : { ...draft, checkpoints };
  }
  if (event.type === "agent_new_run") {
    // The server sends target_files before the agent starts.
    return { ...draft, complete: false, started: false };
  }
  if (event.type === "skill_metadata") {
    const metadata = readSkillDraftMetadata(event);
    return metadata ? { ...draft, metadata } : draft;
  }
  if (event.type === "target_files") {
    return { ...draft, targets: event.paths?.length ? event.paths : null };
  }
  if (event.type === "skill_body" || event.type === "file_content") {
    const path = event.type === "skill_body" ? "SKILL.md" : event.path;
    if (!path) return draft;
    const files =
      !draft.started && draft.targets === null ? {} : { ...draft.files };
    // Replace a selected file only when its first chunk arrives. Keep omitted files.
    let targets = draft.targets;
    if (targets?.includes(path)) {
      targets = targets.filter((target) => target !== path);
      files[path] = "";
    }
    files[path] = (files[path] ?? "") + (event.content ?? "");
    return { ...draft, files, targets, started: true, complete: false };
  }
  if (event.type === "done") {
    return {
      ...draft,
      targets: null,
      complete: Boolean(draft.files["SKILL.md"]?.trim()),
    };
  }
  if (event.type === "error") {
    return { ...draft, targets: null, complete: false };
  }
  if (event.type === "stream_closed" && draft.targets !== null) {
    return { ...draft, targets: null };
  }
  return draft;
}

export function buildSkillSavePayload(draft: SkillCreationDraft) {
  if (!draft.complete) return null;
  const content = draft.files["SKILL.md"];
  if (!content?.trim() || !draft.metadata) return null;
  return {
    ...draft.metadata,
    source: "custom",
    content,
    files: Object.entries(draft.files)
      .filter(([path]) => path !== "SKILL.md")
      .map(([path, content]) => ({ path, content })),
  };
}
