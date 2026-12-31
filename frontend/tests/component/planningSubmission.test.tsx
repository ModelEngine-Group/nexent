// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { ClarificationMessageCard } from "@/app/newchat/components/clarification-message-card";
import { parseReviewPlan } from "@/lib/planning";
import type { ClarificationForm } from "@/types/clarification";

const harness = vi.hoisted(() => ({ append: vi.fn(), messageId: "source" }));
vi.mock("@assistant-ui/react", () => ({
  useAui: () => ({
    threads: () => ({
      __internal_getAssistantRuntime: () => ({
        threads: {
          getState: () => ({ mainThreadId: "thread" }),
          getById: () => ({
            getState: () => ({
              isDisabled: false,
              isRunning: false,
              messages: [{ id: harness.messageId }],
            }),
            composer: { getState: () => ({ runConfig: {} }) },
            append: harness.append,
          }),
        },
      }),
    }),
  }),
  useAuiState: (select: (state: unknown) => unknown) =>
    select({
      message: { id: harness.messageId, status: { type: "complete" } },
      threads: { mainThreadId: "thread" },
      thread: {
        messages: [{ id: harness.messageId }],
        isRunning: false,
        isDisabled: false,
      },
    }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/components/interaction/creation-mode-context", () => ({
  useCreationModeConfirmationContext: () => null,
}));
vi.mock("@/app/newchat/utils/ordinary-send", () => ({
  protectOrdinarySend: (
    _thread: unknown,
    callbacks: { onStarted: () => void }
  ) => {
    callbacks.onStarted();
    return {};
  },
  ordinarySendError: () => "rejected",
}));

beforeEach(() => {
  harness.append.mockClear();
  harness.messageId = "source";
  sessionStorage.clear();
});

it("submits an exact-budget plan with its complete content and formatted instructions", async () => {
  const id = "00000000-0000-4000-8000-000000000001";
  const content = {
    title: "Review",
    steps: [{ id: "a", title: "Output", description: "" }],
  };
  content.steps[0].description = "x".repeat(
    8000 - new TextEncoder().encode(JSON.stringify(content)).length
  );
  expect(new TextEncoder().encode(JSON.stringify(content))).toHaveLength(8000);
  const plan = parseReviewPlan(
    JSON.stringify({
      plan_id: id,
      ...content,
      steps: content.steps.map((step) => ({ ...step, status: "pending" })),
    })
  );
  expect(plan).not.toBeNull();
  const form: ClarificationForm = {
    schema_version: 1,
    questions: [
      {
        id: `plan_action_${id}`,
        type: "single_choice",
        title: "Action",
        required: true,
        allow_other: false,
        placeholder: "",
        options: [
          { id: "execute_plan", label: "Execute" },
          { id: "execute_direct", label: "Without plan" },
          { id: "revise_plan", label: "Revise" },
        ],
      },
      {
        id: `plan_content_${id}`,
        type: "text",
        title: "Feedback",
        required: false,
        options: [],
        allow_other: false,
        placeholder: "",
      },
    ],
  };
  render(
    <ClarificationMessageCard
      data={{ form, plan, completed: true, unitIndex: 1 }}
    />
  );
  fireEvent.click(
    screen.getByRole("button", { name: "chat.clarification.submit" })
  );
  await waitFor(() => expect(harness.append).toHaveBeenCalledTimes(1));
  const message = harness.append.mock.calls[0][0];
  expect(message.content[0].text.length).toBeGreaterThan(8000);
  expect(message.content[0].text).toContain(
    "chat.planReview.executeInstruction"
  );
  expect(
    JSON.parse(message.metadata.custom.clarificationResponse.answers[1].value)
  ).toEqual(content);
  expect(message.content[0].text).not.toContain('{"title":');
  expect(message.content[0].text).toContain(content.title);
  expect(message.content[0].text).toContain(content.steps[0].description);
  expect(message.runConfig.custom.enablePlan).toBe(true);
});

it("preserves the existing per-answer budget for multi-question generic forms", async () => {
  const form = {
    schema_version: 1,
    questions: ["first", "second"].map((id) => ({
      id,
      type: "text",
      title: id,
      required: true,
    })),
  };
  const answers = form.questions.map((question) => ({
    questionId: question.id,
    value: "x".repeat(5000),
    otherText: null,
  }));
  render(
    <ClarificationMessageCard data={{ form, answers, completed: true }} />
  );
  fireEvent.click(
    screen.getByRole("button", { name: "chat.clarification.submit" })
  );
  await waitFor(() => expect(harness.append).toHaveBeenCalledTimes(1));
  const message = harness.append.mock.calls[0][0];
  expect(message.metadata.custom.clarificationResponse.answers).toEqual(
    answers
  );
  expect(message.runConfig.custom.enablePlan).toBeUndefined();
});

it("still rejects an oversized individual answer before appending a run", async () => {
  render(
    <ClarificationMessageCard
      data={{
        form: {
          schema_version: 1,
          questions: [
            { id: "input", type: "text", title: "Input", required: true },
          ],
        },
        answers: [
          { questionId: "input", value: "x".repeat(8001), otherText: null },
        ],
        completed: true,
      }}
    />
  );
  fireEvent.click(
    screen.getByRole("button", { name: "chat.clarification.submit" })
  );
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Check the answer"
  );
  expect(harness.append).not.toHaveBeenCalled();
});

