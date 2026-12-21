// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, expect, it, vi } from "vitest";
import { queryClient } from "@/lib/queryClient";
import {
  patchConversationModelPreferences,
  patchConversationModelSelection,
  updateModelOutlet,
} from "@/services/modelProfileService";

const transport = vi.hoisted(() => vi.fn());
vi.mock("@/lib/auth", () => ({ getAuthHeaders: () => ({}) }));
vi.mock("@/services/api", () => ({
  API_ENDPOINTS: {
    model: { outlet: (id: number) => `/model/outlets/${id}` },
    conversation: {
      modelSelection: () => "/selection",
      modelPreferences: () => "/parameters",
    },
  },
  fetchWithErrorHandling: transport,
}));
beforeEach(() => {
  transport.mockReset();
  transport.mockResolvedValue({
    json: async () => ({ data: { model_id: 12 } }),
  });
});

it("notifies other tabs only after a successful selection or parameter save", async () => {
  const postMessage = vi.fn();
  vi.stubGlobal("BroadcastChannel", class { postMessage = postMessage; });
  queryClient.setQueryData(["currentUserInfo"], { user: { tenantId: "t", id: "u" } });
  try {
    transport.mockRejectedValueOnce(new Error("save failed"));
    await expect(patchConversationModelSelection(321, 1)).rejects.toThrow("save failed");
    expect(postMessage).not.toHaveBeenCalled();
    await patchConversationModelSelection(321, 1);
    await patchConversationModelPreferences(321, 1, {
      parameter_values: { temperature: 0 },
      delete_parameters: [],
    });
    const scope = JSON.stringify(["t", "u", 321]);
    expect(postMessage.mock.calls).toEqual([[scope], [scope]]);
  } finally {
    queryClient.clear();
    vi.unstubAllGlobals();
  }
});

it("AC-FIX-03 retries a saved draft without sending immutable provider identity in connection PATCH", async () => {
  const connection = {
    provider_id: "__custom__",
    base_url: "https://models.example/v1",
    ssl_verify: false,
    timeout_seconds: 7,
    concurrency_limit: 2,
  };
  await updateModelOutlet(12, {
    expected_revision: 3,
    connection,
    api_key: null,
    http_headers: { "x-gateway": null },
    extra_api_parameters: [{ path: "/vendor/thinking", value: false }],
  });
  const [url, options] = transport.mock.calls[0];
  expect(url).toBe("/model/outlets/12");
  expect(options.method).toBe("PATCH");
  expect(JSON.parse(options.body)).toEqual({
    expected_revision: 3,
    connection: {
      base_url: connection.base_url,
      ssl_verify: false,
      timeout_seconds: 7,
      concurrency_limit: 2,
    },
    api_key: null,
    http_headers: { "x-gateway": null },
    extra_api_parameters: [{ path: "/vendor/thinking", value: false }],
  });
  expect(connection.provider_id).toBe("__custom__");
});

it("preserves parameter-only PATCH without inventing connection changes", async () => {
  await updateModelOutlet(12, {
    expected_revision: 4,
    parameter_values: { temperature: 0, top_p: 1 },
  });
  expect(JSON.parse(transport.mock.calls[0][1].body)).toEqual({
    expected_revision: 4,
    parameter_values: { temperature: 0, top_p: 1 },
  });
});
