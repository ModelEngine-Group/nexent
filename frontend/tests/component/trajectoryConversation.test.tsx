// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TrajectoryDrawer } from "@/app/observability/components/TrajectoryDrawer";
import { trajectoryService } from "@/services/trajectoryService";
import { record, traceNode } from "./trajectoryFixtures";
import type { ReactNode } from "react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/services/trajectoryService", () => ({
  trajectoryService: {
    conversation: vi.fn(),
    snapshot: vi.fn(),
    content: vi.fn(),
  },
}));
const api = vi.mocked(trajectoryService);
function emptyDirectory(
  availability: string,
  nextCursor: string | null = null
) {
  return {
    snapshot_id: "empty-conversation",
    conversation_id: record.conversation_id,
    executions: [],
    next_cursor: nextCursor,
    coverage: { complete: false },
    availability,
    active_execution_count: 0,
  };
}

function wrapper({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      <App>{children}</App>
    </QueryClientProvider>
  );
}
beforeEach(() => {
  vi.resetAllMocks();
  api.conversation.mockImplementation(async (_row, params) => ({
    snapshot_id: "conversation",
    conversation_id: record.conversation_id,
    executions: [params.cursor ? 2 : 1].map((round_no) => ({
      trajectory_id: `run-${round_no}`,
      round_no,
      turn_no: round_no,
      root_agent_id: "7",
      business_status: round_no === 1 ? "failed" : "completed",
      availability: "available",
      matches_filters: round_no === 1,
      root_agent_version_no: round_no,
      root_agent_version_name: null,
    })),
    next_cursor: params.cursor ? null : "round-2",
    coverage: { complete: true },
    availability: "available",
    active_execution_count: 0,
  }));
  api.snapshot.mockImplementation(async (row) => ({
    snapshot_id: row.trajectory_id!,
    conversation_id: row.conversation_id,
    trajectory_id: row.trajectory_id!,
    root_node_id: "root",
    nodes: [
      traceNode({
        name: row.trajectory_id!,
        status: row.trajectory_id === "run-1" ? "failed" : "completed",
      }),
    ],
    context_nodes: [],
    next_cursor: null,
    coverage: { complete: true },
    scope: {
      kind: "execution",
      complete: true,
      aggregates: "execution_subtree",
    },
  }));
});

const preparing = {
  preparing: true as const,
  resume_cursor: "first-step",
  processed_bytes: 25,
  total_bytes: 100,
};

it("shows progress while preparing a node page and keeps its page cursor separate", async () => {
  const complete = api.snapshot.getMockImplementation()!;
  let release!: () => void;
  api.snapshot
    .mockImplementationOnce(async (...args) => ({
      ...(await complete(...args)),
      next_cursor: "next-nodes",
    }))
    .mockResolvedValueOnce(preparing)
    .mockResolvedValueOnce({
      ...preparing,
      processed_bytes: 60,
      resume_cursor: "second-step",
    })
    .mockImplementationOnce(async (...args) => {
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      return complete(...args);
    });
  render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });
  await userEvent.click(
    await screen.findByRole("button", { name: "trajectory.loadMore" })
  );
  await waitFor(() => expect(api.snapshot).toHaveBeenCalledTimes(4));
  expect(screen.getByRole("treeitem", { name: /run-1/ })).toBeVisible();
  expect(screen.getByText("trajectory.preparingSnapshot")).toBeVisible();
  expect(screen.getByRole("progressbar")).toHaveAttribute(
    "aria-valuenow",
    "60"
  );
  expect(screen.queryByText("trajectory.retry")).toBeNull();
  const [initial, first, second] = api.snapshot.mock.calls.slice(1);
  expect(initial[1]).toEqual({ cursor: "next-nodes", snapshot_id: "run-1" });
  for (const [call, cursor] of [
    [first, "first-step"],
    [second, "second-step"],
  ] as const) {
    expect(call[0]).toEqual(initial[0]);
    expect(call[1]).toEqual({ ...initial[1], resume_cursor: cursor });
    expect(call[2]).toBe(initial[2]);
  }
  await act(async () => release());
  await waitFor(() => expect(screen.queryByRole("progressbar")).toBeNull());
  expect(api.conversation).toHaveBeenCalledOnce();
});

