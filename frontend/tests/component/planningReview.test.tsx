// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ClarificationCard } from "@/components/interaction/clarification-card";
import {
  appendClarificationPart,
  parseClarification,
  toCardQuestions,
} from "@/lib/clarification";
import {
  formatPlanFollowup,
  matchReviewPlan,
  parsePlanContent,
  parseReviewPlan,
  preparePlanAnswers,
  reviewAnswers,
} from "@/lib/planning";

import zhCopy from "@/public/locales/zh/common.json";
import enCopy from "@/public/locales/en/common.json";

const id = "00000000-0000-4000-8000-000000000001";
const plan = parseReviewPlan(
  JSON.stringify({
    plan_id: id,
    title: "Original",
    steps: [
      {
        id: "one",
        title: "Result",
        description: "Checked result",
        status: "pending",
      },
    ],
  })
)!;
const form = parseClarification({
  schema_version: 1,
  questions: [
    {
      id: `plan_action_${id}`,
      type: "single_choice",
      title: "Action",
      required: true,
      options: [
        { id: "execute_plan", label: "Execute" },
        { id: "execute_direct", label: "Without plan" },
        { id: "revise_plan", label: "Revise" },
      ],
    },
    {
      id: `plan_content_${id}`,
      type: "text",
      title: "Modification feedback",
      required: false,
    },
  ],
})!;
const props = {
  title: "Plan",
  description: "Review",
  questions: toCardQuestions(form.questions),
  initialAnswers: reviewAnswers(plan),
  submitLabel: "Submit",
  submittedLabel: "Submitted",
  otherLabel: "Other",
  cancelLabel: "Cancel",
};

it("associates only the exact source plan and keeps old generic forms unchanged", () => {
  expect(matchReviewPlan(form, plan)).toBe(plan);
  expect(matchReviewPlan(form, { ...plan, planId: "other" })).toBeNull();
  const parts: Parameters<typeof appendClarificationPart>[0] = [];
  appendClarificationPart(parts, form, 1, true, undefined, plan);
  expect((parts[0].data as { plan?: unknown }).plan).toEqual(plan);
  const old: Parameters<typeof appendClarificationPart>[0] = [];
  appendClarificationPart(old, form, 1, true);
  expect((old[0].data as { plan?: unknown }).plan).toBeUndefined();
});

it("submits feedback once and retains it on rejection without granting execution", async () => {
  const send = vi
    .fn()
    .mockRejectedValueOnce(new Error("Conflict"))
    .mockResolvedValue(undefined);
  render(<ClarificationCard {...props} onSubmit={send} />);
  fireEvent.click(screen.getByLabelText("Revise"));
  fireEvent.change(
    screen.getByRole("textbox", { name: "Modification feedback" }),
    {
      target: { value: "Keep investigation, remove file writes" },
    }
  );
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Submit" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Conflict");
  const prepared = preparePlanAnswers(plan, send.mock.calls[0][0]);
  expect(prepared.enablePlan).toBe(true);
  expect(prepared.action).toBe("revise_plan");
  expect(prepared.answers[1].value).toBe(
    "Keep investigation, remove file writes"
  );
  fireEvent.click(screen.getByRole("button", { name: "Submit" }));
  await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
});

it("execution builds the source plan without accepting client-edited JSON", () => {
  const answers = reviewAnswers(plan);
  expect(answers[1].value).toBe("");
  const prepared = preparePlanAnswers(plan, answers);
  expect(JSON.parse(prepared.answers[1].value as string)).toEqual({
    title: plan.title,
    steps: plan.steps,
  });
  answers[1].value = "injected plan";
  expect(() => preparePlanAnswers(plan, answers)).toThrow();
});

it("revision requires nonempty bounded feedback", () => {
  const answers = reviewAnswers(plan);
  answers[0].value = "revise_plan";
  expect(() => preparePlanAnswers(plan, answers)).toThrow();
  answers[1].value = "中".repeat(8000);
  expect(() => preparePlanAnswers(plan, answers)).toThrow();
});

it("direct execution disables planning and ignores invalid unused edited JSON", () => {
  const answers = reviewAnswers(plan);
  answers[0].value = "execute_direct";
  answers[1].value = "invalid local draft";
  expect(preparePlanAnswers(plan, answers)).toEqual({
    enablePlan: false,
    action: "execute_direct",
    answers: [answers[0], { ...answers[1], value: "", otherText: null }],
  });
});

it("cancel invokes only the local action and never submits", () => {
  const send = vi.fn(),
    cancel = vi.fn();
  render(<ClarificationCard {...props} onSubmit={send} onCancel={cancel} />);
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(cancel).toHaveBeenCalledTimes(1);
  expect(send).not.toHaveBeenCalled();
});

