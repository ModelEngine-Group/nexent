// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";
import { expect, it, vi } from "vitest";
import {
  artifactDiff,
  candidateFor,
  componentScope,
  formRequest,
  groupComponents,
  sourceKey,
  mergeSelection,
  resolveRevision,
  reportSeed,
  compareReportCase,
  reviewedCases,
} from "@/lib/evolution";
import { evolutionService } from "@/services/evolutionService";
import type {
  Change,
  EvolutionAttempt,
  EvolutionCandidate,
} from "@/types/evolution";

vi.mock("@/lib/auth", () => ({
  getAuthHeaders: () => ({ "Content-Type": "application/json" }),
}));
it("explains why another execution environment needs a fresh baseline", () => {
  expect(zh["evolution.runtime_mismatch"]).toContain("重新建立基线");
  expect(en["evolution.runtime_mismatch"]).toContain("new baseline");
});
it("explains failed plans and invalid candidate fields in both languages", () => {
  for (const dictionary of [zh, en] as Record<string, unknown>[]) {
    for (const reason of [
      "planning_rejected",
      "skill_header_changed",
      "invalid_replacement",
      "invalid_plan",
      "multiple_fields_changed",
      "plan_mismatch",
    ]) {
      expect(dictionary["evolution." + reason]).toBeTruthy();
      expect(dictionary["evolution." + reason]).not.toBe(reason);
    }
  }
});

