// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { afterEach, expect, it, vi } from "vitest";

import { ApiError } from "@/services/api";
import { conversationService } from "@/services/conversationService";

vi.mock("@/lib/auth", () => ({
  getAuthHeaders: () => ({ Authorization: "Bearer fixture" }),
  fetchWithAuth: (...args: Parameters<typeof fetch>) =>
    globalThis.fetch(...args),
}));

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubDeleteResponse(status: number, body: unknown) {
  const request = vi.fn().mockResolvedValue(
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    })
  );
  vi.stubGlobal("fetch", request);
  return request;
}

async function deleteError(): Promise<ApiError> {
  const error = await conversationService.delete(42).then(
    () => {
      throw new Error("expected deletion to fail");
    },
    (rejected: unknown) => rejected
  );
  expect(error).toBeInstanceOf(ApiError);
  return error as ApiError;
}

it("preserves the shared NOT_FOUND code and message from the delete endpoint", async () => {
  const request = stubDeleteResponse(404, {
    code: "NOT_FOUND",
    message: "Resource not found",
    status: 404,
    requestId: "req-delete-missing",
  });

  const error = await deleteError();

  expect(error).toMatchObject({
    code: "NOT_FOUND",
    message: "Resource not found",
    payload: {
      code: "NOT_FOUND",
      message: "Resource not found",
      status: 404,
      requestId: "req-delete-missing",
    },
  });
  expect(request).toHaveBeenCalledOnce();
  const [url, options] = request.mock.calls[0];
  expect(String(url)).toContain("/api/conversation/42");
  expect(options).toMatchObject({ method: "DELETE" });
  expect(new Headers(options.headers).get("Authorization")).toBe(
    "Bearer fixture"
  );
});

it("uses the HTTP status when an error response has no business code", async () => {
  stubDeleteResponse(404, { message: "Conversation not found" });

  const error = await deleteError();

  expect(error.code).toBe(404);
  expect(error.message).toBe("Conversation not found");
});

it("returns true for the existing success envelope", async () => {
  stubDeleteResponse(200, { code: 0, message: "success", data: true });

  await expect(conversationService.delete(42)).resolves.toBe(true);
});
