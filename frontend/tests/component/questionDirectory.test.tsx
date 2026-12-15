// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { PropsWithChildren } from "react";

import { useConversationQuestionDirectory } from "@/app/newchat/assistant-ui/conversation-question-directory";
import {
  collectQuestionDirectory,
  mergeQuestionDirectory,
  scrollThreadToMessage,
  useActiveQuestionId,
  type QuestionMessageLike,
} from "@/app/newchat/utils/question-directory";
import { QuestionDirectoryRail } from "@/app/newchat/ui/question-directory-rail";
import { acknowledgeConversationUser } from "@/lib/conversationRetry";
import { conversationService } from "@/services/conversationService";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) => {
      if (params && "count" in params) return `${key}:${params.count}`;
      if (params && "index" in params) return `${key}:${params.index}`;
      return key;
    },
  }),
}));

vi.mock("@/lib/logger", () => ({
  default: { error: vi.fn(), warn: vi.fn(), log: vi.fn() },
}));

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { id: "user", tenantId: "tenant" } }),
}));

vi.mock("@/services/conversationService", () => ({
  conversationService: { getQuestions: vi.fn() },
}));

const makeMessage = (
  id: string,
  role: string,
  overrides: Record<string, unknown> = {}
): QuestionMessageLike =>
  ({
    id,
    role,
    content: [{ type: "text", text: `question ${id}` }],
    ...overrides,
  }) as QuestionMessageLike;

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  document.body.innerHTML = "";
});

test("QuestionDirectoryRail hides for an empty conversation", () => {
  const { container } = render(
    <QuestionDirectoryRail questions={[]} onJump={vi.fn()} />
  );
  expect(container.firstChild).toBeNull();
});

test("QuestionDirectoryRail renders question ticks, marks current and jumps", () => {
  const onJump = vi.fn();
  const questions = collectQuestionDirectory([
    makeMessage("u1", "user"),
    makeMessage("u2", "user"),
  ]);
  const { container } = render(
    <QuestionDirectoryRail
      questions={questions}
      onJump={onJump}
      activeMessageId="u2"
    />
  );
  const first = screen.getByRole("button", { name: "chat.questions.jump:1" });
  const second = screen.getByRole("button", { name: "chat.questions.jump:2" });
  expect(first.getAttribute("aria-current")).toBeNull();
  expect(second.getAttribute("aria-current")).toBe("location");
  expect(
    container.querySelectorAll('[data-slot="question-rail-current-dot"]')
  ).toHaveLength(1);
  fireEvent.click(first);
  expect(onJump).toHaveBeenCalledWith("u1");
});

test("QuestionDirectoryRail previews question and reply on keyboard focus", async () => {
  const questions = collectQuestionDirectory([
    makeMessage("u1", "user"),
    makeMessage("a1", "assistant"),
  ]);
  render(<QuestionDirectoryRail questions={questions} onJump={vi.fn()} />);
  fireEvent.focus(
    screen.getByRole("button", { name: "chat.questions.jump:1" })
  );
  const preview = await screen.findByRole("tooltip");
  expect(preview.textContent).toContain("question u1");
  expect(preview.textContent).toContain("question a1");
});

test("QuestionDirectoryRail suppresses pending and stationary hover previews while scrolling", () => {
  vi.useFakeTimers();
  try {
    const questions = collectQuestionDirectory([makeMessage("u1", "user"), makeMessage("u2", "user")]);
    const renderReply = vi.fn(() => "Reply preview");
    render(<QuestionDirectoryRail questions={questions} onJump={vi.fn()} renderReply={renderReply} />);
    const first = screen.getByRole("button", { name: "chat.questions.jump:1" });
    const second = screen.getByRole("button", { name: "chat.questions.jump:2" });
    const position = { pointerType: "mouse", clientX: 16, clientY: 20 };
    const pointerMove = (target: HTMLElement, clientY = position.clientY) => {
      fireEvent(target, new MouseEvent("pointermove", {
        ...position, clientY, bubbles: true, cancelable: true,
      }));
    };

    pointerMove(first);
    fireEvent.wheel(first, { ...position, deltaY: 60 });
    act(() => vi.advanceTimersByTime(200));
    expect(renderReply).not.toHaveBeenCalled();

    fireEvent.pointerLeave(first, position);
    pointerMove(second);
    act(() => vi.advanceTimersByTime(200));
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(renderReply).not.toHaveBeenCalled();

    pointerMove(second, 21);
    act(() => vi.advanceTimersByTime(200));
    expect(screen.getByRole("tooltip").textContent).toContain("question u2");
    expect(renderReply).toHaveBeenCalledWith(questions[1]);

    fireEvent.wheel(second, { ...position, clientY: 21, deltaY: 60 });
    expect(screen.queryByRole("tooltip")).toBeNull();
    fireEvent.focus(second);
    expect(screen.getByRole("tooltip").textContent).toContain("question u2");
  } finally {
    vi.useRealTimers();
  }
});