it("rejects oversized, unknown state fields, duplicate IDs and empty steps", () => {
  const base = { title: plan.title, steps: plan.steps };
  expect(parsePlanContent(base)).not.toBeNull();
  expect(parsePlanContent({ ...base, steps: [] })).toBeNull();
  expect(
    parsePlanContent({ ...base, steps: [...plan.steps, ...plan.steps] })
  ).toBeNull();
  expect(parsePlanContent({ ...base, status: "approved" })).toBeNull();
  expect(
    parsePlanContent({
      ...base,
      steps: [{ ...plan.steps[0], description: "中".repeat(8000) }],
    })
  ).toBeNull();
  expect(() =>
    preparePlanAnswers(plan, [
      reviewAnswers(plan)[0],
      { questionId: `plan_content_${id}`, value: "{}", otherText: null },
    ])
  ).toThrow();
});

it("renders plan content read-only without editing controls", async () => {
  const { PlanReview } = await import("@/components/interaction/plan-review");
  render(<PlanReview plan={plan} />);
  expect(screen.getByText("Original")).toBeInTheDocument();
  expect(screen.getByText("Checked result")).toBeInTheDocument();
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});

it("preserves terminal facts in revised review and serializes them for the next run", () => {
  const revised = parseReviewPlan(
    JSON.stringify({
      plan_id: id,
      title: "Revised",
      steps: [
        { ...plan.steps[0], status: "completed" },
        {
          id: "two",
          title: "Next",
          description: "New constraint",
          status: "pending",
        },
      ],
    })
  );
  expect(revised).not.toBeNull();
  const answer = preparePlanAnswers(revised!, reviewAnswers(revised!));
  expect(JSON.parse(String(answer.answers[1].value)).steps[0].status).toBe(
    "completed"
  );
  expect(
    parseReviewPlan(
      JSON.stringify({
        plan_id: id,
        title: "Invalid",
        steps: [{ ...plan.steps[0], status: "in_progress" }],
      })
    )
  ).toBeNull();
});

it.each([zhCopy, enCopy])(
  "renders readable plan decisions and retains structured terminal facts",
  (copy) => {
    const translate = (key: string) =>
      typeof (copy as Record<string, unknown>)[key] === "string"
        ? String((copy as Record<string, unknown>)[key])
        : key;
    const progress = {
      ...plan,
      steps: [
        {
          id: "done",
          title: "Verified input",
          description: "The source has been checked",
          status: "completed" as const,
        },
        {
          id: "skip",
          title: "Unneeded export",
          description: "No export is required",
          status: "skipped" as const,
        },
        {
          id: "next",
          title: "Report",
          description: "Write the remaining report",
        },
      ],
    };
    const execute = preparePlanAnswers(progress, reviewAnswers(progress));
    const message = formatPlanFollowup(
      progress,
      execute.action,
      execute.answers,
      translate
    );
    expect(message).toContain(translate("chat.planReview.executeInstruction"));
    expect(message).toContain(progress.title);
    expect(message).toContain("1. Verified input");
    expect(message).toContain("The source has been checked");
    expect(message).toContain(translate("chat.planReview.followup.completed"));
    expect(message).toContain(translate("chat.planReview.followup.skipped"));
    expect(message).toContain(translate("chat.planReview.followup.remaining"));
    expect(message).not.toContain('{"title":');
    expect(JSON.parse(execute.answers[1].value as string)).toEqual({
      title: progress.title,
      steps: progress.steps,
    });

    const feedback = "Use a shorter report.\nKeep the verified input.";
    const revised = preparePlanAnswers(progress, [
      { ...reviewAnswers(progress)[0], value: "revise_plan" },
      { ...reviewAnswers(progress)[1], value: feedback },
    ]);
    const revision = formatPlanFollowup(
      progress,
      revised.action,
      revised.answers,
      translate
    );
    expect(revision).toContain(feedback);
    expect(revision).toContain(translate("chat.planReview.reviseInstruction"));
    expect(revision).not.toContain(
      translate("chat.planReview.executeInstruction")
    );
    expect(revised.answers[1].value).toBe(feedback);

    const direct = preparePlanAnswers(progress, [
      { ...reviewAnswers(progress)[0], value: "execute_direct" },
      reviewAnswers(progress)[1],
    ]);
    const bypass = formatPlanFollowup(
      progress,
      direct.action,
      direct.answers,
      translate
    );
    expect(bypass).toBe(translate("chat.planReview.directInstruction"));
    expect(bypass).not.toContain(progress.title);
    expect(direct.enablePlan).toBe(false);
    expect(direct.answers[1].value).toBe("");
  }
);
