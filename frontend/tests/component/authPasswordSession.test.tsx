// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, expect, test, vi } from "vitest";
import { fetchWithAuth } from "@/lib/auth";
import { authService } from "@/services/authService";
import {
  getSessionScope,
  removeSessionFromStorage,
  saveSessionToStorage,
} from "@/lib/session";
import { ErrorCode } from "@/const/errorCode";

const state = vi.hoisted(() => ({ scope: "a".repeat(32) }));

vi.mock("@/lib/auth", () => ({
  fetchWithAuth: vi.fn(),
  generateAvatarUrl: vi.fn(),
}));
vi.mock("@/services/api", () => ({
  API_ENDPOINTS: {
    user: {
      revoke: "/api/user/revoke",
      updatePassword: "/api/user/password",
    },
  },
}));
vi.mock("@/services/sessionService", () => ({
  sessionService: {},
  withLocalSessionLock: (callback: () => Promise<unknown>) => callback(),
}));
vi.mock("@/lib/session", () => ({
  removeSessionFromStorage: vi.fn(),
  getSessionScope: vi.fn(() => state.scope),
  getSessionFromStorage: vi.fn(),
  saveSessionToStorage: vi.fn(),
  saveUserToStorage: vi.fn(),
  removeUserFromStorage: vi.fn(),
  checkSessionValid: vi.fn(() => true),
}));
vi.mock("@/lib/authFlow", () => ({
  authFlowState: {
    beginExplicitLogout: vi.fn(),
    endExplicitLogout: vi.fn(),
  },
}));
vi.mock("@/lib/logger", () => ({
  default: { error: vi.fn(), warn: vi.fn(), info: vi.fn() },
}));
vi.mock("@/const/errorMessageI18n", () => ({
  getI18nErrorMessage: (code: string) => `i18n:${code}`,
}));

beforeEach(() => {
  state.scope = "a".repeat(32);
  vi.mocked(fetchWithAuth).mockReset();
  vi.mocked(removeSessionFromStorage).mockReset();
  vi.mocked(saveSessionToStorage).mockReset();
  vi.mocked(getSessionScope).mockImplementation(() => state.scope);
});

test("updatePassword persists the replacement session returned by the backend", async () => {
  vi.mocked(fetchWithAuth).mockResolvedValue(
    new Response(
      JSON.stringify({
        message: "Password updated successfully",
        data: {
          session: { expires_at: 1900000000, expires_in_seconds: 3600 },
        },
      })
    )
  );

  const result = await authService.updatePassword("OldPass123", "NewPass456");

  expect(result.error).toBeNull();
  expect(result.session).toEqual({ expires_at: 1900000000 });
  expect(saveSessionToStorage).toHaveBeenCalledWith({ expires_at: 1900000000 });
  expect(fetchWithAuth).toHaveBeenCalledWith(
    "/api/user/password",
    expect.objectContaining({
      method: "PUT",
      body: JSON.stringify({
        old_password: "OldPass123",
        new_password: "NewPass456",
      }),
    })
  );
});

test("updatePassword stays compatible with a response that carries no session", async () => {
  vi.mocked(fetchWithAuth).mockResolvedValue(
    new Response(JSON.stringify({ message: "Password updated successfully" }))
  );

  const result = await authService.updatePassword("OldPass123", "NewPass456");

  expect(result.error).toBeNull();
  expect(result.session).toBeUndefined();
  expect(saveSessionToStorage).not.toHaveBeenCalled();
});

test("updatePassword keeps the invalid-credentials error branch", async () => {
  vi.mocked(fetchWithAuth).mockRejectedValue(
    Object.assign(new Error("Invalid old password"), {
      code: ErrorCode.INVALID_CREDENTIALS,
    })
  );

  const result = await authService.updatePassword("WrongPass123", "NewPass456");

  expect(result.errorCode).toBe(ErrorCode.INVALID_CREDENTIALS);
  expect(result.error).toBe("Invalid old password");
  expect(saveSessionToStorage).not.toHaveBeenCalled();
});

test("revoke clears the local session only after a confirmed deletion", async () => {
  vi.mocked(fetchWithAuth).mockResolvedValue(new Response(null, { status: 200 }));

  const result = await authService.revoke();

  expect(result.error).toBeNull();
  expect(fetchWithAuth).toHaveBeenCalledWith("/api/user/revoke", {
    method: "POST",
  });
  expect(removeSessionFromStorage).toHaveBeenCalledTimes(1);
});

test("revoke surfaces a 401 instead of reporting success and keeps the session", async () => {
  // fetchWithAuth routes 401 through the unified session-expiry flow and
  // rejects; revoke must propagate that failure to its caller.
  vi.mocked(fetchWithAuth).mockRejectedValue(
    Object.assign(new Error("Unauthorized"), { code: 401 })
  );

  const result = await authService.revoke();

  expect(result.error).not.toBeNull();
  expect(result.error?.code).toBe(401);
  expect(removeSessionFromStorage).not.toHaveBeenCalled();
});

test("revoke surfaces a network failure and keeps the session", async () => {
  vi.mocked(fetchWithAuth).mockRejectedValue(new Error("Failed to fetch"));

  const result = await authService.revoke();

  expect(result.error).not.toBeNull();
  expect(result.error?.message).toBe("Failed to fetch");
  expect(removeSessionFromStorage).not.toHaveBeenCalled();
});

test("revoke skips the request and the cleanup when another login took over", async () => {
  vi.mocked(getSessionScope)
    .mockImplementationOnce(() => "a".repeat(32))
    .mockImplementation(() => "b".repeat(32));

  const result = await authService.revoke();

  expect(result.error).toBeNull();
  expect(fetchWithAuth).not.toHaveBeenCalled();
  expect(removeSessionFromStorage).not.toHaveBeenCalled();
});