test("QuestionDirectoryRail switches previews when moving from Q3 to adjacent Q2", async () => {
  const questions = collectQuestionDirectory([
    makeMessage("u1", "user"),
    makeMessage("u2", "user"),
    makeMessage("u3", "user"),
  ]);
  render(
    <QuestionDirectoryRail
      questions={questions}
      onJump={vi.fn()}
      activeMessageId="u3"
    />
  );
  const second = screen.getByRole("button", { name: "chat.questions.jump:2" });
  const third = screen.getByRole("button", { name: "chat.questions.jump:3" });
  const rect = (x: number, y: number, width: number, height: number) =>
    ({
      x,
      y,
      width,
      height,
      top: y,
      left: x,
      right: x + width,
      bottom: y + height,
      toJSON: () => ({}),
    }) as DOMRect;
  const bounds = vi
    .spyOn(HTMLElement.prototype, "getBoundingClientRect")
    .mockImplementation(function (this: HTMLElement) {
      if (this === second) return rect(0, 15, 32, 15);
      if (this === third) return rect(0, 30, 32, 15);
      // A tall preview beside the ticks overlaps the diagonal hover corridor.
      if (this.getAttribute("role") === "tooltip") return rect(40, 0, 288, 300);
      return rect(0, 0, 0, 0);
    });
  try {
    fireEvent.pointerMove(third, {
      pointerType: "mouse",
      clientX: 31,
      clientY: 38,
    });
    expect((await screen.findByRole("tooltip")).textContent).toContain(
      "question u3"
    );
    fireEvent.pointerLeave(third, {
      pointerType: "mouse",
      clientX: 31,
      clientY: 30,
    });
    fireEvent.pointerMove(second, {
      pointerType: "mouse",
      clientX: 31,
      clientY: 25,
    });
    await waitFor(() => {
      const previews = screen.getAllByRole("tooltip");
      expect(previews).toHaveLength(1);
      expect(previews[0].textContent).toContain("question u2");
      expect(previews[0].textContent).not.toContain("question u3");
    });
    fireEvent.pointerLeave(second, {
      pointerType: "mouse",
      clientX: 0,
      clientY: 15,
    });
    await waitFor(() => expect(screen.queryByRole("tooltip")).toBeNull());
  } finally {
    bounds.mockRestore();
  }
});

test("QuestionDirectoryRail has no expanded-directory entry or search popover", () => {
  const questions = collectQuestionDirectory([
    makeMessage("u1", "user"),
    makeMessage("u2", "user"),
  ]);
  render(<QuestionDirectoryRail questions={questions} onJump={() => {}} />);
  expect(screen.getAllByRole("button")).toHaveLength(2);
  expect(
    screen.queryByRole("button", { name: "chat.questions.viewAll:2" })
  ).toBeNull();
  expect(
    screen.queryByRole("textbox", { name: "chat.questions.search" })
  ).toBeNull();
});

test("QuestionDirectoryRail keeps the active tick visible without scrolling chat", () => {
  const questions = collectQuestionDirectory([
    makeMessage("u1", "user"),
    makeMessage("u2", "user"),
  ]);
  const props = { questions, onJump: vi.fn() };
  const { container, rerender } = render(<QuestionDirectoryRail {...props} />);
  const list = container.querySelector("nav > div") as HTMLDivElement;
  const current = screen.getByRole("button", { name: "chat.questions.jump:2" });
  Object.defineProperties(list, {
    clientHeight: { value: 100 },
    offsetTop: { value: 80 },
  });
  Object.defineProperties(current, {
    offsetTop: { value: 300 },
    offsetHeight: { value: 15 },
  });
  const scrollIntoView = vi.mocked(HTMLElement.prototype.scrollIntoView);
  scrollIntoView.mockClear();
  rerender(<QuestionDirectoryRail {...props} activeMessageId="u2" />);
  expect(list.scrollTop).toBe(215);
  expect(scrollIntoView).not.toHaveBeenCalled();
});

