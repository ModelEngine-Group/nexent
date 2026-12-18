// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";
import { expect, it, vi } from "vitest";
import {
  changeKey,
  artifactKey,
  componentScope,
  formRequest,
  groupComponents,
  sourceKey,
  taskSource,
  mergeSelection,
  orderedTaskCases,
  reportSeed,
  compareReportCase,
  reviewedCases,
} from "@/lib/evolution";
import { evolutionService } from "@/services/evolutionService";
import type { Change, EvolutionCandidate, TaskRow } from "@/types/evolution";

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

it("automatically considers every available component and limits custom scope", () => {
  expect(groupComponents("tool")).toEqual([
    "tool_description",
    "tool_parameter_description",
    "tool_config",
  ]);
  expect(groupComponents("skill")).toContain("skill_script");
  expect(componentScope("auto", ["tool_config"])).toEqual({
    scope_mode: "auto",
  });
  expect(componentScope("custom", ["skill_content", "prompt"])).toEqual({
    scope_mode: "custom",
    components: ["skill_content", "prompt"],
  });
  expect(componentScope("custom", [])).toBeNull();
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
it("exports included drafts without review stamps and never copies comments into the answer", () => {
  const draft = {
    source,
    inputs: { query: "Q", attachment_refs: [] },
    label: { answer: "expected" },
    comment: "private",
    answer: "actual",
  };
  expect(
    reviewedCases([
      draft,
      { ...draft, duplicate: true },
      { ...draft, excluded: true },
      { ...draft, label: { answer: " " } },
    ])
  ).toEqual([
    {
      source,
      inputs: draft.inputs,
      label: draft.label,
    },
    { source, inputs: draft.inputs, label: { answer: "" } },
  ]);
});
it("renumbers only reviewed turns from the previous set's tail, keeping the source order", () => {
  const row = (session_id: string, turn_order: number, verified = true) => ({
    source: { ...source, assistant_message_id: turn_order },
    inputs: { query: String(turn_order) },
    label: { answer: "verified" },
    session_id,
    turn_order,
    excluded: !verified,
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
it("previews a trace without scoring resources and keeps assessment input strict", () => {
  const values = { agent_id: 5, agent_version_no: 3, title: "Fix receipt" };
  expect(formRequest(values)).toBeNull();
  const trace = {
    ...values,
    trace_sources: [{ conversation_id: 7, trajectory_id: "z" }],
    issues: [
      {
        cause: "omission",
        expected: "include",
        verification: "check",
        evidence: [
          { node_id: "n", trajectory_id: "z", trace_id: "t", span_id: "s" },
        ],
      },
    ],
  };
  expect(formRequest(trace)).toMatchObject(trace);
  expect(
    formRequest({ ...trace, scope_mode: "custom", components: [] })
  ).toBeNull();
  expect(formRequest({ ...trace, issues: [] })).toBeNull();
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
it("groups by binding and distinguishes all six fields", () => {
  expect(new Set(changes.map(changeKey)).size).toBe(6);
  expect(artifactKey(tool)).not.toEqual(
    artifactKey({ ...tool, binding_id: 9 })
  );
  expect(artifactKey(changes[2])).toEqual(artifactKey(changes[3]));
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

it("deduplicates by execution without merging an explicitly chosen parent reply", () => {
  const segment = {
    conversation_id: source.conversation_id,
    trajectory_id: "segment",
  };
  const other = { ...segment, trajectory_id: "other" };
  const all = mergeSelection<{ source: typeof source | typeof segment }>(
    [{ source }],
    [{ source: segment }, { source: other }, { source: segment }],
    true
  );
  expect(all.map((r) => r.source)).toEqual([source, segment, other]);
  expect(
    mergeSelection(all, [{ source: segment }], false).map((r) => r.source)
  ).toEqual([source, other]);
});

it("renumbers reviewed turns after omissions and keeps the original source and input intact", () => {
  const cases = [4, 2].map((turn_order) => ({
    session_id: "trace-31",
    turn_order,
    source: { ...source, assistant_message_id: turn_order },
    inputs: { query: "q" + turn_order, context: "earlier " + turn_order },
    label: { answer: "ok" },
    review: "human_verified" as const,
    is_target: turn_order === 4,
  }));
  const result = orderedTaskCases(cases);
  expect(
    result.map((c) => [c.turn_order, c.source?.assistant_message_id])
  ).toEqual([
    [2, 4],
    [1, 2],
  ]);
  expect(result[1].inputs.context).toBe("earlier 2");
  expect(result[0].inputs.context).toBeUndefined();
  expect(cases[0].inputs.context).toBe("earlier 4");
  expect(orderedTaskCases([cases[0]])[0]).toMatchObject({
    turn_order: 1,
    inputs: { context: "earlier 4" },
  });
});

it("describes trace and private tasks even without a public set ID", () => {
  const label = (source_summary: TaskRow["source_summary"]) =>
    taskSource({ kind: "offline", source_summary } as TaskRow, (k) => k);
  expect(label({ private_set: true, origin: "trace" })).toBe("fromTrace");
  expect(label({})).toBe("set");
  expect(label({ evaluation_set_name: "Returns" })).toBe("Returns");
  expect(label({ evaluation_set_id: 12 })).toBe("set #12");
});
