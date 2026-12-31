// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it } from "vitest";
import {
  applySkillCreationEvent,
  buildSkillSavePayload,
  initialSkillCreationDraft,
  type SkillCreationDraft,
  type SkillCreationEvent,
} from "@/features/workbench/creationRuntime";

const metadata = {
  name: "invoice-helper",
  description: "Extract invoices",
  tags: ["invoice"],
};

describe("targeted Skill edits", () => {
  it("preserves existing attachments when replacing only SKILL.md", () => {
    const draft: SkillCreationDraft = {
      ...initialSkillCreationDraft,
      metadata,
      files: { "SKILL.md": "old", "scripts/extract.py": "script" },
      complete: true,
    };
    const events: SkillCreationEvent[] = [
      { type: "target_files", paths: ["SKILL.md"] },
      { type: "agent_new_run" },
      { type: "skill_metadata", ...metadata },
      { type: "skill_body", content: "new" },
      { type: "done" },
    ];
    expect(
      buildSkillSavePayload(events.reduce(applySkillCreationEvent, draft))
    ).toMatchObject({
      content: "new",
      files: [{ path: "scripts/extract.py", content: "script" }],
    });
  });

  it("retries targeted chunks, keeps untouched files and resets targets after completion", () => {
    const script = "scripts/extract.py";
    const guide = "references/guide.md";
    const files = { "SKILL.md": "old", [script]: "script", [guide]: "guide" };
    let draft: SkillCreationDraft = {
      ...initialSkillCreationDraft,
      metadata,
      files,
      complete: true,
    };
    const emit = (event: SkillCreationEvent) => {
      draft = applySkillCreationEvent(draft, event);
    };
    emit({ type: "target_files", paths: ["SKILL.md", script, guide] });
    emit({ type: "agent_new_run" });
    emit({ type: "model_attempt_control", phase: "begin", attempt_id: "1" });
    emit({ type: "file_content", path: script, content: "failed" });
    emit({ type: "model_attempt_control", phase: "rollback", attempt_id: "1" });
    emit({ type: "skill_body", content: "updated" });
    emit({ type: "file_content", path: script, content: "new " });
    emit({ type: "file_content", path: script, content: "script" });
    emit({ type: "done" });
    expect(buildSkillSavePayload(draft)).toMatchObject({
      content: "updated",
      files: [
        { path: script, content: "new script" },
        { path: guide, content: "guide" },
      ],
    });
    emit({ type: "agent_new_run" });
    emit({ type: "skill_body", content: "replacement" });
    emit({ type: "done" });
    expect(draft.files).toEqual({ "SKILL.md": "replacement" });
  });

  it.each(["error", "stream_closed"])(
    "discards unused targets on %s",
    (type) => {
      const pending = applySkillCreationEvent(initialSkillCreationDraft, {
        type: "target_files",
        paths: ["scripts/extract.py"],
      });
      expect(applySkillCreationEvent(pending, { type }).targets).toBeNull();
    }
  );
});
