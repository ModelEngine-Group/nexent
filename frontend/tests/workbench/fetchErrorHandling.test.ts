// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ApiError, fetchWithErrorHandling } from "@/services/api";

const originalFetch = global.fetch;

beforeEach(() => {
  global.fetch = vi.fn();
});

afterEach(() => {
  global.fetch = originalFetch;
  vi.clearAllMocks();
});

function mockFetchOnce(status: number, body: string) {
  vi.mocked(global.fetch).mockResolvedValueOnce(
    new Response(body, { status }) as Response
  );
}

async function expectApiError(): Promise<ApiError> {
  const error = await fetchWithErrorHandling("/api/tag-libraries/test").then(
    () => {
      throw new Error("expected the request to reject");
    },
    (rejected: unknown) => rejected
  );
  expect(error).toBeInstanceOf(ApiError);
  return error as ApiError;
}

it("unwraps the inner message of wrapped conflict bodies", async () => {
  mockFetchOnce(
    409,
    JSON.stringify({
      message: {
        message:
          "Cannot delete a tag definition with values or active assignments",
        details: { definition_id: 11, active_value_count: 1 },
      },
    })
  );
  const error = await expectApiError();
  expect(error.message).toBe(
    "Cannot delete a tag definition with values or active assignments"
  );
  expect(error.payload).toEqual({
    message: {
      message:
        "Cannot delete a tag definition with values or active assignments",
      details: { definition_id: 11, active_value_count: 1 },
    },
  });
});

it("keeps a plain wrapped message body readable", async () => {
  mockFetchOnce(409, JSON.stringify({ message: { message: "Conflict" } }));
  const error = await expectApiError();
  expect(error.message).toBe("Conflict");
});

it("keeps top-level string messages unchanged", async () => {
  mockFetchOnce(404, JSON.stringify({ message: "Tag definition not found" }));
  const error = await expectApiError();
  expect(error.message).toBe("Tag definition not found");
});

it("still prefers a string detail over other fields", async () => {
  mockFetchOnce(400, JSON.stringify({ detail: "Validation failed" }));
  const error = await expectApiError();
  expect(error.message).toBe("Validation failed");
});