it("keeps tool config separate and clears grants on mode changes", () => {
  expect(groupComponents("tool")).toEqual([
    "tool_description",
    "tool_parameter_description",
  ]);
  expect(componentScope("auto", ["tool_config"], false)).toEqual({
    scope_mode: "auto",
    allow_tool_config: false,
  });
  expect(componentScope("custom", ["skill_content", "prompt"], true)).toEqual({
    scope_mode: "custom",
    components: ["skill_content", "prompt"],
  });
  expect(componentScope("custom", [], false)).toBeNull();
});
it("uses the first evaluator as focus without narrowing coverage", () => {
  const report = {
    status: "completed",
    agent_evaluation_id: 31,
    evaluation_set_id: 7,
    agent_id: 42,
    agent_version_no: 8,
    evaluator_config: { evaluator_ids: [1, 2] },
  };
  const seed = reportSeed(report, [
    { agent_evaluation_case_id: 19, evaluation_set_case_id: 53 },
  ])!;
  expect(seed.focus_case_ids).toEqual([53]);
  expect(seed.primary_evaluator_id).toBe(1);
  expect(seed.required_evaluator_ids).toEqual([2]);
  expect(seed.case_ids).toBeUndefined();
  expect(
    reportSeed({ ...report, evaluator_config: { no_set_mode: true } }, [])
  ).toBeUndefined();
  expect(
    formRequest({
      ...seed,
      title: "demo",
      primary_evaluator_id: 1,
      case_ids: [99],
      scope_mode: "auto",
    })
  ).toBeNull();
});
const source = {
  conversation_id: 1,
  assistant_message_id: 22,
  reply_revision: 1,
  feedback_revision: 1,
};
it("merges resumed segments and selections across pages without duplicating feedback edits", () => {
  const a = { source },
    b = { source: { ...source, assistant_message_id: 23 } };
  const all = mergeSelection(
    [a],
    [a, b, { source: { ...source, feedback_revision: 2 } }],
    true
  );
  expect(all).toHaveLength(2);
  expect(sourceKey(all[0].source)).toBe(sourceKey(a.source));
  expect(mergeSelection(all, [b], false)).toHaveLength(1);
  expect(sourceKey({ ...source, reply_revision: 2 })).not.toBe(
    sourceKey(source)
  );
});
it("only exports verified drafts and never copies comments into the answer", () => {
  const draft = {
    source,
    inputs: { query: "Q", attachment_refs: [] },
    label: { answer: "expected" },
    comment: "private",
    answer: "actual",
    verified: true,
  };
  expect(
    reviewedCases([
      draft,
      { ...draft, duplicate: true },
      { ...draft, verified: false },
      { ...draft, label: { answer: " " } },
    ])
  ).toEqual([
    {
      source,
      inputs: draft.inputs,
      label: draft.label,
      review: "human_verified",
    },
  ]);
});
it("renumbers only reviewed turns from the previous set's tail, keeping the source order", () => {
  const row = (session_id: string, turn_order: number, verified = true) => ({
    source: { ...source, assistant_message_id: turn_order },
    inputs: { query: String(turn_order) },
    label: { answer: "verified" },
    session_id,
    turn_order,
    verified,
  });
  const reviewed = reviewedCases([
    row("A", 6),
    row("B", 2),
    row("A", 4, false),
    row("A", 5),
    row("B", 1, false),
  ]);
  expect(
    reviewed
      .filter((r) => r.session_id === "A")
      .map((r) => [r.inputs.query, r.turn_order])
  ).toEqual([
    ["5", 4],
    ["6", 5],
  ]);
  expect(reviewed.find((r) => r.session_id === "B")?.turn_order).toBe(1);
});
it("opens the latest draft before an older recommendation until someone explicitly approves", () => {
  const attempts = [
    { candidate_id: 1, candidate_status: "VALIDATED" },
    { candidate_id: 2, candidate_status: "DRAFT" },
  ] as EvolutionAttempt[];
  const t = { attempts, selected_candidate_id: 1 };
  expect(candidateFor(t)).toBe(2);
  expect(candidateFor({ ...t, approved_candidate_id: 1 })).toBe(1);
  attempts[1].candidate_status = "REJECTED";
  expect(candidateFor(t)).toBe(1);
});
const tool: Change = {
  component: "tool_description",
  binding_id: 7,
  tool_id: 1,
  field_path: "description",
  before: "old",
  after: "new",
};
const changes: Change[] = [
  tool,
  { ...tool, component: "prompt", field_path: "agent_info.prompt" },
  { ...tool, component: "skill_description" },
  { ...tool, component: "skill_content", field_path: "content" },
  {
    ...tool,
    component: "tool_parameter_description",
    field_path: "inputs.unit.description",
  },
  {
    ...tool,
    component: "tool_config",
    field_path: "params.top_k",
    before: 1,
    after: 8,
  },
];
it("joins the six object types by binding and field and never revives hidden text", () => {
  expect(artifactDiff([], changes)).toHaveLength(6);
  expect(artifactDiff([tool], [tool])).toEqual([]);
  expect(artifactDiff([tool], [{ ...tool, binding_id: 9 }])).toHaveLength(2);
  expect(
    artifactDiff([tool], [{ ...tool, after: undefined }])[0].after
  ).toBeUndefined();
  expect(artifactDiff([tool], [])[0]).toMatchObject({
    before: "new",
    after: "old",
  });
});
it("tracks revisions through actual parents and opens the approved historical candidate", () => {
  const attempts = [
    { candidate_id: 9 },
    {
      candidate_id: 10,
      parent_id: 9,
      result: "REJECTED",
      artifact_revision: {
        kind: "tool",
        binding_id: 7,
        revision_no: 1,
        parent_revision_no: 0,
      },
    },
    {
      candidate_id: 16,
      parent_id: 9,
      artifact_revision: {
        kind: "tool",
        binding_id: 7,
        revision_no: 2,
        parent_revision_no: 0,
      },
    },
    { candidate_id: 17, parent_id: 16 },
  ] as EvolutionAttempt[];
  expect(resolveRevision(attempts, 17, "tool:7")?.candidate_id).toBe(16);
  expect(resolveRevision(attempts, 9, "tool:7")).toBeUndefined();
  expect(
    candidateFor({
      attempts,
      approved_candidate_id: 9,
      selected_candidate_id: 17,
    })
  ).toBe(9);
});
it("submits one approval without publishing and does not retry conflicts", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ status: "APPROVED" }))
    .mockResolvedValueOnce(
      Response.json({ detail: "Conflict" }, { status: 409 })
    );
  vi.stubGlobal("fetch", fetch);
  const candidate = {
    candidate_id: 18,
    content_digest: "sha",
    task_id: 4,
  } as EvolutionCandidate;
  const target = {
    kind: "agent_version",
    agent_id: 2,
    base_version: 1,
  } as const;
  await evolutionService.candidateAction(candidate, "approve", { target });
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][0]).toMatch(/evolution\/candidates\/18\/approve$/);
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
    content_digest: "sha",
    target,
  });
  await expect(
    evolutionService.candidateAction(candidate, "publish", { target })
  ).rejects.toMatchObject({ code: 409 });
  expect(fetch).toHaveBeenCalledTimes(2);
  vi.unstubAllGlobals();
});

it("compares only cases with matching evidence in the selected stage", () => {
  const stage = { improvements: [11], regressions: [12] };
  const compare = (id: number, status = "VALID") =>
    compareReportCase(stage, id, { case_id: id, status });
  expect(compare(11)).toBe("improvements");
  expect(compare(12)).toBe("regressions");
  expect(compare(13)).toBe("unchanged");
  expect(
    compareReportCase(stage, 13, { case_id: 13, status: "VALID" }, [11, 12])
  ).toBe("notComparable");
  expect(compare(11, "INVALID")).toBe("invalidScore");
  expect(compare(11, "INCONCLUSIVE")).toBe("inconclusive");
  expect(compareReportCase(stage, 11)).toBe("missingData");
  expect(compareReportCase(stage, 11, { case_id: 12, status: "VALID" })).toBe(
    "missingData"
  );
  expect(compareReportCase({}, 11, { case_id: 11, status: "VALID" })).toBe(
    "notComparable"
  );
});
