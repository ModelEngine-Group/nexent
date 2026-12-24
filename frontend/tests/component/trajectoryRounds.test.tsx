// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState, type ReactNode } from "react";
import {
  fireEvent,
  render as renderView,
  screen,
  within,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { trajectoryService } from "@/services/trajectoryService";
import { expect, it, vi, beforeEach } from "vitest";
import { ConversationRounds } from "@/app/observability/components/ConversationRounds";
import { sourceKey } from "@/lib/evolution";
import {
  changeRounds,
  searchSources,
  reviewKey,
  roundState,
  conversationRounds,
  selectable,
} from "@/lib/trajectoryRounds";
import type { MatchedReply, TraceSegment } from "@/types/evolution";
import type { TrajectoryListState } from "@/types/trajectory";
import { record } from "./trajectoryFixtures";

vi.mock("@/services/trajectoryService", () => ({
  trajectoryService: { roundInputs: vi.fn() },
}));
const roundInputs = vi.mocked(trajectoryService.roundInputs);
beforeEach(() => {
  roundInputs.mockReset().mockResolvedValue({ items: [] });
});
function render(view: ReactNode) {
  const client = new QueryClient();
  return renderView(view, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (k: string, p?: { number?: number }) =>
      p?.number ? k + " " + p.number : k,
  }),
}));
vi.mock("@/hooks/evolution/useEvolution", () => ({
  useEvolutionText: () => (k: string, p?: { number?: number }) =>
    p?.number ? k + " " + p.number : k,
}));

function segment(n: number, status = "success"): TraceSegment {
  return {
    turn_no: n,
    trajectory_id: "run-" + n,
    status,
    models: n === 1 ? ["Model A", "Model B"] : [],
    duration_ms: n === 1 ? 1250 : n === 2 ? 0 : null,
    total_tokens: n === 1 ? 302 : n === 2 ? 0 : null,
    agent_id: "3",
    agent_version_no: 0,
    started_at: "2026-12-21T01:00:00Z",
  };
}
function reply(
  n: number,
  parts: TraceSegment[],
  opinion: MatchedReply["opinion_flag"] = "Y"
): MatchedReply {
  return {
    source: {
      conversation_id: 61,
      assistant_message_id: n,
      reply_revision: 1,
      feedback_revision: 2,
    },
    segments: parts,
    root_agent_id: "3",
    question_preview: "Question " + n,
    answer_preview: "Answer " + n,
    opinion_flag: opinion,
    has_comment: false,
    started_at: "2026-12-21T01:00:00Z",
    execution_count: parts.length,
  };
}
const parent = reply(10, [segment(10, "error"), segment(11)], "N");
const hit = (n: number) => ({
  ...segment(n),
  conversation_id: 61,
  reply_source: parent.source,
  reply_execution_count: 2,
});

it("combines only all readable runs of one reply, across pages and revisions", () => {
  const first = hit(10);
  const second = hit(11);
  const single = { conversation_id: 61, trajectory_id: "run-10" };
  expect(searchSources([first])).toEqual([single]);
  expect(searchSources([first, second])).toEqual([parent.source]);
  expect(searchSources([first, first])).toEqual([single]);
  expect(searchSources([first, { ...second, status: "expired" }])).toEqual([
    single,
  ]);
  const edited = { ...parent.source, feedback_revision: 3 };
  expect(reviewKey(edited)).not.toBe(reviewKey(parent.source));
  expect(reviewKey({ ...parent.source, reply_revision: 2 })).not.toBe(
    reviewKey(parent.source)
  );
  expect(searchSources([first, { ...second, reply_source: edited }])).toEqual([
    single,
    { conversation_id: 61, trajectory_id: "run-11" },
  ]);
  expect(
    searchSources([first, second, { ...hit(12), reply_source: null }])
  ).toEqual([parent.source, { conversation_id: 61, trajectory_id: "run-12" }]);
});

const base = {
  ...record,
  conversation_id: "61",
  matched_replies: [parent, reply(1, [segment(1)]), reply(12, [segment(12)])],
  independent_executions: Array.from({ length: 8 }, (_, i) => segment(9 - i)),
};
const rounds = conversationRounds(base);
const keys = (chosen: TrajectoryListState["chosen"]) =>
  new Set(chosen.map((x) => sourceKey(x.source)));

