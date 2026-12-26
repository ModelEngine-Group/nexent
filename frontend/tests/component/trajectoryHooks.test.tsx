// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ReactNode } from "react";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { trajectoryService } from "@/services/trajectoryService";
import { useTrajectoryRecords } from "@/hooks/trajectory/useTrajectoryRecords";
import { useTrajectoryCleanup } from "@/hooks/trajectory/useTrajectoryCleanup";
import type {
  CleanupResult,
  RecordsPage,
  RecordsRequest,
} from "@/types/trajectory";
import { record, recordsPage } from "./trajectoryFixtures";

vi.mock("@/services/trajectoryService", () => ({
  trajectoryService: { records: vi.fn(), cleanup: vi.fn() },
}));
const api = vi.mocked(trajectoryService);
function wrapper({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      {children}
    </QueryClientProvider>
  );
}
const batch = (overrides: Partial<CleanupResult> = {}): CleanupResult => ({
  cutoff_at: "fixed",
  scanned_runs: 2,
  deleted_runs: 1,
  deleted_bytes: 100,
  skipped_active: 0,
  pending_runs: 0,
  failed_runs: 0,
  next_cursor: null,
  done: true,
  ...overrides,
});
beforeEach(() => {
  vi.clearAllMocks();
  api.records.mockResolvedValue(recordsPage());
});