test("QuestionDirectoryRail keeps the same active tick visible when body paging prepends questions", () => {
  const questions = collectQuestionDirectory([
    makeMessage("older", "user"),
    makeMessage("current", "user"),
    makeMessage("latest", "user"),
  ]);
  const props = { activeMessageId: "current", onJump: vi.fn() };
  const { container, rerender } = render(<QuestionDirectoryRail {...props} questions={questions.slice(1)} />);
  const list = container.querySelector("nav > div") as HTMLDivElement;
  const current = container.querySelector('[aria-current="location"]') as HTMLButtonElement;
  let offset = 0;
  Object.defineProperties(list, { clientHeight: { value: 100 } });
  Object.defineProperties(current, {
    offsetTop: { get: () => offset },
    offsetHeight: { value: 15 },
  });
  offset = 300;
  rerender(<QuestionDirectoryRail {...props} questions={questions} />);
  expect(list.scrollTop).toBe(215);
});

test("collectQuestionDirectory extracts user questions in order", () => {
  const messages: QuestionMessageLike[] = [
    makeMessage("u1", "user", {
      content: [{ type: "text", text: "第一问" }],
    }),
    makeMessage("a1", "assistant"),
    makeMessage("u2", "user", {
      content: [{ type: "text", text: "第二问" }],
    }),
  ];

  const questions = collectQuestionDirectory(messages);

  expect(questions).toHaveLength(2);
  expect(questions[0]).toMatchObject({
    key: "u1",
    messageId: "u1",
    index: 1,
    summary: "第一问",
    kind: "text",
  });
  expect(questions[1]).toMatchObject({
    key: "u2",
    messageId: "u2",
    index: 2,
    kind: "text",
  });
});

test("mergeQuestionDirectory includes loaded turns on both sides of the summary page once", () => {
  const loaded = collectQuestionDirectory([
    makeMessage("1", "user"),
    makeMessage("2", "assistant"),
    makeMessage("3", "user"),
    makeMessage("7", "user"),
    makeMessage("local-draft", "user"),
  ]);
  const fetched = collectQuestionDirectory([
    makeMessage("3", "user"),
    makeMessage("5", "user"),
    makeMessage("7", "user"),
  ]);
  const persisted = new Map(fetched.map((question) => [question.messageId, question]));

  const merged = mergeQuestionDirectory(persisted, loaded);
  expect(merged.map(({ messageId }) => messageId)).toEqual(["1", "3", "5", "7", "local-draft"]);
  expect(merged[0]).toMatchObject({ replyText: "question 2", index: undefined });
  expect(mergeQuestionDirectory(persisted, [])).toEqual(fetched);
});

function directoryPage(first: number, last: number, nextCursor: string | null) {
  const items = Array.from({ length: last - first + 1 }, (_, offset) => {
    const id = first + offset;
    return {
      message_id: id,
      summary: `question ${id}`,
      create_time: id,
      has_attachment: false,
    };
  });
  return { items, next_cursor: nextCursor };
}

function renderDirectory(client: QueryClient, visibleIds: string[], id = 42) {
  const visible = collectQuestionDirectory(visibleIds.map((messageId) => makeMessage(messageId, "user")));
  const wrapper = ({ children }: PropsWithChildren) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return renderHook(() => useConversationQuestionDirectory(id, visible), { wrapper });
}