it("orders standalone and associated turns and preserves unnumbered legacy replies", () => {
  const legacy = reply(80, [], null);
  const items = conversationRounds({
    ...base,
    matched_replies: [...base.matched_replies, legacy],
  });
  expect(items.slice(0, -1).map((item) => item.segment?.turn_no)).toEqual(
    Array.from({ length: 12 }, (_, i) => i + 1)
  );
  expect(items.at(-1)?.segment).toBeUndefined();
  expect(changeRounds([], items.slice(-1), true)).toEqual([
    {
      source: legacy.source,
      title: "Conversation",
      startedAt: legacy.started_at,
    },
  ]);
});

it("merges complete answers and splits a deselected turn without duplicating or dropping other conversations", () => {
  const other = { source: { conversation_id: 62, trajectory_id: "run-10" } };
  const part = changeRounds([other], [rounds[9]], true);
  expect(part).toEqual([
    other,
    {
      source: { conversation_id: 61, trajectory_id: "run-10" },
      title: "Conversation",
      startedAt: rounds[9].segment!.started_at,
    },
  ]);
  expect(roundState(rounds.slice(9, 11), keys(part)).indeterminate).toBe(true);
  const full = changeRounds(part, [rounds[10]], true);
  expect(full).toEqual([
    other,
    {
      source: parent.source,
      title: "Conversation",
      startedAt: parent.started_at,
    },
  ]);
  expect(roundState(rounds.slice(9, 11), keys(full))).toMatchObject({
    checked: true,
    count: 2,
  });
  expect(changeRounds(full, [rounds[10]], false)).toEqual(part);
  expect(changeRounds(part, rounds.slice(9, 11), true)).toEqual(full);
  expect(changeRounds(full, rounds.slice(9, 11), false)).toEqual([other]);
});

it("never promotes an answer with a missing segment or exports an unavailable execution", () => {
  const row = {
    ...base,
    matched_replies: [reply(2, [segment(1), segment(2, "expired")])],
    independent_executions: [segment(3, "unarchived")],
  };
  const list = conversationRounds(row);
  expect(changeRounds([], list, true)).toEqual([
    {
      source: { conversation_id: 61, trajectory_id: "run-1" },
      title: "Conversation",
      startedAt: segment(1).started_at,
    },
  ]);
  expect(selectable(row)).toEqual([]);
  expect(roundState(list.slice(1), new Set())).toMatchObject({
    total: 0,
    checked: false,
  });
});