describe("trajectory record queries", () => {
  const oversized = Object.assign(new Error(), {
    code: "record_page_budget_exceeded",
  });
  function subpage(params: RecordsRequest, total = 42): RecordsPage {
    const { page = 1, page_size = 10 } = params;
    const offset = (page - 1) * page_size;
    return {
      ...recordsPage(),
      page,
      page_size,
      total,
      items: Array.from(
        { length: Math.min(page_size, Math.max(0, total - offset)) },
        (_, i) => ({ ...record, conversation_id: String(offset + i) })
      ),
    };
  }
  it.each([
    [2, 5, 42],
    [3, 10, 27],
    [2, 20, 40],
  ])(
    "reassembles oversized page %i of size %i in order with total %i",
    async (page, page_size, total) => {
      const params: RecordsRequest = {
        page,
        page_size,
        view: "conversation",
        sort_by: "duration_ms",
        sort_order: "asc",
        tenant_id: "tenant",
        model: ["a", "b"],
      };
      const accepted: number[] = [];
      api.records.mockImplementation(async (query) => {
        if (query.page_size! > 2) throw oversized;
        const result = subpage(query, total);
        accepted.push(
          ...result.items.map((item) => Number(item.conversation_id))
        );
        return result;
      });
      const hook = renderHook(() => useTrajectoryRecords("actor", params), {
        wrapper,
      });
      await waitFor(() => expect(hook.result.current.isSuccess).toBe(true));
      const expected = subpage(params, total);
      expect(hook.result.current.data).toEqual(expected);
      expect(accepted).toEqual(
        expected.items.map((item) => Number(item.conversation_id))
      );
      for (const [query, signal] of api.records.mock.calls) {
        expect(query).toMatchObject({
          ...params,
          page: expect.any(Number),
          page_size: expect.any(Number),
        });
        expect(Number.isInteger(query.page)).toBe(true);
        expect(signal).toBe(api.records.mock.calls[0][1]);
      }
    }
  );
  it("reports split progress and cancels before starting more reads", async () => {
    const params: RecordsRequest = {
      page: 2,
      page_size: 12,
      view: "conversation",
    };
    let finish!: () => void;
    api.records
      .mockRejectedValueOnce(oversized)
      .mockRejectedValueOnce(oversized)
      .mockImplementationOnce(async (part) => subpage(part))
      .mockImplementationOnce(
        (part) =>
          new Promise((resolve) => {
            finish = () => resolve(subpage(part));
          })
      );
    const hook = renderHook(() => useTrajectoryRecords("actor", params), {
      wrapper,
    });
    await waitFor(() =>
      expect(hook.result.current.progress).toEqual({ loaded: 3, total: 12 })
    );
    hook.unmount();
    expect(api.records.mock.calls[3][1]?.aborted).toBe(true);
    await act(async () => finish());
    expect(api.records).toHaveBeenCalledTimes(4);
  });
  it.each(["duplicate", "count", "membership", "revision", "missing"])(
    "rejects a changed page rather than mixing results (%s)",
    async (change) => {
      const params: RecordsRequest = {
        page: 1,
        page_size: 10,
        view: "conversation",
      };
      api.records
        .mockRejectedValueOnce(oversized)
        .mockImplementationOnce(async (part) => subpage(part))
        .mockImplementationOnce(async (part) => {
          const result = subpage(part);
          if (change === "duplicate") result.items[0].conversation_id = "4";
          if (change === "count") result.total++;
          if (change === "membership") result.summary.scope_id = "other";
          if (change === "revision") result.summary.source_revision = 5;
          if (change === "missing") result.items.pop();
          return result;
        });
      const hook = renderHook(() => useTrajectoryRecords("actor", params), {
        wrapper,
      });
      await waitFor(() => expect(hook.result.current.isError).toBe(true));
      expect(hook.result.current.error).toMatchObject({
        code: "snapshot_reset",
      });
      expect(hook.result.current.data).toBeUndefined();
    }
  );
  it("never requests a split page beyond the server page limit", async () => {
    api.records.mockRejectedValue(oversized);
    const hook = renderHook(
      () => useTrajectoryRecords("actor", { page: 1_000_000, page_size: 10 }),
      { wrapper }
    );
    await waitFor(() => expect(hook.result.current.isError).toBe(true));
    expect(hook.result.current.error).toMatchObject({
      code: "record_page_budget_exceeded",
    });
    expect(api.records).toHaveBeenCalledOnce();
  });
  it("stops splitting at a single oversized row and propagates unrelated errors", async () => {
    api.records.mockRejectedValue(oversized);
    const hook = renderHook(
      () => useTrajectoryRecords("actor", { page: 1, page_size: 2 }),
      { wrapper }
    );
    await waitFor(() => expect(hook.result.current.isError).toBe(true));
    expect(hook.result.current.error).toMatchObject({
      code: "record_too_large",
    });
    expect(api.records.mock.calls.map(([p]) => p.page_size)).toEqual([2, 1]);
    const denied = Object.assign(new Error(), {
      code: "administrator_required",
    });
    api.records.mockRejectedValue(denied);
    act(() => hook.result.current.refresh());
    await waitFor(() => expect(hook.result.current.error).toBe(denied));
    expect(api.records).toHaveBeenCalledTimes(3);
  });
  it("requests records with the current page, sorting and filters on each change or refresh", async () => {
    const first: RecordsRequest = { page: 1, tenant_id: "t" };
    const next: RecordsRequest = {
      ...first,
      page: 2,
      page_size: 5,
      sort_by: "duration_ms",
      sort_order: "asc",
    };
    const filtered: RecordsRequest = { ...next, page: 1, tenant_id: "other" };
    const hook = renderHook(
      ({ params }: { params: RecordsRequest }) =>
        useTrajectoryRecords("actor", params),
      {
        initialProps: { params: first },
        wrapper,
      }
    );
    await waitFor(() => expect(hook.result.current.isSuccess).toBe(true));
    api.records.mockResolvedValueOnce({ ...recordsPage(), page: 2 });
    hook.rerender({ params: next });
    await waitFor(() => expect(hook.result.current.data?.page).toBe(2));
    expect(api.records.mock.calls[1][0]).toStrictEqual(next);
    api.records.mockResolvedValueOnce({ ...recordsPage(), total: 43 });
    hook.rerender({ params: first });
    await waitFor(() => expect(hook.result.current.data?.total).toBe(43));
    expect(api.records.mock.calls[2][0]).toStrictEqual(first);
    hook.rerender({ params: filtered });
    await waitFor(() => expect(api.records).toHaveBeenCalledTimes(4));
    expect(api.records.mock.calls[3][0]).toStrictEqual(filtered);
    act(() => hook.result.current.refresh());
    await waitFor(() => expect(api.records).toHaveBeenCalledTimes(5));
    expect(api.records.mock.calls[4][0]).toStrictEqual(filtered);
  });
  it("aborts stale requests and never displays their late result", async () => {
    let finish!: (page: RecordsPage) => void;
    api.records.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        })
    );
    const hook = renderHook(
      ({ tenant }) => useTrajectoryRecords("actor", { tenant_id: tenant }),
      { initialProps: { tenant: "old" }, wrapper }
    );
    await waitFor(() => expect(api.records).toHaveBeenCalledTimes(1));
    const oldSignal = api.records.mock.calls[0][1]!;
    hook.rerender({ tenant: "new" });
    await waitFor(() => expect(hook.result.current.isSuccess).toBe(true));
    expect(oldSignal.aborted).toBe(true);
    await act(async () => finish({ ...recordsPage(), total: 99 }));
    expect(hook.result.current.data?.total).toBe(recordsPage().total);
  });
  it("does not refresh on window focus", async () => {
    const hook = renderHook(() => useTrajectoryRecords("actor", {}), {
      wrapper,
    });
    await waitFor(() => expect(hook.result.current.isSuccess).toBe(true));
    act(() => window.dispatchEvent(new Event("focus")));
    expect(api.records).toHaveBeenCalledTimes(1);
  });
});

