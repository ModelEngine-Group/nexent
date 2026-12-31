// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, expect, test, vi } from "vitest";
import {
  getSandboxNetworkAllowlist,
  saveSandboxNetworkAllowlist,
  listSystemConfigurations,
  saveSystemConfigurations,
} from "@/services/systemConfigurationService";
const request = vi.hoisted(() => vi.fn());
vi.mock("@/lib/auth", () => ({
  getAuthHeaders: () => ({ Authorization: "mock" }),
}));
vi.mock("@/services/api", () => ({
  API_ENDPOINTS: {
    sandboxNetworkAllowlist: "/rules",
    systemConfigurations: "/config",
  },
  fetchWithErrorHandling: request,
}));
beforeEach(() => {
  request.mockResolvedValue({ json: async () => ({ total: 17 }) });
});
test("propagates page, size and cancellation and submits a single versioned operation", async () => {
  const signal = new AbortController().signal;
  expect(await getSandboxNetworkAllowlist(2, 10, signal)).toEqual({
    total: 17,
  });
  expect(request).toHaveBeenCalledWith("/rules?page=2&page_size=10", {
    headers: { Authorization: "mock" },
    signal,
  });
  const op = { action: "delete" as const, index: 11, expected_version: 9 };
  expect(await saveSandboxNetworkAllowlist(op)).toEqual({ total: 17 });
  expect(request).toHaveBeenLastCalledWith(
    "/rules",
    expect.objectContaining({ method: "PUT", body: JSON.stringify(op) })
  );
});
test("keeps ordinary parameter reads and writes independent", async () => {
  await listSystemConfigurations();
  await saveSystemConfigurations({ X: 1 });
  expect(request).toHaveBeenNthCalledWith(
    1,
    "/config",
    expect.objectContaining({ headers: { Authorization: "mock" } })
  );
  expect(request).toHaveBeenLastCalledWith(
    "/config",
    expect.objectContaining({ method: "PATCH", body: '{"changes":{"X":1}}' })
  );
});