function Fixture({ size = 12, initial = 1, busy = false, open = vi.fn() }) {
  const [page, setPage] = useState(initial);
  const [chosen, setChosen] = useState<TrajectoryListState["chosen"]>([]);
  return (
    <ConversationRounds
      row={base}
      rounds={rounds.slice(0, size)}
      selected={keys(chosen)}
      toggle={(items, checked) =>
        setChosen((prev) => changeRounds(prev, items, checked))
      }
      page={page}
      changePage={setPage}
      busy={busy}
      open={open}
    />
  );
}
const box = (name: string) => screen.getByRole("checkbox", { name });
it("keeps select-page in the first header on short conversations and toggles available turns only", () => {
  render(<Fixture size={3} />);
  const headers = screen.getAllByRole("columnheader");
  const selectPage = within(headers[0]).getByRole("checkbox", {
    name: "checkRoundPage",
  });
  expect(headers.slice(1).map((node) => node.textContent)).toEqual([
    "roundColumn",
    "questionAnswer",
    "roundVersion",
    "trajectory.status",
    "trajectory.models",
    "roundDuration",
    "trajectory.totalTokens",
    "opinion",
    "comment",
    "executionTime",
    "trajectoryId",
  ]);
  expect(screen.queryByRole("navigation")).toBeNull();
  fireEvent.click(box("independentExecution 2"));
  expect(selectPage).toHaveProperty("indeterminate", true);
  fireEvent.click(selectPage);
  expect(selectPage).toBeChecked();
  expect(box("Question 1")).toBeChecked();
  expect(box("independentExecution 3")).toBeChecked();
  fireEvent.click(selectPage);
  expect(box("Question 1")).not.toBeChecked();
  expect(box("independentExecution 2")).not.toBeChecked();
  expect(box("independentExecution 3")).not.toBeChecked();
});
it("renders comments independently of ratings and does not invent feedback for standalone runs", () => {
  const list = conversationRounds({
    ...base,
    matched_replies: [
      {
        ...reply(1, [segment(1)], null),
        has_comment: true,
        comment_preview: "Check dates",
      },
      reply(2, [segment(2)], "N"),
    ],
    independent_executions: [segment(3)],
  });
  const { container } = render(
    <ConversationRounds
      row={base}
      rounds={list}
      page={1}
      changePage={vi.fn()}
      open={vi.fn()}
      selected={new Set()}
      busy={false}
      toggle={vi.fn()}
    />
  );
  const cells = (name: string) =>
    Array.from(container.querySelectorAll(".round-entry ." + name)).map(
      (cell) => cell.textContent
    );
  expect(cells("round-rating")).toEqual(["noneFeedback", "N", "—"]);
  expect(cells("round-comment")).toEqual(["Check dates", "—", "—"]);
});
it("paginates only long conversations and clamps the page after a shorter refresh", () => {
  const view = render(<Fixture size={10} initial={3} />);
  expect(screen.queryByRole("navigation")).toBeNull();
  expect(view.container.querySelectorAll(".round-entry")).toHaveLength(10);
  view.rerender(<Fixture size={11} initial={3} />);
  expect(view.container.querySelectorAll(".round-entry")).toHaveLength(1);
  expect(box("singleExecution 11")).toBeEnabled();
  expect(
    screen.getByRole("navigation").previousElementSibling
  ).toContainElement(screen.getByRole("table"));
});
it("selects ratings across pages, keeps unrelated selections and opens each detail without selecting it", async () => {
  const open = vi.fn();
  const { container } = render(<Fixture open={open} />);
  fireEvent.click(box("independentExecution 2"));
  fireEvent.click(box("allPositive"));
  expect(box("Question 1")).toBeChecked();
  expect(box("independentExecution 2")).toBeChecked();
  fireEvent.click(box("Question 10"));
  expect(box("singleExecution 10")).toBeChecked();
  expect(box("allNegative")).toBeChecked();
  fireEvent.click(container.querySelector(".ant-pagination-item-2 a")!);
  expect(
    await screen.findByRole("checkbox", { name: "Question 12" })
  ).toBeChecked();
  expect(box("singleExecution 11")).toBeChecked();
  fireEvent.click(screen.getByRole("switch"));
  expect(container.querySelectorAll(".round-entry")).toHaveLength(5);
  expect(screen.queryByRole("navigation")).toBeNull();
  fireEvent.click(screen.getByRole("switch"));
  expect(container.querySelectorAll(".round-entry")).toHaveLength(2);
  fireEvent.click(box("singleExecution 11"));
  expect(box("allNegative")).toHaveProperty("indeterminate", true);
  fireEvent.click(box("allPositive"));
  expect(box("Question 12")).not.toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "Question 10" }));
  expect(open).toHaveBeenLastCalledWith(parent.source);
  fireEvent.click(screen.getByRole("button", { name: "run-11" }));
  expect(open).toHaveBeenLastCalledWith({
    conversation_id: 61,
    trajectory_id: "run-11",
  });
  expect(box("singleExecution 11")).not.toBeChecked();
  fireEvent.click(box("checkRoundPage"));
  expect(box("singleExecution 11")).toBeChecked();
  expect(box("Question 12")).toBeChecked();
  fireEvent.click(container.querySelector(".ant-pagination-item-1 a")!);
  expect(
    await screen.findByRole("checkbox", { name: "Question 1" })
  ).not.toBeChecked();
  expect(box("independentExecution 2")).toBeChecked();
  expect(box("singleExecution 10")).toBeChecked();
});
it("disables unavailable and pending selections and keeps feedback unavailable for standalone turns", () => {
  const { rerender } = render(<Fixture busy />);
  expect(
    screen
      .getAllByRole("checkbox")
      .every((el) => (el as HTMLInputElement).disabled)
  ).toBe(true);
  rerender(
    <ConversationRounds
      row={base}
      rounds={conversationRounds({
        ...base,
        matched_replies: [],
        independent_executions: [segment(1, "expired")],
      })}
      page={1}
      changePage={vi.fn()}
      open={vi.fn()}
      selected={new Set()}
      busy={false}
      toggle={vi.fn()}
    />
  );
  expect(box("checkRoundPage")).toBeDisabled();
  expect(box("allPositive")).toBeDisabled();
  expect(box("allNegative")).toBeDisabled();
  expect(
    within(screen.getByRole("region")).getByRole("checkbox", {
      name: "independentExecution 1",
    })
  ).toBeDisabled();
  expect(screen.getByRole("button", { name: "run-1" })).toBeDisabled();
});