test("merges an acknowledged question by server ID and keeps the local jump target", async () => {
  const client = new QueryClient();
  const request = vi.mocked(conversationService.getQuestions);
  request.mockResolvedValueOnce(directoryPage(51, 52, null));
  const { result, unmount } = renderDirectory(client, ["local-directory-first", "local-directory-second"]);
  try {
    await waitFor(() => expect(result.current.paging?.busy).toBe(false));
    act(() => {
      acknowledgeConversationUser("local-directory-first", 51, 0);
      acknowledgeConversationUser("local-directory-second", 52, 2);
    });
    expect(result.current.questions.map(({ messageId }) => messageId)).toEqual([
      "local-directory-first", "local-directory-second",
    ]);
    expect(result.current.questions[0]).toMatchObject({
      key: "local-directory-first",
      createdAt: 51,
      serverMessageId: "51",
    });
    const jump = vi.fn();
    render(
      <QuestionDirectoryRail questions={result.current.questions} activeMessageId={null} onJump={jump} />,
    );
    const ticks = screen.getAllByRole("button", { name: "chat.questions.jumpTo" });
    expect(ticks).toHaveLength(2);
    fireEvent.click(ticks[0]);
    expect(jump).toHaveBeenCalledWith("local-directory-first");
  } finally {
    unmount();
    client.clear();
  }
});

test("retries a failed latest page and then retries the same older cursor", async () => {
  const client = new QueryClient();
  const request = vi.mocked(conversationService.getQuestions);
  request
    .mockRejectedValueOnce(new Error("latest unavailable"))
    .mockResolvedValueOnce(directoryPage(41, 80, "before-41"))
    .mockRejectedValueOnce(new Error("older unavailable"))
    .mockResolvedValueOnce(directoryPage(1, 40, null));
  const { result, unmount } = renderDirectory(client, ["80"]);
  try {
    await waitFor(() => expect(result.current.paging?.failed).toBe(true));
    expect(result.current.questions.map(({ messageId }) => messageId)).toEqual(["80"]);
    act(() => result.current.paging?.load());
    await waitFor(() => expect(result.current.questions).toHaveLength(40));
    act(() => result.current.paging?.load());
    await waitFor(() => expect(result.current.paging?.failed).toBe(true));
    expect(result.current.questions).toHaveLength(40);
    act(() => result.current.paging?.load());
    await waitFor(() => expect(result.current.questions).toHaveLength(80));
    expect(result.current.paging?.failed).toBe(false);
    expect(result.current.paging?.canLoad).toBe(false);
    expect(request.mock.calls.map(([, cursor]) => cursor)).toEqual([
      undefined, undefined, "before-41", "before-41",
    ]);
  } finally {
    unmount();
    client.clear();
  }
});

test("refreshes only the latest page on return and continues from its cursor", async () => {
  const client = new QueryClient();
  const request = vi.mocked(conversationService.getQuestions);
  request
    .mockResolvedValueOnce(directoryPage(6, 45, "before-6"))
    .mockResolvedValueOnce(directoryPage(1, 5, null))
    .mockResolvedValueOnce(directoryPage(31, 70, "before-31"))
    .mockResolvedValueOnce(directoryPage(1, 30, null));
  const first = renderDirectory(client, ["45"]);
  try {
    await waitFor(() => expect(first.result.current.paging?.canLoad).toBe(true));
    act(() => first.result.current.paging?.load());
    await waitFor(() => expect(first.result.current.questions).toHaveLength(45));
  } finally {
    first.unmount();
  }
  const returning = renderDirectory(client, Array.from({ length: 20 }, (_, i) => String(51 + i)));
  try {
    await waitFor(() => {
      expect(returning.result.current.questions.map(({ messageId }) => Number(messageId))).toEqual(
        Array.from({ length: 40 }, (_, i) => 31 + i),
      );
    });
    expect(request.mock.calls.map(([, cursor]) => cursor)).toEqual([undefined, "before-6", undefined]);
    act(() => returning.result.current.paging?.load());
    await waitFor(() => {
      expect(returning.result.current.questions.map(({ messageId }) => Number(messageId))).toEqual(
        Array.from({ length: 70 }, (_, i) => 1 + i),
      );
    });
    expect(request.mock.calls.map(([, cursor]) => cursor)).toEqual([undefined, "before-6", undefined, "before-31"]);
  } finally {
    returning.unmount();
    client.clear();
  }
});

test("collectQuestionDirectory uses the first line and truncates long questions", () => {
  const longQuestion = `第一行超长问题${"很".repeat(80)}，后面还有第二行`;
  const questions = collectQuestionDirectory([
    makeMessage("u1", "user", {
      content: [{ type: "text", text: `${longQuestion}\nsecond line` }],
    }),
  ]);

  expect(questions).toHaveLength(1);
  expect(questions[0]?.summary.startsWith("第一行超长问题")).toBe(true);
  expect(questions[0]?.summary.length).toBeLessThanOrEqual(60);
  expect(questions[0]?.summary.endsWith("…")).toBe(true);
  // The full multi-line text is preserved for the tooltip.
  expect(questions[0]?.fullText).toContain("second line");
});