it("keeps polling at 99% while the server finishes sorting a fully read snapshot", async () => {
  const complete = api.snapshot.getMockImplementation()!;
  let finish!: () => void;
  for (const cursor of ["sort", "aggregate", "publish"]) {
    api.snapshot.mockResolvedValueOnce({
      ...preparing,
      processed_bytes: preparing.total_bytes,
      resume_cursor: cursor,
    });
  }
  api.snapshot.mockImplementationOnce(async (...args) => {
    await new Promise<void>((resolve) => {
      finish = resolve;
    });
    return complete(...args);
  });
  render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });
  await waitFor(() => expect(api.snapshot).toHaveBeenCalledTimes(4), {
    timeout: 4000,
  });
  expect(screen.getByRole("progressbar")).toHaveAttribute(
    "aria-valuenow",
    "99"
  );
  expect(api.snapshot.mock.calls.at(-1)![1]).toEqual({
    resume_cursor: "publish",
  });
  await act(async () => finish());
  expect(await screen.findByRole("treeitem", { name: /run-1/ })).toBeVisible();
  expect(screen.queryByRole("progressbar")).toBeNull();
});

it("keeps earlier rounds after a hard read limit and retries only on demand", async () => {
  render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });
  await screen.findByRole("treeitem", { name: /run-1/ });
  api.snapshot
    .mockResolvedValueOnce(preparing)
    .mockRejectedValueOnce(
      Object.assign(new Error(), { code: "query_budget_exceeded" })
    );
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.loadMore" })
  );
  expect(
    await screen.findByText("trajectory.errors.query_budget_exceeded")
  ).toBeVisible();
  expect(screen.getByRole("treeitem", { name: /run-1/ })).toBeVisible();
  expect(screen.queryByRole("progressbar")).toBeNull();
  expect(api.snapshot).toHaveBeenCalledTimes(3);
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.retry" })
  );
  expect(await screen.findByRole("treeitem", { name: /run-2/ })).toBeVisible();
  expect(api.snapshot.mock.calls.map(([row]) => row.trajectory_id)).toEqual([
    "run-1",
    "run-2",
    "run-2",
    "run-2",
  ]);
});

it("cancels a preparing snapshot and ignores late progress on close", async () => {
  let release!: () => void;
  api.snapshot.mockResolvedValueOnce(preparing).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        release = () =>
          resolve({ ...preparing, processed_bytes: 75, resume_cursor: "late" });
      })
  );
  const view = render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, {
    wrapper,
  });
  await waitFor(() => expect(api.snapshot).toHaveBeenCalledTimes(2));
  expect(screen.getByRole("progressbar")).toHaveAttribute(
    "aria-valuenow",
    "25"
  );
  view.unmount();
  expect(api.snapshot.mock.calls[1][2]?.aborted).toBe(true);
  await act(async () => release());
  expect(api.snapshot).toHaveBeenCalledTimes(2);
});

it("continues across long replica rebuilds and resets catch-up offsets when total progress advances", async () => {
  for (const processed_bytes of [25, 60]) {
    api.snapshot.mockResolvedValueOnce({ ...preparing, processed_bytes });
    for (let offset = 1; offset <= 16; offset++) {
      api.snapshot.mockResolvedValueOnce({
        ...preparing,
        processed_bytes,
        catchup_id: "replica",
        catchup_bytes: offset,
        resume_cursor: `step-${processed_bytes}-${offset}`,
      });
    }
  }
  render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });
  expect(
    await screen.findByRole("treeitem", { name: /run-1/ }, { timeout: 8000 })
  ).toBeVisible();
  expect(api.snapshot).toHaveBeenCalledTimes(35);
  expect(api.snapshot.mock.calls.at(-1)![1]).toEqual({
    resume_cursor: "step-60-16",
  });
  expect(screen.queryByRole("progressbar")).toBeNull();
});

