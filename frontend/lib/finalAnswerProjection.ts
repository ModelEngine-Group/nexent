// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

interface AnswerEvent {
  type: string;
  content: string;
  invocation_id?: string;
  step_id?: string;
  attempt_id?: string;
  phase?: string;
  answer_phase?: "delta" | "complete";
  answer_preview?: boolean;
  reclassify_step?: boolean;
}

interface AnswerSlot {
  part: {
    type: "text";
    text: string;
    isFinalAnswer?: boolean;
    isAnswerPreview?: boolean;
    answerStepId?: string;
    metadata?: object;
  };
  pending: boolean;
}

/** Project one answer slot per invocation, using roles rather than text matching. */
export function createFinalAnswerProjection(
  parts: any[],
  remove: (index: number) => void = (index) => {
    parts.splice(index, 1);
  }
) {
  const answers = new Map<string, AnswerSlot>();
  const labels = new Map<string, string>();
  const reasoning = new Map<
    string,
    { part: any; deep: string; body: string }
  >();
  const attempts = new Map<
    string,
    {
      scope: string;
      answer?: AnswerSlot;
      text: string;
      stepId?: string;
      isFinalAnswer?: boolean;
      isAnswerPreview?: boolean;
      reasoning: [string, { part: any; deep: string; body: string }][];
    }
  >();
  const scope = (event: AnswerEvent) => event.invocation_id ?? "parent";
  const step = (event: AnswerEvent) => `${scope(event)}/${event.step_id ?? ""}`;
  return {
    replaceReasoningPart(previous: unknown, next: unknown) {
      const rebind = (entry: { part: unknown }) => {
        if (entry.part === previous) entry.part = next;
      };
      for (const entry of reasoning.values()) rebind(entry);
      for (const checkpoint of attempts.values())
        for (const [, entry] of checkpoint.reasoning) rebind(entry);
    },
    recordStep(event: AnswerEvent) {
      labels.set(step(event), event.content);
      const key = scope(event);
      const answer = answers.get(key);
      const previousStepId = answer?.part.answerStepId;
      // A rejected answer can have streamed before the next model step starts.
      // Its slot must not be reused ahead of that step's reasoning.
      if (
        answer?.pending &&
        previousStepId &&
        event.step_id &&
        previousStepId !== event.step_id
      ) {
        const index = parts.indexOf(answer.part);
        if (index >= 0) remove(index);
        answers.delete(key);
      }
    },
    recordReasoning(event: AnswerEvent, part: any) {
      if (!part) return;
      const key = step(event);
      const entry = reasoning.get(key) ?? { part, deep: "", body: "" };
      entry.part = part;
      if (event.type === "model_output_deep_thinking")
        entry.deep += event.content;
      else entry.body += event.content;
      reasoning.set(key, entry);
    },
    control(event: AnswerEvent) {
      if (!event.attempt_id) return;
      const key = scope(event);
      if (event.phase === "begin") {
        const answer = answers.get(key);
        const part = answer?.part;
        attempts.set(event.attempt_id, {
          scope: key,
          answer,
          text: part?.text ?? "",
          stepId: part?.answerStepId,
          isFinalAnswer: part?.isFinalAnswer,
          isAnswerPreview: part?.isAnswerPreview,
          reasoning: [...reasoning]
            .filter(([id]) => id.startsWith(key + "/"))
            .map(([id, entry]) => [id, { ...entry }]),
        });
      } else {
        const checkpoint = attempts.get(event.attempt_id);
        attempts.delete(event.attempt_id);
        if (event.phase !== "rollback" || !checkpoint) return;
        for (const id of reasoning.keys()) {
          if (id.startsWith(checkpoint.scope + "/")) reasoning.delete(id);
        }
        for (const [id, entry] of checkpoint.reasoning)
          reasoning.set(id, entry);
        const part = answers.get(checkpoint.scope)?.part;
        if (part && part !== checkpoint.answer?.part) {
          const index = parts.indexOf(part);
          if (index >= 0) remove(index);
        }
        if (checkpoint.answer) {
          const { part } = checkpoint.answer;
          part.text = checkpoint.text;
          part.answerStepId = checkpoint.stepId;
          part.isFinalAnswer = checkpoint.isFinalAnswer;
          part.isAnswerPreview = checkpoint.isAnswerPreview;
          answers.set(checkpoint.scope, checkpoint.answer);
        } else answers.delete(checkpoint.scope);
      }
    },
    apply(event: AnswerEvent, metadata?: object) {
      const isPreview =
        event.answer_preview === true && event.answer_phase === "delta";
      let content = event.content;
      if (event.reclassify_step && event.step_id) {
        for (const [key, entry] of reasoning) {
          if (key !== step(event)) continue;
          const part = entry.part;
          if (!content) content = entry.body;
          if (entry.deep.trim()) {
            part.text = (labels.get(key) ?? "") + entry.deep;
            part.status = { type: "done" };
          } else {
            const index = parts.indexOf(part);
            if (index >= 0) remove(index);
          }
          reasoning.delete(key);
        }
      }
      const key = scope(event);
      let part = answers.get(key)?.part;
      if (!part && content) {
        part = {
          type: "text",
          text: "",
          isFinalAnswer: !isPreview,
          ...(metadata && { metadata }),
        };
        parts.push(part);
      }
      if (!part) return;
      answers.set(key, { part, pending: event.answer_phase === "delta" });
      if (isPreview || part.isAnswerPreview) {
        part.isAnswerPreview = isPreview;
        part.isFinalAnswer = !isPreview;
      }
      if (event.answer_phase === "delta") {
        if (event.step_id && part.answerStepId !== event.step_id)
          part.text = "";
        if (event.step_id) part.answerStepId = event.step_id;
        part.text += content;
      } else if (content) part.text = content;
    },
  };
}
