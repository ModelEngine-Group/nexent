// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  AssistantRuntimeProvider,
  ThreadPrimitive,
  useLocalRuntime,
  type AssistantRuntime,
  type ChatModelAdapter,
} from "@assistant-ui/react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useEffect, type PropsWithChildren } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import {
  RemoteConversationHistoryAdapter,
  restoreEditedBranches,
} from "@/app/newchat/adapter/conversation-thread-list-adapter";
import { ThreadMessages } from "@/app/newchat/assistant-ui/thread";
import {
  SourcesPanelProvider,
  useSourcesPanelState,
} from "@/app/newchat/ui/sources-panel-context";
import { TooltipProvider } from "@/components/ui/tooltip";
import { acknowledgeConversationUser } from "@/lib/conversationRetry";
import type { Agent } from "@/types/agentConfig";

vi.mock("react-i18next", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-i18next")>()),
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: "en", resolvedLanguage: "en" },
  }),
}));
vi.mock("@/app/newchat/assistant-ui/composer", () => ({
  Composer: () => null,
}));
vi.mock("@/app/newchat/assistant-ui/read-aloud", () => ({
  ReadAloudProvider: ({ children }: PropsWithChildren) => children,
  ReadAloudButton: () => null,
}));
vi.mock("react-shiki", () => ({ useShikiHighlighter: vi.fn() }));

const originalQuestion = "Original question";
const originalAnswer = "Original answer";
const agent = { id: 1, name: "Fixture Agent" } as unknown as Agent;
const run = vi.fn<ChatModelAdapter["run"]>(async () => ({
  content: [{ type: "text", text: "Edited answer" }],
}));
let runtime: AssistantRuntime;

function Harness({ readOnly = false, shareMode = false, empty = false } = {}) {
  const sourcesPanel = useSourcesPanelState();
  const localRuntime = useLocalRuntime(
    { run },
    {
      initialMessages: empty
        ? []
        : [
            { id: "question", role: "user", content: originalQuestion },
            { id: "answer", role: "assistant", content: originalAnswer },
          ],
    }
  );
  useEffect(() => {
    runtime = localRuntime;
  }, [localRuntime]);
  return (
    <AssistantRuntimeProvider runtime={localRuntime}>
      <TooltipProvider>
        <ThreadPrimitive.Root>
          <SourcesPanelProvider value={sourcesPanel}>
            <ThreadMessages
              agent={agent}
              readOnly={readOnly}
              shareMode={shareMode}
            />
          </SourcesPanelProvider>
        </ThreadPrimitive.Root>
      </TooltipProvider>
    </AssistantRuntimeProvider>
  );
}

beforeEach(() => run.mockClear());

it("shows timestamps for new messages and prefers saved timestamps when opening history", async () => {
  const { container } = render(<Harness empty />);
  act(() => runtime.thread.append("First message in a new conversation"));
  expect(await screen.findByText("Edited answer")).toBeVisible();

  expect(screen.getAllByRole("separator")).toHaveLength(1);
  const messageTimes = [...container.querySelectorAll("time")].slice(1);
  expect(messageTimes.map((time) => time.dateTime)).toEqual(
    runtime.thread.getState().messages.map((message) =>
      message.createdAt.toISOString()
    )
  );
  expect(messageTimes).toHaveLength(2);
  expect(messageTimes[0].previousElementSibling).toBeNull();
  expect(messageTimes[0].nextElementSibling).toHaveAccessibleName(
    "chat.thread.copy"
  );
  expect(messageTimes[0].closest(".aui-user-action-bar-wrapper")).toBeTruthy();
  expect(messageTimes[1].closest(".aui-assistant-action-bar-root")).toBeTruthy();
  expect(messageTimes[1].previousElementSibling).toHaveAccessibleName(
    "chat.thread.more"
  );

  const savedTime = new Date(2026, 0, 3, 14, 27);
  const history = await new RemoteConversationHistoryAdapter(
    () => "42",
    async () => ({ remoteId: "42", externalId: "42" }),
    async () => ({
      conversation_id: 42,
      create_time: savedTime.getTime(),
      message: [
        { role: "user", message_id: 1, message: "Older message" },
        {
          role: "assistant",
          message_id: 2,
          message: [{ type: "final_answer", content: "Saved message" }],
          create_time: savedTime.getTime(),
        },
      ],
    })
  ).load();
  act(() => runtime.thread.import(history));

  expect(screen.getByText("Older message")).toBeVisible();
  expect(screen.getByText("Saved message")).toBeVisible();
  expect(screen.getByText("14:27")).toHaveAttribute(
    "datetime",
    savedTime.toISOString()
  );
  expect(screen.getAllByRole("separator")).toHaveLength(1);
  expect(container.querySelectorAll("time")).toHaveLength(2);
});

async function openEditor(user: ReturnType<typeof userEvent.setup>) {
  await user.hover(await screen.findByText(originalQuestion));
  await user.click(
    await screen.findByRole("button", { name: "chat.thread.edit" })
  );
  return screen.getByRole("textbox", { name: "chat.thread.edit" });
}

it("opens the original message in the registered inline edit composer", async () => {
  const user = userEvent.setup();
  const { container } = render(<Harness />);
  expect(await screen.findByText(originalQuestion)).toBeVisible();
  const input = await openEditor(user);
  expect(input).toHaveValue(originalQuestion);
  expect(container.querySelectorAll("textarea")).toHaveLength(1);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByText(originalAnswer)).toBeVisible();
  expect(run).not.toHaveBeenCalled();
});

