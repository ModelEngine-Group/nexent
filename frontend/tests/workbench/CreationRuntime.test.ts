// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it } from "vitest";
import { restoreCreationHistory } from "@/features/workbench/creationHistory";
import type { ApiConversationDetail } from "@/types/conversation";
import {
  applySkillCreationEvent,
  buildSkillSavePayload,
  initialSkillCreationDraft,
} from "@/features/workbench/creationRuntime";

const metadata = { name: "invoice-helper", description: "Extract invoices", tags: ["invoice"] };

describe("workbench creation runtime", () => {
  it.each(["    # Instructions", "# Instructions\n...\n"])(
    "saves independently of the format of the body %j", (body) => {
    let draft = initialSkillCreationDraft;
    draft = applySkillCreationEvent(draft, { type: "agent_new_run" });
    draft = applySkillCreationEvent(draft, { type: "skill_metadata", ...metadata });
    const [first, ...rest] = body.split(/(?<=\n)/);
    for (const content of [first, ...rest]) {
      draft = applySkillCreationEvent(draft, { type: "skill_body", content });
    }
    draft = applySkillCreationEvent(draft, {
      type: "file_content",
      path: "scripts/extract.py",
      content: "print('ok')",
    });
    draft = applySkillCreationEvent(draft, { type: "done" });
    draft = applySkillCreationEvent(draft, { type: "stream_closed" });

    expect(draft.complete).toBe(true);
    expect(buildSkillSavePayload(draft)).toEqual({
      name: "invoice-helper",
      description: "Extract invoices",
      tags: ["invoice"],
      source: "custom",
      content: body,
      files: [{ path: "scripts/extract.py", content: "print('ok')" }],
    });
  });

  it("requires metadata for a new live draft even if the body includes frontmatter", () => {
    const draft = applySkillCreationEvent(initialSkillCreationDraft, {
      type: "skill_body",
      content: "---\nname: ignored\ndescription: ignored\n---\n# Instructions",
    });
    expect(buildSkillSavePayload(applySkillCreationEvent(draft, { type: "done" }))).toBeNull();
  });

  it.each([false, true])("restores legacy and structured history (structured=%s)", (structured) => {
    const body = "# Generated instructions";
    const parts = [
      ...(structured ? [{ type: "skill_metadata", ...metadata }] : []),
      {
        type: "skill_body",
        content: structured ? body
          : "---\nname: invoice-helper\ndescription: Extract invoices\ntags: [invoice]\n---\n" + body,
      },
      { type: "done" },
    ];
    const conversation = {
      message: [{ role: "assistant", message: parts.map((part) => ({
        type: part.type, content: JSON.stringify(part),
      })) }],
    } as ApiConversationDetail;
    const { skillDraft } = restoreCreationHistory(conversation);
    expect(buildSkillSavePayload(skillDraft)).toMatchObject({ ...metadata, content: body });
  });

  it("rolls back failed model attempts without losing previous files", () => {
    let draft = applySkillCreationEvent(initialSkillCreationDraft, {
      type: "skill_body",
      content: "stable",
    });
    draft = applySkillCreationEvent(draft, { type: "skill_metadata", ...metadata });
    draft = applySkillCreationEvent(draft, {
      type: "model_attempt_control",
      phase: "begin",
      attempt_id: "a1",
    });
    draft = applySkillCreationEvent(draft, { type: "skill_metadata", ...metadata, name: "temporary" });
    draft = applySkillCreationEvent(draft, {
      type: "skill_body",
      content: " failed",
    });
    draft = applySkillCreationEvent(draft, {
      type: "model_attempt_control",
      phase: "rollback",
      attempt_id: "a1",
    });
    expect(draft.files["SKILL.md"]).toBe("stable");
    expect(draft.metadata).toEqual(metadata);
  });

  it("does not mark an empty or failed stream saveable", () => {
    const done = applySkillCreationEvent(initialSkillCreationDraft, {
      type: "done",
    });
    expect(done.complete).toBe(false);
    expect(buildSkillSavePayload(done)).toBeNull();
  });

  it("restarts the target file after a failed first attempt", () => {
    let draft = applySkillCreationEvent(initialSkillCreationDraft, {
      type: "skill_body",
      content: "old",
    });
    draft = applySkillCreationEvent(draft, { type: "agent_new_run" });
    draft = applySkillCreationEvent(draft, {
      type: "model_attempt_control",
      phase: "begin",
      attempt_id: "a1",
    });
    draft = applySkillCreationEvent(draft, {
      type: "skill_body",
      content: "bad",
    });
    draft = applySkillCreationEvent(draft, {
      type: "model_attempt_control",
      phase: "rollback",
      attempt_id: "a1",
    });
    draft = applySkillCreationEvent(draft, {
      type: "skill_body",
      content: "new",
    });
    expect(draft.files["SKILL.md"]).toBe("new");
  });
});