it.each([
  ["no replica progress", 14],
  ["repeated replica offset", 15],
  ["new rebuild on every read", 22],
  ["invalid replica offsets", 14],
] as const)(
  "stops after twelve stalled continuation steps with %s",
  async (scenario, expected) => {
    api.snapshot.mockResolvedValueOnce(preparing);
    for (let i = 1; i < expected; i++) {
      const extra =
        scenario === "no replica progress"
          ? {}
          : {
              catchup_id:
                scenario === "new rebuild on every read"
                  ? `job-${i}`
                  : "replica",
              catchup_bytes:
                scenario === "invalid replica offsets" ? 25 + i : 1,
            };
      api.snapshot.mockResolvedValueOnce({ ...preparing, ...extra });
    }
    render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });
    expect(
      await screen.findByText(
        "trajectory.errors.snapshot_progress_invalid",
        {},
        { timeout: 8000 }
      )
    ).toBeVisible();
    expect(api.snapshot).toHaveBeenCalledTimes(expected);
    expect(screen.queryByRole("progressbar")).toBeNull();
  }
);

it.each([
  { processed_bytes: 10, resume_cursor: "regressed" },
  { processed_bytes: 120, resume_cursor: "overshot" },
  { processed_bytes: 50, resume_cursor: "" },
  { processed_bytes: 50, resume_cursor: "changed", total_bytes: 101 },
])(
  "stops invalid snapshot progress and supports retry ($resume_cursor)",
  async (invalid) => {
    api.snapshot
      .mockResolvedValueOnce(preparing)
      .mockResolvedValueOnce({ ...preparing, ...invalid });
    render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });
    expect(
      await screen.findByText("trajectory.errors.snapshot_progress_invalid")
    ).toBeVisible();
    expect(api.snapshot).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("progressbar")).toBeNull();
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.retry" })
    );
    expect(
      await screen.findByRole("treeitem", { name: /run-1/ })
    ).toBeVisible();
    expect(api.snapshot.mock.calls[2][1].resume_cursor).toBeUndefined();
  }
);

it("starts with the first round and appends the next without overwriting duplicate node IDs", async () => {
  render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });
  expect(await screen.findByRole("treeitem", { name: /run-1/ })).toBeVisible();
  expect(api.conversation.mock.calls[0][1]).toMatchObject({ limit: 1 });
  expect(api.conversation.mock.calls[0][1]).not.toHaveProperty("query_id");
  expect(api.snapshot.mock.calls[0][0].trajectory_id).toBe("run-1");
  const loadMore = screen.getByRole("button", { name: "trajectory.loadMore" });
  const timeline = screen
    .getByRole("treeitem", { name: /run-1/ })
    .closest(".trajectory-timeline")!;
  expect(timeline.nextElementSibling).toContainElement(loadMore);
  await userEvent.click(loadMore);
  expect(await screen.findByRole("treeitem", { name: /run-2/ })).toBeVisible();
  expect(loadMore).not.toBeInTheDocument();
  expect(api.conversation.mock.calls[1][1]).toMatchObject({
    cursor: "round-2",
    limit: 1,
  });
  expect(api.conversation.mock.calls[1][1]).not.toHaveProperty("query_id");
  expect(screen.getByRole("treeitem", { name: /run-1/ })).toBeVisible();
  await userEvent.click(screen.getByRole("treeitem", { name: /run-1/ }));
  expect(screen.getByRole("heading", { name: "run-1" })).toBeVisible();
  await userEvent.type(
    screen.getByRole("textbox", { name: "trajectory.nodeSearch" }),
    " run-2 "
  );
  expect(
    screen.queryByRole("treeitem", { name: /run-1/ })
  ).not.toBeInTheDocument();
  expect(screen.getByRole("treeitem", { name: /run-2/ })).toBeVisible();
});

it("keeps prior rounds on a transient next-page failure and cancels pending reads on close", async () => {
  api.snapshot.mockRejectedValueOnce(
    Object.assign(new Error(), { code: "query_busy" })
  );
  const view = render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, {
    wrapper,
  });
  expect(await screen.findByText("trajectory.errors.query_busy")).toBeVisible();
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.retry" })
  );
  await screen.findByRole("treeitem", { name: /run-1/ });
  api.snapshot.mockImplementationOnce(() => new Promise(() => {}));
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.loadMore" })
  );
  await waitFor(() => expect(api.snapshot).toHaveBeenCalledTimes(3));
  const signal = api.snapshot.mock.calls.at(-1)![2]!;
  view.unmount();
  expect(signal.aborted).toBe(true);
});

