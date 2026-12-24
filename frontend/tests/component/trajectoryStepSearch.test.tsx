// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { useStepSearch } from "@/hooks/trajectory/useStepSearch";
import { trajectoryService } from "@/services/trajectoryService";
import type { StepSearchPage, StepSearchHit } from "@/types/trajectory";

vi.mock("@/services/trajectoryService", () => ({
  trajectoryService: { searchSteps: vi.fn() },
}));

const fetchPage = vi.mocked(trajectoryService.searchSteps);
const source = {
  conversation_id: 21,
  assistant_message_id: 90,
  reply_revision: 3,
  feedback_revision: 1,
};
const target = { agent_id: "9", agent_version_no: 0, tool_name: "lookup" };
const first = {
  conversation_id: 21,
  trajectory_id: "one",
  turn_no: 1,
  status: "success",
  agent_id: "7",
  agent_version_no: 5,
  started_at: null,
  last_hit: "2026-11-01T00:00:00Z",
  capture_status: "ready",
  execution_status: "completed",
  opinion_flag: "N",
  reply_source: source,
  reply_execution_count: 2,
  steps: [],
} satisfies StepSearchHit;
const second = { ...first, trajectory_id: "two", turn_no: 2 };
const page: StepSearchPage = {
  execution_count: 2,
  step_count: 3,
  dispatch_count: 3,
  reply_count: 1,
  unlinked_execution_count: 0,
  items: [first],
  snapshot_id: "rev",
  next_cursor: "next",
  coverage: "complete",
};

beforeEach(() => {
  fetchPage.mockReset().mockResolvedValue(page);
});

it("keeps selection across pages, confirms the snapshot, and sends only references", async () => {
  const { result } = renderHook(() => useStepSearch(target));
  await waitFor(() => expect(result.current.page).toEqual(page));
  expect(fetchPage.mock.calls[0][0]).toMatchObject(target);
  act(() => result.current.toggle(first));
  expect(result.current.sources).toEqual([
    { conversation_id: 21, trajectory_id: "one" },
  ]);
  fetchPage.mockResolvedValueOnce({
    ...page,
    items: [second],
    next_cursor: null,
  });
  await act(() => result.current.next());
  expect(fetchPage.mock.calls[1][0].cursor).toBe("next");
  act(() => result.current.toggle(second));
  expect(result.current.sources).toEqual([source]);
  await act(() => result.current.previous());
  expect(fetchPage.mock.calls[2][0].snapshot_id).toBe("rev");
  act(() => result.current.toggle(first));
  const confirm = vi.fn();
  await act(() => result.current.confirm(confirm));
  expect(confirm).toHaveBeenCalledWith([
    { conversation_id: 21, trajectory_id: "two" },
  ]);
  expect(fetchPage.mock.calls.at(-1)?.[0].snapshot_id).toBe("rev");
});

it("discards verification and all selections after a revision conflict or changed filters", async () => {
  const { result } = renderHook(() => useStepSearch(target));
  await waitFor(() => expect(result.current.page).toBeDefined());
  act(() => {
    result.current.toggle(first);
    result.current.review(source, {
      outcome: "failed",
      reason: "private note",
    });
  });
  expect(result.current.reviews.size).toBe(1);
  const confirm = vi.fn();
  fetchPage.mockRejectedValueOnce({ code: "snapshot_reset" });
  await act(() => result.current.confirm(confirm));
  expect(confirm).not.toHaveBeenCalled();
  expect(result.current.reviews.size).toBe(0);
  expect(result.current.sources).toEqual([]);
  expect(result.current.page).toBeUndefined();
  expect(result.current.stale).toBe(true);
  expect(JSON.stringify(fetchPage.mock.calls)).not.toContain("private note");
  await act(() =>
    result.current.apply({ ...result.current.filters, behavior: "repeated" })
  );
  expect(result.current.stale).toBe(false);
  expect(fetchPage.mock.calls.at(-1)?.[0]).not.toHaveProperty("snapshot_id");
});

it("distinguishes a pending index from no matches and ignores a late older response", async () => {
  let finish!: (data: StepSearchPage) => void;
  fetchPage.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      })
  );
  const { result } = renderHook(() => useStepSearch(target));
  const partial = {
    ...page,
    items: [],
    execution_count: 0,
    coverage: "partial" as const,
  };
  fetchPage.mockResolvedValueOnce(partial);
  await act(() =>
    result.current.apply({ ...result.current.filters, behavior: "failed" })
  );
  await act(async () => finish(page));
  expect(result.current.page).toEqual(partial);
  expect(result.current.sources).toEqual([]);
});
