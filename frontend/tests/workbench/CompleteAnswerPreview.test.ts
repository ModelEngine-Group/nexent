// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, it } from "vitest";
import { createFinalAnswerProjection } from "@/lib/finalAnswerProjection";
import { createReasoningAccumulator } from "@/lib/reasoningAccumulator";

interface AnswerPart {
  type: string;
  text: string;
  isFinalAnswer?: boolean;
  isAnswerPreview?: boolean;
}

it.each(["close", "late-label", "rollback"])(
  "keeps reclassification attached to the replacement reasoning part after %s",
  (operation) => {
    const parts: AnswerPart[] = [];
    const projection = createFinalAnswerProjection(parts);
    const reasoning = createReasoningAccumulator(
      parts,
      projection.replaceReasoningPart
    );
    const body = {
      type: "model_output_thinking",
      content: "Body",
      step_id: "s",
    };
    reasoning.append(body.content);
    projection.recordReasoning(body, parts[0]);
    if (operation === "close") reasoning.close();
    if (operation === "late-label") reasoning.queueStepLabel("Step ");
    if (operation === "rollback") {
      projection.control({
        type: "model_attempt_control",
        content: "",
        phase: "begin",
        attempt_id: "bad",
      });
      reasoning.beginAttempt("bad");
      reasoning.append("Rejected");
      projection.recordReasoning({ ...body, content: "Rejected" }, parts[0]);
      reasoning.rollbackAttempt("bad");
      projection.control({
        type: "model_attempt_control",
        content: "",
        phase: "rollback",
        attempt_id: "bad",
      });
    }
    reasoning.detach();
    projection.apply({
      type: "final_answer",
      content: "Body",
      step_id: "s",
      answer_phase: "complete",
      reclassify_step: true,
    });
    expect(parts).toEqual([
      expect.objectContaining({
        type: "text",
        text: "Body",
        isFinalAnswer: true,
      }),
    ]);
  }
);

it("preserves explicit reasoning when the closed body is confirmed", () => {
  const parts: AnswerPart[] = [];
  const projection = createFinalAnswerProjection(parts);
  const reasoning = createReasoningAccumulator(
    parts,
    projection.replaceReasoningPart
  );
  reasoning.append("Real thought");
  projection.recordReasoning(
    {
      type: "model_output_deep_thinking",
      content: "Real thought",
      step_id: "s",
    },
    parts[0]
  );
  reasoning.append("Body");
  projection.recordReasoning(
    { type: "model_output_thinking", content: "Body", step_id: "s" },
    parts[0]
  );
  reasoning.close();
  projection.apply({
    type: "final_answer",
    content: "Body",
    step_id: "s",
    reclassify_step: true,
  });
  expect(parts[0]).toMatchObject({
    type: "reasoning",
    text: "Real thought",
    status: { type: "done" },
  });
  expect(parts[1]).toMatchObject({
    type: "text",
    text: "Body",
    isFinalAnswer: true,
  });
});

const preview = (content: string, step_id = "s") => ({
  type: "model_output_thinking",
  content,
  step_id,
  answer_phase: "delta" as const,
  answer_preview: true,
});

it("confirms the same preview part without appending a duplicate body", () => {
  const parts: AnswerPart[] = [];
  const projection = createFinalAnswerProjection(parts);
  projection.apply(preview("Long "));
  const slot = parts[0];
  projection.apply(preview("answer"));
  expect(slot).toMatchObject({ text: "Long answer", isFinalAnswer: false });
  projection.apply({
    type: "final_answer",
    content: "Long answer",
    answer_phase: "complete",
    step_id: "s",
  });
  expect(parts).toEqual([slot]);
  expect(slot).toMatchObject({ text: "Long answer", isFinalAnswer: true });
  expect(slot.isAnswerPreview).toBe(false);
});

it("rolls back rejected previews and preserves sibling answers", () => {
  const parts: AnswerPart[] = [];
  const projection = createFinalAnswerProjection(parts);
  projection.apply({
    type: "final_answer",
    content: "Previous",
    answer_phase: "complete",
    step_id: "old",
  });
  projection.apply({
    type: "final_answer",
    content: "Child",
    invocation_id: "child",
  });
  projection.control({
    type: "model_attempt_control",
    content: "",
    phase: "begin",
    attempt_id: "bad",
  });
  projection.apply(preview("Rejected", "new"));
  expect(parts[0]).toMatchObject({ text: "Rejected", isFinalAnswer: false });
  projection.control({
    type: "model_attempt_control",
    content: "",
    phase: "rollback",
    attempt_id: "bad",
  });
  expect(parts.map((part) => part.text)).toEqual(["Previous", "Child"]);
  expect(parts[0].isFinalAnswer).toBe(true);
});

it("removes a rolled-back first preview and keeps an errored preview unconfirmed", () => {
  const parts: AnswerPart[] = [];
  const projection = createFinalAnswerProjection(parts);
  projection.control({
    type: "model_attempt_control",
    content: "",
    phase: "begin",
    attempt_id: "bad",
  });
  projection.apply(preview("Rejected"));
  projection.control({
    type: "model_attempt_control",
    content: "",
    phase: "rollback",
    attempt_id: "bad",
  });
  expect(parts).toEqual([]);
  projection.apply(preview("Partial"));
  expect(parts[0]).toMatchObject({ text: "Partial", isFinalAnswer: false });
});