it("keeps a failed round with no captured nodes before a successful retry", async () => {
  api.snapshot.mockResolvedValueOnce({
    snapshot_id: "early-failure",
    conversation_id: record.conversation_id,
    trajectory_id: "run-1",
    root_node_id: null,
    nodes: [],
    context_nodes: [],
    next_cursor: null,
    coverage: { complete: false },
    scope: {
      kind: "execution",
      complete: true,
      aggregates: "execution_subtree",
    },
  });
  render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });
  await userEvent.click(
    await screen.findByRole("button", { name: "trajectory.loadMore" })
  );
  const retry = await screen.findByRole("treeitem", { name: /run-2/ });
  const emptyRound = screen
    .getByText("trajectory.noCapturedNodes")
    .closest("[data-round]");
  expect(emptyRound).toHaveAttribute("data-round", "1");
  expect(emptyRound).toHaveTextContent("trajectory.error");
  expect(
    emptyRound!.compareDocumentPosition(retry) &
      Node.DOCUMENT_POSITION_FOLLOWING
  ).toBeTruthy();
  expect(screen.getAllByRole("treeitem")).toEqual([retry]);
});

it("keeps earlier readable rounds available when the latest execution was cleaned up", async () => {
  render(
    <TrajectoryDrawer
      row={{ ...record, trajectory_id: null, availability: "expired" }}
      onClose={vi.fn()}
    />,
    { wrapper }
  );
  expect(await screen.findByRole("treeitem", { name: /run-1/ })).toBeVisible();
  expect(api.snapshot.mock.calls[0][0].trajectory_id).toBe("run-1");
});

it("refreshes the list from an unarchived conversation", async () => {
  const reset = vi.fn();
  api.conversation.mockResolvedValueOnce(emptyDirectory("unarchived"));
  render(<TrajectoryDrawer row={record} onClose={vi.fn()} onReset={reset} />, {
    wrapper,
  });

  expect(
    await screen.findByText("trajectory.availability.unarchived")
  ).toBeVisible();
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.refreshData" })
  );
  expect(reset).toHaveBeenCalledOnce();
  expect(api.conversation).toHaveBeenCalledOnce();
  expect(api.snapshot).not.toHaveBeenCalled();
});

it("shows an empty node state without marking empty details available", async () => {
  api.conversation.mockResolvedValueOnce(emptyDirectory("available"));
  render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });

  expect(await screen.findByText("trajectory.noNodes")).toBeVisible();
  expect(
    screen.queryByText("trajectory.availability.available")
  ).not.toBeInTheDocument();
});

it("shows a partial capture when the execution snapshot has no nodes", async () => {
  api.conversation.mockResolvedValueOnce({
    ...emptyDirectory("available"),
    executions: [
      {
        trajectory_id: "partial-run",
        round_no: 1,
        turn_no: 1,
        root_agent_id: "7",
        root_agent_version_no: null,
        root_agent_version_name: null,
        business_status: "completed",
        availability: "partial",
        matches_filters: true,
      },
    ],
  });
  api.snapshot.mockResolvedValueOnce({
    snapshot_id: "partial-snapshot",
    conversation_id: record.conversation_id,
    trajectory_id: "partial-run",
    root_node_id: null,
    nodes: [],
    context_nodes: [],
    next_cursor: null,
    coverage: { complete: false },
    scope: {
      kind: "execution",
      complete: true,
      aggregates: "execution_subtree",
    },
  });
  render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });

  expect(
    await screen.findByText("trajectory.availability.partial")
  ).toBeVisible();
  expect(
    screen.queryByText("trajectory.availability.available")
  ).not.toBeInTheDocument();
});

it("keeps pagination visible when an empty first page has more data", async () => {
  api.conversation.mockResolvedValueOnce(
    emptyDirectory("available", "round-2")
  );
  render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });

  const next = await screen.findByRole("button", {
    name: "trajectory.loadMore",
  });
  expect(screen.queryByText("trajectory.noNodes")).not.toBeInTheDocument();
  await userEvent.click(next);
  expect(await screen.findByRole("treeitem", { name: /run-2/ })).toBeVisible();
});