it.each(["button", "Escape"])(
  "cancels with %s without changing the original conversation",
  async (method) => {
    const user = userEvent.setup();
    render(<Harness />);
    const originalMessages = runtime.thread.getState().messages;
    const input = await openEditor(user);
    await user.clear(input);
    await user.type(input, "Discard this edit");
    if (method === "button") {
      await user.click(screen.getByRole("button", { name: "common.cancel" }));
    } else {
      await user.keyboard("{Escape}");
    }
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(await screen.findByText(originalQuestion)).toBeVisible();
    expect(screen.getByText(originalAnswer)).toBeVisible();
    expect(runtime.thread.getState().messages).toEqual(originalMessages);
    expect(run).not.toHaveBeenCalled();
  }
);

it("keeps plain Enter multiline and sends the edited branch exactly once", async () => {
  const user = userEvent.setup();
  acknowledgeConversationUser("question", 101, 0);
  render(<Harness />);
  const input = await openEditor(user);
  await user.clear(input);
  expect(
    screen.getByRole("button", { name: "chat.composer.send" })
  ).toBeDisabled();
  await user.type(input, "Edited question{Enter}Second line");
  expect(input).toHaveValue("Edited question\nSecond line");
  expect(run).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "chat.composer.send" }));
  await waitFor(() => expect(run).toHaveBeenCalledTimes(1));
  expect(run.mock.calls[0][0].runConfig?.custom).toMatchObject({
    edited_from_message_id: 101,
  });
  expect(run.mock.calls[0][0].messages.at(-1)?.content).toEqual([
    { type: "text", text: "Edited question\nSecond line" },
  ]);
  await waitFor(() => expect(screen.getByText("Edited answer")).toBeVisible());
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  expect(
    runtime.thread.getState().messages.map((message) => message.role)
  ).toEqual(["user", "assistant"]);
});

it("ignores Escape during IME composition", async () => {
  const user = userEvent.setup();
  render(<Harness />);
  const input = await openEditor(user);
  fireEvent.keyDown(input, { key: "Escape", isComposing: true });
  expect(input).toBeInTheDocument();
  expect(run).not.toHaveBeenCalled();
});

it.each([{ readOnly: true }, { readOnly: true, shareMode: true }])(
  "does not offer message editing in restricted mode %j",
  async (props) => {
    const user = userEvent.setup();
    render(<Harness {...props} />);
    await user.hover(await screen.findByText(originalQuestion));
    expect(
      screen.queryByRole("button", { name: "chat.thread.edit" })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(run).not.toHaveBeenCalled();
  }
);

it("restores edited questions with their own answers and preserves ordinary follow-ups", async () => {
  const history = await new RemoteConversationHistoryAdapter(
    () => "42",
    async () => ({ remoteId: "42", externalId: "42" }),
    async () => ({
      conversation_id: "42",
      create_time: 0,
      message: [1, 3, 5, 7, 9, 11].flatMap((id) => [
        {
          role: "user" as const,
          message_id: id,
          message_index: id - 1,
          message: id === 5 ? "edited" : "same text",
          edited_from_message_id: new Map([
            [5, 3],
            [7, 5],
            [11, 99],
          ]).get(id),
        },
        {
          role: "assistant" as const,
          message_id: id + 1,
          message_index: id,
          message: [{ type: "final_answer", content: String(id) }],
        },
      ]),
    })
  ).load();
  expect(history.headId).toBe("12");
  expect(history.messages.map((entry) => entry.parentId)).toEqual([
    null,
    "1",
    "2",
    "3",
    "2",
    "5",
    "2",
    "7",
    "8",
    "9",
    "10",
    "11",
  ]);
});

it("opens the latest root edit after reload and switches back to the original answer", async () => {
  render(<Harness empty />);
  const history = await new RemoteConversationHistoryAdapter(
    () => "42",
    async () => ({ remoteId: "42", externalId: "42" }),
    async () => ({
      conversation_id: 42,
      create_time: 0,
      next_cursor: null,
      message: [
        { role: "user", message_id: 1, message_index: 0, message: "Hello" },
        {
          role: "assistant",
          message_id: 2,
          message_index: 1,
          message: [{ type: "final_answer", content: "Hi" }],
        },
        {
          role: "user",
          message_id: 3,
          message_index: 2,
          message: "How are you?",
          edited_from_message_id: 1,
        },
        {
          role: "assistant",
          message_id: 4,
          message_index: 3,
          message: [{ type: "final_answer", content: "Fine" }],
        },
      ],
    })
  ).load();
  // Simulate prepending the page containing the source to an existing thread.
  const joined = history.messages.map((entry) =>
    entry.message.id === "3" ? { ...entry, parentId: "2" } : entry
  );
  expect(restoreEditedBranches(joined)).toEqual(history.messages);
  act(() => runtime.thread.import(history));
  const visibleIds = () =>
    runtime.thread.getState().messages.map(({ id }) => id);
  expect(visibleIds()).toEqual(["3", "4"]);
  act(() =>
    runtime.thread.getMessageById("3").switchToBranch({ position: "previous" })
  );
  expect(visibleIds()).toEqual(["1", "2"]);
  act(() =>
    runtime.thread.getMessageById("1").switchToBranch({ position: "next" })
  );
  expect(visibleIds()).toEqual(["3", "4"]);
  expect(run).not.toHaveBeenCalled();
});
