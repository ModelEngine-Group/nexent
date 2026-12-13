// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import UserProfileComp from "@/app/users/components/UserProfileComp";

const state = vi.hoisted(() => ({
  revoke: vi.fn(),
  logout: vi.fn(),
  message: { success: vi.fn(), error: vi.fn() },
  user: {
    id: "u1",
    email: "user@example.com",
    role: "USER",
    roles: ["USER"],
    tenantId: "t1",
    authProvider: "local",
  } as {
    id: string;
    email: string;
    role: string;
    roles: string[];
    tenantId: string;
    authProvider?: string;
  },
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@tanstack/react-query", () => ({
  useQuery: () => ({ data: undefined }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: state.user, groupIds: [] }),
}));
vi.mock("@/components/providers/AuthenticationProvider", () => ({
  useAuthenticationContext: () => ({
    logout: state.logout,
    revoke: state.revoke,
    isLoading: false,
  }),
}));
vi.mock("@/hooks/group/useGroupList", () => ({
  useGroupList: () => ({ data: undefined }),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: vi.fn() }),
}));
vi.mock("@/services/oauthService", () => ({
  oauthService: { getConfig: vi.fn().mockResolvedValue({ enabled: false }) },
}));
vi.mock("@/services/authService", () => ({
  authService: { updatePassword: vi.fn() },
}));
vi.mock("@/services/tokenService", () => ({
  getUserTokens: vi.fn().mockResolvedValue([]),
  deleteUserToken: vi.fn(),
  createUserToken: vi.fn(),
}));
vi.mock("@/components/auth/DeleteAccountModal", () => ({
  DeleteAccountModal: ({ onOk }: { onOk: () => void }) => (
    <button data-testid="confirm-delete" onClick={onOk}>
      confirm delete
    </button>
  ),
}));
vi.mock("@/components/auth/UserIdentity", () => ({
  UserIdentity: ({ fallback }: { fallback?: string }) => (
    <span>{fallback}</span>
  ),
}));
vi.mock("@/components/settings/OAuthAccountsSection", () => ({
  OAuthAccountsSection: () => null,
}));
vi.mock("antd", async (importOriginal) => {
  const actual = await importOriginal<typeof import("antd")>();
  return {
    ...actual,
    App: { ...actual.App, useApp: () => ({ message: state.message }) },
  };
});

beforeEach(() => {
  state.revoke.mockReset();
  state.message.success.mockReset();
  state.message.error.mockReset();
  state.user = {
    id: "u1",
    email: "user@example.com",
    role: "USER",
    roles: ["USER"],
    tenantId: "t1",
    authProvider: "local",
  };
  Object.defineProperty(window, "location", {
    configurable: true,
    value: { href: "http://localhost/zh/users", origin: "http://localhost" },
  });
});

test("a rejected account deletion shows failure and never navigates away", async () => {
  state.revoke.mockRejectedValue(new Error("Unauthorized"));
  render(<UserProfileComp />);

  fireEvent.click(screen.getByTestId("confirm-delete"));

  await waitFor(() =>
    expect(state.message.error).toHaveBeenCalledWith("auth.revokeFailed")
  );
  expect(state.message.success).not.toHaveBeenCalled();
  expect(window.location.href).toBe("http://localhost/zh/users");
});

test("a confirmed account deletion navigates to the landing page", async () => {
  state.revoke.mockResolvedValue(undefined);
  render(<UserProfileComp />);

  fireEvent.click(screen.getByTestId("confirm-delete"));

  await waitFor(() => expect(window.location.href).toBe("/"));
  expect(state.message.error).not.toHaveBeenCalled();
});

test("administrators cannot trigger the self-deletion flow", async () => {
  state.user = { ...state.user, role: "ADMIN", roles: ["ADMIN"] };
  render(<UserProfileComp />);

  fireEvent.click(screen.getByTestId("confirm-delete"));

  await waitFor(() => expect(state.revoke).not.toHaveBeenCalled());
  expect(window.location.href).toBe("http://localhost/zh/users");
});