it("drops loaded nodes on a revoked next segment and refreshes the list", async () => {
  const reset = vi.fn();
  render(<TrajectoryDrawer row={record} onClose={vi.fn()} onReset={reset} />, {
    wrapper,
  });
  await screen.findByRole("treeitem", { name: /run-1/ });
  api.snapshot
    .mockResolvedValueOnce(preparing)
    .mockRejectedValueOnce(
      Object.assign(new Error(), { code: "snapshot_reset" })
    );
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.loadMore" })
  );
  expect(
    await screen.findByText("trajectory.errors.snapshot_reset")
  ).toBeVisible();
  expect(screen.queryByRole("treeitem")).not.toBeInTheDocument();
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.retry" })
  );
  expect(reset).toHaveBeenCalledOnce();
});

function mockRoundDirectory(roundCount: number) {
  api.conversation.mockImplementation(async (_row, params) => {
    const index = params.cursor ? Number(params.cursor) : 1;
    return {
      snapshot_id: "fixed-conversation",
      conversation_id: record.conversation_id,
      executions: [
        {
          trajectory_id: `run-${index}`,
          round_no: index,
          turn_no: index,
          root_agent_id: "7",
          root_agent_version_no: 1,
          root_agent_version_name: null,
          business_status: "completed",
          availability: "available",
          matches_filters: true,
        },
      ],
      next_cursor: index < roundCount ? String(index + 1) : null,
      coverage: { complete: true },
      availability: "available",
      active_execution_count: 0,
    };
  });
}

function observeVisibleTimelineEnd() {
  // All four retained short rounds fit. A newly observed sentinel is visible
  // even after a backward page load, just as it would be in a tall browser.
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(
        private notify: (entries: { isIntersecting: boolean }[]) => void
      ) {}
      observe() {
        this.notify([{ isIntersecting: true }]);
      }
      disconnect() {}
    }
  );
}

afterEach(() => vi.unstubAllGlobals());

it("evicts old segment previews and can reload an earlier round from the same snapshot", async () => {
  mockRoundDirectory(5);
  render(
    <TrajectoryDrawer row={{ ...record, round_count: 5 }} onClose={vi.fn()} />,
    { wrapper }
  );
  await screen.findByRole("treeitem", { name: /run-1/ });
  for (let index = 2; index <= 5; index++) {
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.loadMore" })
    );
    await screen.findByRole("treeitem", { name: new RegExp(`run-${index}`) });
  }
  expect(
    screen.queryByRole("treeitem", { name: /run-1/ })
  ).not.toBeInTheDocument();
  observeVisibleTimelineEnd();
  expect(
    screen.queryByRole("button", { name: "trajectory.previousRounds" })
  ).not.toBeInTheDocument();
  const timeline = screen
    .getByRole("tree")
    .closest<HTMLElement>(".trajectory-timeline")!;
  fireEvent.keyDown(timeline, { key: "PageUp" });
  expect(await screen.findByRole("treeitem", { name: /run-1/ })).toBeVisible();
  expect(api.conversation.mock.calls.at(-1)![1].snapshot_id).toBe(
    "fixed-conversation"
  );
  expect(
    screen.queryByRole("treeitem", { name: /run-5/ })
  ).not.toBeInTheDocument();
});

it("fills one window of short rounds and pages only in the user's direction", async () => {
  mockRoundDirectory(8);
  const readSnapshot = api.snapshot.getMockImplementation()!;
  const reads: string[] = [];
  let release!: () => void;
  api.snapshot.mockImplementation(async (...args) => {
    reads.push(args[0].trajectory_id!);
    await new Promise<void>((resolve) => {
      release = resolve;
    });
    return readSnapshot(...args);
  });

  observeVisibleTimelineEnd();
  render(
    <TrajectoryDrawer row={{ ...record, round_count: 8 }} onClose={vi.fn()} />,
    { wrapper }
  );
  const show = async (round: number) => {
    await waitFor(() => expect(reads.at(-1)).toBe(`run-${round}`));
    await act(async () => release());
    return screen.findByRole("treeitem", {
      name: new RegExp(`run-${round}`),
    });
  };
  const first = await show(1);
  const timeline = first.closest<HTMLElement>(".trajectory-timeline")!;
  Object.defineProperties(timeline, {
    clientHeight: { configurable: true, value: 1000 },
    scrollHeight: { configurable: true, value: 1000 },
  });
  await show(2);
  await show(3);
  await show(4);
  const initial = ["run-1", "run-2", "run-3", "run-4"];
  expect(reads).toEqual(initial);

  fireEvent.wheel(timeline, { deltaY: 100 });
  fireEvent.wheel(timeline, { deltaY: 100 });
  await show(5);
  expect(reads).toEqual([...initial, "run-5"]);
  expect(screen.queryByRole("treeitem", { name: /run-1/ })).toBeNull();
  fireEvent.wheel(timeline, { deltaY: -100 });
  await show(1);
  expect(reads).toEqual([...initial, "run-5", "run-1"]);
  expect(screen.queryByRole("treeitem", { name: /run-5/ })).toBeNull();
});