it("binds question previews by execution ID, keeping actual zero metrics distinct from missing data", async () => {
  roundInputs.mockResolvedValueOnce({
    items: [
      {
        trajectory_id: "run-3",
        input_preview: JSON.stringify({ query: "归档里的问题" }),
      },
      { trajectory_id: "run-2", question_preview: "第二轮的原问题" },
      { trajectory_id: "run-1", question_preview: "Other message" },
    ],
  });
  const { container } = render(<Fixture size={4} />);
  await screen.findByText("第二轮的原问题");
  const rows = container.querySelectorAll(".round-entry");
  expect(roundInputs).toHaveBeenCalledTimes(1);
  expect(roundInputs).toHaveBeenCalledWith(
    base,
    ["run-2", "run-3", "run-4"],
    expect.any(AbortSignal)
  );
  expect(rows[0]).toHaveTextContent("Question 1");
  expect(rows[0]).not.toHaveTextContent("Other message");
  expect(rows[1]).toHaveTextContent("第二轮的原问题");
  expect(rows[2]).toHaveTextContent("归档里的问题");
  expect(rows[3]).toHaveTextContent("questionMissing");
  expect(rows[0].querySelector(".round-version")).toHaveTextContent(
    "trajectory.draftVersion"
  );
  expect(rows[0].querySelector(".round-version")).not.toHaveTextContent("#3");
  expect(rows[0].querySelector(".trajectory-status")).toHaveClass("is-success");
  expect(rows[0].querySelector(".round-models")).toHaveTextContent(
    "Model A, Model B"
  );
  expect(rows[0].querySelector(".round-duration")).toHaveTextContent("1.25 s");
  expect(rows[0].querySelector(".round-tokens")).toHaveTextContent("302");
  expect(rows[1].querySelector(".round-duration")).toHaveTextContent("0 s");
  expect(rows[1].querySelector(".round-tokens")).toHaveTextContent("0");
  for (const selector of [".round-duration", ".round-models", ".round-tokens"])
    expect(rows[2].querySelector(selector)).toHaveTextContent("—");
});
it("keeps missing input explicit on failure and cancels pending lookups on page changes", async () => {
  roundInputs
    .mockRejectedValueOnce(new Error("offline"))
    .mockImplementationOnce(() => new Promise(() => {}));
  const { container } = render(<Fixture />);
  const retry = await screen.findByRole("button", { name: "retryQuestions" });
  const rows = container.querySelectorAll(".round-entry");
  expect(rows[0]).toHaveTextContent("Question 1");
  expect(rows[1]).toHaveTextContent("questionLoadFailed");
  fireEvent.click(retry);
  await waitFor(() => expect(roundInputs).toHaveBeenCalledTimes(2));
  const signal = roundInputs.mock.calls[1][2]!;
  fireEvent.click(container.querySelector(".ant-pagination-item-2 a")!);
  await waitFor(() => expect(signal.aborted).toBe(true));
  expect(roundInputs).toHaveBeenCalledTimes(2);
});

it("shows verified legacy feedback and selects the original execution across pages", () => {
  const item = (n: number) => ({
    ...segment(n),
    feedback: {
      opinion_flag: "N" as const,
      has_comment: true,
      comment_preview: "Check totals",
      question_preview: "Original question",
      answer_preview: "Original answer",
    },
  });
  const list = conversationRounds({
    ...base,
    matched_replies: [],
    independent_executions: [
      item(1),
      ...Array.from({ length: 9 }, (_, i) => segment(i + 2)),
      item(11),
    ],
  });
  const toggle = vi.fn();
  const { container } = render(
    <ConversationRounds
      row={base}
      rounds={list}
      page={1}
      changePage={vi.fn()}
      selected={new Set()}
      busy={false}
      toggle={toggle}
      open={vi.fn()}
    />
  );
  expect(
    container.querySelector(".round-entry .round-question")
  ).toHaveTextContent("Original question");
  expect(
    container.querySelector(".round-entry .round-question")
  ).toHaveTextContent("Original answer");
  expect(roundInputs.mock.calls[0][1]).not.toContain("run-1");
  expect(container.querySelector(".round-rating")).toHaveTextContent("N");
  expect(container.querySelector(".round-comment")).toHaveTextContent(
    "Check totals"
  );
  expect(box("allPositive")).toBeDisabled();
  fireEvent.click(box("allNegative"));
  expect(toggle).toHaveBeenCalledWith([list[0], list[10]], true);
  expect(changeRounds([], toggle.mock.calls[0][0], true)).toEqual([
    {
      source: { conversation_id: 61, trajectory_id: "run-1" },
      title: "Conversation",
      startedAt: segment(1).started_at,
    },
    {
      source: { conversation_id: 61, trajectory_id: "run-11" },
      title: "Conversation",
      startedAt: segment(11).started_at,
    },
  ]);
});