function cancelledReviewData(planId = "00000000-0000-4000-8000-000000000008") {
  return {
    form: {
      schema_version: 1,
      questions: [
        {
          id: `plan_action_${planId}`,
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
          id: `plan_content_${planId}`,
          type: "text",
          title: "Feedback",
          required: false,
        },
      ],
    },
    plan: parseReviewPlan(
      JSON.stringify({
        plan_id: planId,
        title: "Review",
        steps: [
          {
            id: "a",
            title: "Output",
            description: "Write inline",
            status: "pending",
          },
        ],
      })
    ),
    completed: true,
    unitIndex: 1,
  };
}

it("clears cancelled feedback and retains cancellation after remount without a run", async () => {
  const data = cancelledReviewData();
  const page = render(<ClarificationMessageCard data={data} />);
  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "Abandoned feedback" },
  });
  await waitFor(() =>
    expect(sessionStorage.getItem("plan:thread:source:1")).toContain(
      "Abandoned feedback"
    )
  );
  fireEvent.click(screen.getByRole("button", { name: "common.cancel" }));
  expect(screen.getByRole("status")).toHaveTextContent(
    "chat.planReview.cancelled"
  );
  expect(sessionStorage.getItem("plan:thread:source:1")).toBeNull();
  page.unmount();
  harness.messageId = "persisted-source";
  const reloaded = render(
    <ClarificationMessageCard data={{ ...data, unitIndex: 42 }} />
  );
  expect(await screen.findByRole("status")).toHaveTextContent(
    "chat.planReview.cancelled"
  );
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  expect(harness.append).not.toHaveBeenCalled();
  reloaded.rerender(
    <ClarificationMessageCard
      data={cancelledReviewData("00000000-0000-4000-8000-000000000009")}
    />
  );
  await waitFor(() => expect(screen.getByRole("textbox")).toHaveValue(""));
  expect(screen.getByRole("button", { name: "common.cancel" })).toBeEnabled();
});

it("still cancels locally when browser storage is unavailable", () => {
  const denied = vi
    .spyOn(Storage.prototype, "setItem")
    .mockImplementation(() => {
      throw new Error("Denied");
    });
  try {
    render(<ClarificationMessageCard data={cancelledReviewData()} />);
    fireEvent.click(screen.getByRole("button", { name: "common.cancel" }));
    expect(screen.getByRole("status")).toHaveTextContent(
      "chat.planReview.cancelled"
    );
    expect(harness.append).not.toHaveBeenCalled();
  } finally {
    denied.mockRestore();
  }
});
