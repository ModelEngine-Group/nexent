// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  ClarificationAnswer,
  ClarificationForm,
} from "@/types/clarification";
import type { PlanContent, ReviewPlan } from "@/types/planning";

const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

export function parsePlanContent(value: unknown): PlanContent | null {
  if (
    !record(value) ||
    Object.keys(value).sort().join() !== "steps,title" ||
    typeof value.title !== "string" ||
    !value.title.trim() ||
    value.title.length > 256 ||
    !Array.isArray(value.steps) ||
    value.steps.length < 1 ||
    value.steps.length > 32
  )
    return null;
  const ids = new Set<string>();
  for (const step of value.steps) {
    if (
      !record(step) ||
      !["description,id,title", "description,id,status,title"].includes(
        Object.keys(step).sort().join()
      ) ||
      (step.status !== undefined &&
        !["pending", "completed", "skipped"].includes(String(step.status))) ||
      typeof step.id !== "string" ||
      !step.id.trim() ||
      step.id.length > 128 ||
      ids.has(step.id) ||
      typeof step.title !== "string" ||
      !step.title.trim() ||
      step.title.length > 256 ||
      typeof step.description !== "string" ||
      !step.description.trim()
    )
      return null;
    ids.add(step.id);
  }
  const plan = value as unknown as PlanContent;
  return new TextEncoder().encode(JSON.stringify(plan)).length <= 8000
    ? plan
    : null;
}

export function parseReviewPlan(content: string): ReviewPlan | null {
  try {
    const raw = JSON.parse(content);
    if (
      !record(raw) ||
      typeof raw.plan_id !== "string" ||
      !/^[0-9a-f-]{36}$/i.test(raw.plan_id) ||
      !Array.isArray(raw.steps) ||
      raw.steps.some(
        (step) =>
          !record(step) ||
          !["pending", "completed", "skipped"].includes(String(step.status))
      )
    )
      return null;
    const plan = parsePlanContent({
      title: raw.title,
      steps: raw.steps.map((step) => ({
        id: step.id,
        title: step.title,
        description: step.description,
        ...(step.status !== "pending" ? { status: step.status } : {}),
      })),
    });
    return plan ? { ...plan, planId: raw.plan_id } : null;
  } catch {
    return null;
  }
}

export function matchReviewPlan(
  form: ClarificationForm,
  plan?: ReviewPlan
): ReviewPlan | null {
  if (!plan || form.questions.length !== 2) return null;
  const [action, content] = form.questions;
  return action.id === `plan_action_${plan.planId}` &&
    action.type === "single_choice" &&
    action.required &&
    !action.allow_other &&
    [
      "execute_direct,execute_plan",
      "execute_direct,execute_plan,revise_plan",
    ].includes(
      action.options
        .map((option) => option.id)
        .sort()
        .join()
    ) &&
    content.id === `plan_content_${plan.planId}` &&
    content.type === "text" &&
    !content.required
    ? plan
    : null;
}

export function reviewAnswers(plan: ReviewPlan): ClarificationAnswer[] {
  return [
    {
      questionId: `plan_action_${plan.planId}`,
      value: "execute_plan",
      otherText: null,
    },
    {
      questionId: `plan_content_${plan.planId}`,
      value: "",
      otherText: null,
    },
  ];
}

export function preparePlanAnswers(
  plan: ReviewPlan,
  answers: ClarificationAnswer[]
): {
  answers: ClarificationAnswer[];
  enablePlan: boolean;
  action: "execute_plan" | "execute_direct" | "revise_plan";
} {
  const action = answers.find(
    (answer) => answer.questionId === `plan_action_${plan.planId}`
  )?.value;
  const value = answers.find(
    (answer) => answer.questionId === `plan_content_${plan.planId}`
  )?.value;
  let content: string;
  if (action === "execute_direct") content = "";
  else if (action === "revise_plan") {
    if (
      typeof value !== "string" ||
      !value.trim() ||
      new TextEncoder().encode(value).length > 8000
    )
      throw new Error("Nonempty bounded feedback is required");
    content = value;
  } else if (action === "execute_plan") {
    if (typeof value !== "string" || value.trim())
      throw new Error("Select Request changes to submit feedback");
    const source = parsePlanContent({ title: plan.title, steps: plan.steps });
    if (!source) throw new Error("Invalid source plan");
    content = JSON.stringify(source);
  } else throw new Error("Invalid plan action");
  return {
    action,
    enablePlan: action !== "execute_direct",
    answers: answers.map((answer) =>
      answer.questionId === `plan_content_${plan.planId}`
        ? { ...answer, value: content, otherText: null }
        : answer
    ),
  };
}

/** Render a user-facing request; structured answers remain the original HITL payload. */
export function formatPlanFollowup(
  plan: ReviewPlan,
  action: "execute_plan" | "execute_direct" | "revise_plan",
  answers: ClarificationAnswer[],
  translate: (key: string) => string
): string {
  if (action === "execute_direct")
    return translate("chat.planReview.directInstruction");
  if (action === "revise_plan") {
    const feedback = answers.find(
      (answer) => answer.questionId === `plan_content_${plan.planId}`
    )?.value;
    if (typeof feedback !== "string" || !feedback.trim())
      throw new Error("Nonempty feedback is required");
    return [
      translate("chat.planReview.followup.revise"),
      `${translate("chat.planReview.followup.plan")} ${plan.title}`,
      `${translate("chat.planReview.followup.feedback")}\n${feedback}`,
      translate("chat.planReview.reviseInstruction"),
    ].join("\n\n");
  }
  return [
    translate("chat.planReview.executeInstruction"),
    `${translate("chat.planReview.followup.plan")} ${plan.title}`,
    ...plan.steps.map((step, index) =>
      [
        `${index + 1}. ${step.title}`,
        `   ${step.description}`,
        `   ${translate("chat.planReview.followup.stepId")} ${step.id} · ${translate("chat.planReview.followup.status")} ${translate(`chat.planReview.followup.${step.status ?? "pending"}`)}`,
      ].join("\n")
    ),
    translate("chat.planReview.followup.remaining"),
  ].join("\n\n");
}

export function isPlanningEnabled(
  requested: boolean | undefined,
  entrypoint?: string,
  runtimeMode?: string
): boolean {
  return (
    requested === true &&
    entrypoint !== "workbench" &&
    runtimeMode !== "nl2agent" &&
    runtimeMode !== "nl2skill"
  );
}
