// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, describe, expect, it, vi } from "vitest";
import { fetchWithErrorHandling } from "@/services/api";
import { trajectoryService } from "@/services/trajectoryService";
import { record } from "./trajectoryFixtures";

vi.mock("@/services/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/api")>()),
  fetchWithErrorHandling: vi.fn(),
}));
const request = vi.mocked(fetchWithErrorHandling);
beforeEach(() => {
  request.mockReset();
  request.mockResolvedValue(
    new Response(JSON.stringify({ code: 0, data: { items: [] } }))
  );
});

describe("trajectory HTTP adapter", () => {
  it("keeps history filters and opaque cursors out of addresses and caches", async () => {
    const signal = new AbortController().signal;
    const filters = {
      agent_id: "7",
      agent_version_no: 0,
      tool_name: "lookup",
      page_size: 20,
      behavior: "all" as const,
      started_from: "2026-11-01T00:00:00Z",
      started_to: "2026-11-02T00:00:00Z",
      cursor: "private",
    };
    await trajectoryService.searchSteps(filters, signal);
    expect(request).toHaveBeenCalledWith(
      "/api/trajectory/steps/search",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify(filters),
        signal,
        cache: "no-store",
      })
    );
  });

  it("preserves repeated filters and literal punctuation in model names", async () => {
    await trajectoryService.records({
      view: "conversation",
      status: ["success", "cancelled"],
      model: ["a,b", "model + /?"],
    });
    const params = new URL(String(request.mock.calls[0][0]), "http://localhost")
      .searchParams;
    expect(params.getAll("status")).toEqual(["success", "cancelled"]);
    expect(params.getAll("model")).toEqual(["a,b", "model + /?"]);
    request.mockResolvedValueOnce(
      new Response(JSON.stringify({ code: 0, data: { items: [] } }))
    );
    await trajectoryService.records({ status: [], model: [] });
    const cleared = new URL(
      String(request.mock.calls[1][0]),
      "http://localhost"
    ).searchParams;
    expect(cleared.has("status") || cleared.has("model")).toBe(false);
  });

  it("uses tenant-scoped GET and PUT for the cleanup policy with cancellation", async () => {
    const signal = new AbortController().signal;
    await trajectoryService.cleanupSchedule("tenant + ?", signal);
    const url = new URL(String(request.mock.calls[0][0]), "http://localhost");
    expect(url.searchParams.get("tenant_id")).toBe("tenant + ?");
    expect(request.mock.calls[0][1]).toMatchObject({
      signal,
      cache: "no-store",
    });
    request.mockResolvedValueOnce(
      new Response(JSON.stringify({ code: 0, data: {} }))
    );
    await trajectoryService.saveCleanupSchedule(
      "tenant",
      { enabled: false, retention_days: 7 },
      signal
    );
    expect(request.mock.calls[1][1]).toMatchObject({
      method: "PUT",
      signal,
      cache: "no-store",
    });
    expect(JSON.parse(String(request.mock.calls[1][1]?.body))).toEqual({
      tenant_id: "tenant",
      enabled: false,
      retention_days: 7,
    });
  });
  it("preserves decimal IDs and forwards list filters, sorting and pagination", async () => {
    const signal = new AbortController().signal;
    await trajectoryService.records(
      {
        conversation_id: record.conversation_id,
        id_query: "中文 + ?",
        page: 2,
        page_size: 5,
        sort_by: "duration_ms",
        sort_order: "asc",
      },
      signal
    );
    const [url, options] = request.mock.calls[0];
    const parsed = new URL(String(url), "http://localhost");
    expect(Object.fromEntries(parsed.searchParams)).toEqual({
      conversation_id: "9223372036854775806",
      id_query: "中文 + ?",
      page: "2",
      page_size: "5",
      sort_by: "duration_ms",
      sort_order: "asc",
    });
    expect(options).toMatchObject({ signal, cache: "no-store" });
  });
  it("requests the current execution IDs together with the tenant, owner and abort signal", async () => {
    const signal = new AbortController().signal;
    await trajectoryService.roundInputs(record, ["run-1", "run-2"], signal);
    const [url, options] = request.mock.calls[0];
    const parsed = new URL(String(url), "http://localhost");
    expect(parsed.pathname).toContain(record.conversation_id);
    expect(parsed.searchParams.getAll("trajectory_ids")).toEqual([
      "run-1",
      "run-2",
    ]);
    expect(Object.fromEntries(parsed.searchParams)).toMatchObject({
      include: "round_inputs",
      tenant_id: "tenant",
      target_user_id: "owner",
    });
    expect(options).toMatchObject({ signal, cache: "no-store" });
  });
  it("uses the execution directory's own cursor and forwards cancellation", async () => {
    const signal = new AbortController().signal;
    await trajectoryService.conversation(
      record,
      { cursor: "next-round", limit: 1 },
      signal
    );
    const [url, options] = request.mock.calls[0];
    const parsed = new URL(String(url), "http://localhost");
    expect(parsed.pathname).toContain(record.conversation_id);
    expect(parsed.pathname).not.toContain("snapshot");
    expect(Object.fromEntries(parsed.searchParams)).toEqual({
      tenant_id: "tenant",
      target_user_id: "owner",
      cursor: "next-round",
      limit: "1",
    });
    expect(options).toMatchObject({ signal, cache: "no-store" });
  });
  it("binds snapshots to row tenant, owner and execution and keeps cursor separate", async () => {
    await trajectoryService.snapshot(record, {
      cursor: "cursor",
      snapshot_id: "snapshot",
      node_id: "parent",
    });
    const parsed = new URL(
      String(request.mock.calls[0][0]),
      "http://localhost"
    );
    expect(parsed.pathname).toContain(record.conversation_id);
    expect(Object.fromEntries(parsed.searchParams)).toMatchObject({
      tenant_id: "tenant",
      target_user_id: "owner",
      trajectory_id: "execution",
      cursor: "cursor",
      snapshot_id: "snapshot",
      limit: "500",
    });
  });
  it("bounds content reads and URL-encodes the authorized reference", async () => {
    await trajectoryService.content(
      record.conversation_id,
      "signed/+?",
      1048575
    );
    const url = String(request.mock.calls[0][0]);
    expect(url).toContain("signed%2F%2B%3F");
    expect(url).toContain("limit=65536");
    expect(url).toContain("offset=1048575");
  });
  it("only posts days and cursor, never list tenant or path", async () => {
    await trajectoryService.cleanup(30, "cursor");
    expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({
      before_days: 30,
      cursor: "cursor",
    });
    expect(request.mock.calls[0][1]?.method).toBe("POST");
  });
  it("preserves business errors for the common error panel", async () => {
    const error = Object.assign(new Error(), { code: "snapshot_reset" });
    request.mockRejectedValue(error);
    await expect(trajectoryService.records({})).rejects.toBe(error);
  });
});

