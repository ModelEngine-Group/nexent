// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import NotFoundPage from "@/app/not-found";

const state = vi.hoisted(() => ({
  isAuthenticated: true,
  isAuthChecking: false,
  isAuthzReady: true,
  isLoading: false,
  error: null as Error | null,
  enableAgentWorkbench: true,
  canAccessRoute: vi.fn<(path: string) => boolean>(),
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/zh/missing",
  useRouter: () => ({ push: state.push }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/providers/AuthenticationProvider", () => ({
  useAuthenticationContext: () => state,
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => state,
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => state,
}));

beforeEach(() => {
  Object.assign(state, {
    isAuthenticated: true,
    isAuthChecking: false,
    isAuthzReady: true,
    isLoading: false,
    error: null,
    enableAgentWorkbench: true,
  });
  state.canAccessRoute.mockReturnValue(true);
});

const destinations = () =>
  screen.queryByRole("region", { name: "page.notFound.destinations" });

it.each([
  ["signed-out session", { isAuthenticated: false }],
  ["session check", { isAuthChecking: true }],
  ["unconfirmed permissions", { isAuthzReady: false }],
  ["permissions refresh", { isLoading: true }],
  ["failed permissions refresh", { error: new Error("Unavailable") }],
])("hides cached shortcuts during a %s", (_name, overrides) => {
  Object.assign(state, overrides);
  render(<NotFoundPage />);

  expect(destinations()).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "page.notFound.home" })).toBeVisible();
});

it("shows and opens only confirmed, available destinations", () => {
  state.isLoading = true;
  state.enableAgentWorkbench = false;
  state.canAccessRoute.mockImplementation(
    (path) => path === "/workbench" || path === "/newchat"
  );
  const { rerender } = render(<NotFoundPage />);
  expect(destinations()).not.toBeInTheDocument();

  state.isLoading = false;
  rerender(<NotFoundPage />);
  const region = screen.getByRole("region", { name: "page.notFound.destinations" });
  const shortcuts = within(region).getAllByRole("button");
  expect(shortcuts).toHaveLength(1);
  expect(shortcuts[0]).toHaveAccessibleName("sidebar.startChat");
  fireEvent.click(shortcuts[0]);
  expect(state.push).toHaveBeenCalledWith("/newchat");

  state.canAccessRoute.mockReturnValue(false);
  rerender(<NotFoundPage />);
  expect(destinations()).not.toBeInTheDocument();
});