test("collectQuestionDirectory falls back to the first attachment name", () => {
  const questions = collectQuestionDirectory([
    makeMessage("u1", "user", {
      content: [{ type: "file", filename: "data.csv" }],
      attachments: [{ name: "data.csv" }, { name: "extra.txt" }],
    }),
  ]);

  expect(questions).toHaveLength(1);
  expect(questions[0]).toMatchObject({
    kind: "attachment",
    summary: "data.csv",
    fullText: "data.csv",
  });
});

test("collectQuestionDirectory skips empty and non-user messages", () => {
  const questions = collectQuestionDirectory([
    makeMessage("a1", "assistant"),
    makeMessage("u1", "user", { content: [], attachments: [] }),
    makeMessage("u2", "user", {
      content: [{ type: "text", text: "  " }],
    }),
  ]);

  expect(questions).toEqual([]);
});

test("collectQuestionDirectory attaches and caps the assistant reply excerpt", () => {
  const longReply = "回".repeat(450);
  const questions = collectQuestionDirectory([
    makeMessage("u1", "user", { content: [{ type: "text", text: "第一问" }] }),
    makeMessage("a1", "assistant", { content: [{ type: "tool" }] }),
    makeMessage("a2", "assistant", {
      content: [{ type: "text", text: longReply }],
    }),
    makeMessage("u2", "user", { content: [{ type: "text", text: "第二问" }] }),
  ]);

  // Text-free assistant messages (tool calls, reasoning) do not consume the
  // pending reply; the first textual reply wins and is capped at the limit.
  expect(questions[0]?.replyText).toHaveLength(400);
  expect(questions[0]?.replyText?.endsWith("…")).toBe(true);
  // A trailing question without any reply keeps an empty excerpt.
  expect(questions[1]?.replyText).toBe("");
});

test("scrollThreadToMessage scrolls to the target without a highlight frame", () => {
  const element = document.createElement("div");
  element.setAttribute("data-message-id", "msg-42");
  const scrollIntoView = vi.fn();
  element.scrollIntoView = scrollIntoView;
  document.body.appendChild(element);

  const found = scrollThreadToMessage("msg-42");

  expect(found).toBe(true);
  expect(scrollIntoView).toHaveBeenCalledWith({
    behavior: "smooth",
    block: "start",
  });
  expect(element.style.boxShadow).toBe("");
  expect(element.style.transition).toBe("");
});

test("scrollThreadToMessage reports missing targets", () => {
  expect(scrollThreadToMessage("missing")).toBe(false);
  expect(scrollThreadToMessage("")).toBe(false);
});

test("useActiveQuestionId tracks the last question above the viewport midline", async () => {
  const first = document.createElement("div");
  first.setAttribute("data-message-id", "u1");
  const second = document.createElement("div");
  second.setAttribute("data-message-id", "u2");
  document.body.append(first, second);

  const makeRect = (top: number) =>
    ({
      top,
      right: 0,
      bottom: 0,
      left: 0,
      width: 0,
      height: 0,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    }) as DOMRect;

  const getRectSpy = vi
    .spyOn(HTMLElement.prototype, "getBoundingClientRect")
    .mockImplementation(function (this: HTMLElement) {
      // jsdom viewport height is 768, so the midline sits at 384.
      return makeRect(this === first ? 100 : 500);
    });

  const questions = collectQuestionDirectory([
    makeMessage("u1", "user", { content: [{ type: "text", text: "第一问" }] }),
    makeMessage("u2", "user", { content: [{ type: "text", text: "第二问" }] }),
  ]);
  const { result, unmount } = renderHook(() => useActiveQuestionId([...questions].reverse()));

  // Initial computation: only the first question sits above the midline.
  await waitFor(() => expect(result.current).toBe("u1"));

  // Scrolling the second question above the midline switches the marker.
  getRectSpy.mockImplementation(function (this: HTMLElement) {
    return makeRect(this === first ? 100 : 200);
  });
  window.dispatchEvent(new Event("scroll"));
  await waitFor(() => expect(result.current).toBe("u2"));

  unmount();
  getRectSpy.mockRestore();
});