describe("trajectory cleanup batches", () => {
  it("clears resolved pending counts after continuation finishes", async () => {
    api.cleanup
      .mockResolvedValueOnce(
        batch({
          done: false,
          next_cursor: "next",
          pending_runs: 1,
          failed_runs: 1,
        })
      )
      .mockResolvedValueOnce(batch());
    const complete = vi.fn();
    const hook = renderHook(() => useTrajectoryCleanup(complete));
    await act(async () => hook.result.current.start(7));
    expect(hook.result.current.result).toMatchObject({
      deleted_runs: 2,
      pending_runs: 0,
      failed_runs: 0,
    });
    expect(complete).toHaveBeenCalledOnce();
  });
  it("requires an explicit start, follows cursor, and totals real batch results", async () => {
    api.cleanup
      .mockResolvedValueOnce(batch({ done: false, next_cursor: "next" }))
      .mockResolvedValueOnce(batch({ pending_runs: 1 }));
    const complete = vi.fn();
    const hook = renderHook(() => useTrajectoryCleanup(complete));
    expect(api.cleanup).not.toHaveBeenCalled();
    await act(async () => hook.result.current.start(7));
    expect(api.cleanup.mock.calls[1][1]).toBe("next");
    expect(hook.result.current.result).toMatchObject({
      deleted_runs: 2,
      deleted_bytes: 200,
      pending_runs: 1,
    });
    expect(complete).toHaveBeenCalledOnce();
  });
  it("releases requests on unmount and ignores late batch responses", async () => {
    let finish!: (value: CleanupResult) => void;
    api.cleanup.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        })
    );
    const complete = vi.fn();
    const hook = renderHook(() => useTrajectoryCleanup(complete));
    act(() => {
      void hook.result.current.start(7);
    });
    hook.unmount();
    expect(api.cleanup.mock.calls[0][2]?.aborted).toBe(true);
    await act(async () => finish(batch({ done: false, next_cursor: "next" })));
    expect(api.cleanup).toHaveBeenCalledOnce();
    expect(complete).not.toHaveBeenCalled();
    expect(hook.result.current.result).toBeNull();
  });
  it("retains the failed cursor for retry without recounting completed batches", async () => {
    api.cleanup
      .mockResolvedValueOnce(batch({ done: false, next_cursor: "next" }))
      .mockRejectedValueOnce(new Error("busy"))
      .mockResolvedValueOnce(batch());
    const hook = renderHook(() => useTrajectoryCleanup(vi.fn()));
    await act(async () => hook.result.current.start(7));
    expect(hook.result.current.error).toBeTruthy();
    await act(async () => hook.result.current.start(7, true));
    expect(api.cleanup.mock.calls[2][1]).toBe("next");
    expect(hook.result.current.result?.deleted_runs).toBe(2);
  });
});