it("keeps surviving virtual rows in place when scrolling the segment window forward and back", async () => {
  mockRoundDirectory(6);
  const readSnapshot = api.snapshot.getMockImplementation()!;
  const childrenPerRound = 16;
  api.snapshot.mockImplementation(async (...args) => {
    const snapshot = await readSnapshot(...args);
    if ("preparing" in snapshot)
      throw new Error("Expected a complete snapshot fixture");
    const root = snapshot.nodes[0];
    const children = Array.from({ length: childrenPerRound }, (_, i) =>
      traceNode({
        id: `child-${i}`,
        name: `${root.name}-call-${i}`,
        kind: "tool",
        parent_id: root.id,
        direct_child_count: 0,
      })
    );
    return { ...snapshot, nodes: [root, ...children] };
  });
  render(
    <TrajectoryDrawer row={{ ...record, round_count: 6 }} onClose={vi.fn()} />,
    { wrapper }
  );
  const timeline = (
    await screen.findByRole("treeitem", { name: /^run-1(?:\s|$)/ })
  ).closest<HTMLElement>(".trajectory-timeline")!;
  const count = timeline.querySelector(".trajectory-tree-filter > span");
  for (let round = 2; round <= 4; round++) {
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.loadMore" })
    );
    await waitFor(() =>
      expect(count).toHaveTextContent(
        `${round * (1 + childrenPerRound)} trajectory.nodes`
      )
    );
  }

  // Each round has a heading, an axis, the root and its children.
  const roundHeight = (3 + childrenPerRound) * 44;
  const panelHeight = 500;
  const contentHeight = 180 + 4 * roundHeight;
  Object.defineProperties(timeline, {
    clientHeight: { configurable: true, value: panelHeight },
    scrollHeight: { configurable: true, value: contentHeight },
  });
  const bottom = contentHeight - panelHeight;
  fireEvent.scroll(timeline, { target: { scrollTop: roundHeight } });
  fireEvent.wheel(timeline, { deltaY: 120 });
  expect(api.snapshot).toHaveBeenCalledTimes(4);

  fireEvent.scroll(timeline, { target: { scrollTop: bottom } });
  await waitFor(() => expect(timeline.scrollTop).toBe(bottom - roundHeight));
  expect(screen.getByRole("treeitem", { name: /run-4-call-15/ })).toBeVisible();
  expect(api.snapshot.mock.calls.at(-1)![0].trajectory_id).toBe("run-5");
  fireEvent.scroll(timeline, { target: { scrollTop: 0 } });
  await waitFor(() => expect(timeline.scrollTop).toBe(roundHeight));
  expect(
    screen.getByRole("treeitem", { name: /^run-2(?:\s|$)/ })
  ).toBeVisible();
  expect(api.snapshot.mock.calls.map(([row]) => row.trajectory_id)).toEqual([
    "run-1",
    "run-2",
    "run-3",
    "run-4",
    "run-5",
    "run-1",
  ]);
});

it("ignores a directory response delivered after the viewer closes", async () => {
  let finish!: (value: Awaited<ReturnType<typeof api.conversation>>) => void;
  api.conversation.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      })
  );
  const view = render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, {
    wrapper,
  });
  await waitFor(() => expect(api.conversation).toHaveBeenCalledOnce());
  const signal = api.conversation.mock.calls[0][2]!;
  view.unmount();
  expect(signal.aborted).toBe(true);
  await act(async () =>
    finish({
      snapshot_id: "late",
      conversation_id: record.conversation_id,
      executions: [],
      next_cursor: null,
      coverage: { complete: true },
      availability: "available",
      active_execution_count: 0,
    })
  );
  expect(api.snapshot).not.toHaveBeenCalled();
});