it("serializes global schedule scope and an explicit manual cleanup tenant", async () => {
  request.mockImplementation(
    async () => new Response(JSON.stringify({ code: 0, data: {} }))
  );
  await trajectoryService.cleanupSchedule(undefined, undefined, true);
  const url = new URL(String(request.mock.calls[0][0]), "http://localhost");
  expect(url.searchParams.get("all_tenants")).toBe("true");
  expect(url.searchParams.has("tenant_id")).toBe(false);
  await trajectoryService.saveCleanupSchedule(
    undefined,
    { enabled: true, retention_days: 7 },
    undefined,
    true
  );
  expect(JSON.parse(String(request.mock.calls[1][1]?.body))).toEqual({
    all_tenants: true,
    enabled: true,
    retention_days: 7,
  });
  await trajectoryService.cleanup(7, "next", undefined, "other");
  expect(JSON.parse(String(request.mock.calls[2][1]?.body))).toEqual({
    before_days: 7,
    cursor: "next",
    tenant_id: "other",
  });
});

it("uploads saved ZIPs and uses private, cancellable list and detail requests", async () => {
  request.mockImplementation(
    async () => new Response(JSON.stringify({ code: 0, data: {} }))
  );
  const signal = new AbortController().signal;
  const file = new File(["original"], "trace.zip");
  await trajectoryService.saveImport(file, signal);
  const [url, options] = request.mock.calls[0];
  expect(String(url)).toMatch(/\/trajectory\/imports$/);
  expect(options).toMatchObject({ method: "POST", signal, cache: "no-store" });
  expect((options?.body as FormData).get("file")).toBe(file);
  await trajectoryService.savedImports(2, 20, signal);
  const query = new URL(String(request.mock.calls[1][0]), "http://localhost");
  expect(Object.fromEntries(query.searchParams)).toEqual({
    page: "2",
    page_size: "20",
  });
  expect(query.searchParams.has("tenant_id")).toBe(false);
  await trajectoryService.savedImport("signed/+?", signal);
  expect(String(request.mock.calls[2][0])).toContain("signed%2F%2B%3F");
  await trajectoryService.deleteImport("one", signal);
  expect(request.mock.calls[3][1]).toMatchObject({
    method: "DELETE",
    signal,
    cache: "no-store",
  });
  await trajectoryService.savedImports(3, 50, signal, {
    sort_by: "filename",
    sort_order: "asc",
  });
  const sorted = new URL(String(request.mock.calls[4][0]), "http://localhost");
  expect(Object.fromEntries(sorted.searchParams)).toEqual({
    page: "3",
    page_size: "50",
    sort_by: "filename",
    sort_order: "asc",
  });
});

it("keeps reply filters distinct from latest status and preserves false and zero", async () => {
  await trajectoryService.records({
    view: "conversation",
    include_replies: true,
    agent_id: "42",
    agent_version_no: 0,
    opinion: "none",
    has_comment: false,
    reply_status: "error",
    status: ["success", "cancelled"],
  });
  const params = new URL(String(request.mock.calls[0][0]), "http://localhost")
    .searchParams;
  expect(params.getAll("status")).toEqual(["success", "cancelled"]);
  expect(Object.fromEntries(params)).toMatchObject({
    reply_status: "error",
    agent_version_no: "0",
    has_comment: "false",
    opinion: "none",
  });
});
