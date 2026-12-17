// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { App } from "antd";
import { screen, waitFor } from "@testing-library/dom";
import { cleanup, render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ClientLayout } from "../../app/[locale]/layout.client";
import RequiredPasswordChangePage from "../../app/[locale]/change-password/page";
import { useAuthenticationUI } from "@/hooks/auth/useAuthenticationUI";

const routerPush = vi.fn();
let pathname = "/zh/share/snapshot-id";
let mustChangePassword = false;

const authenticationContext = {
  isAuthenticated: false,
  isAuthPromptModalOpen: true,
  isLoginModalOpen: false,
  isSessionExpiredModalOpen: false,
  closeAuthPromptModal: vi.fn(),
  openLoginModal: vi.fn(),
  openRegisterModal: vi.fn(),
  closeSessionExpiredModal: vi.fn(),
  openLoginModalAfterSessionExpired: vi.fn(),
  logout: vi.fn(),
};

vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: routerPush, replace: vi.fn() }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("next/image", () => ({
  default: (props: React.ImgHTMLAttributes<HTMLImageElement>) => (
    <img {...props} />
  ),
}));
vi.mock("@/components/providers/AuthenticationProvider", () => ({
  useAuthenticationContext: () => authenticationContext,
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    isAuthorized: false,
    isAuthzPromptModalOpen: false,
    closeAuthzPromptModal: vi.fn(),
    user: mustChangePassword ? { mustChangePassword: true } : undefined,
  }),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({ isSpeedMode: false }),
}));
vi.mock("@/stores/global", () => ({
  useGlobalConfigStore: () => ({ config: { aboutConfig: "closed" } }),
}));
vi.mock("@/services/forcedLoginService", () => ({
  forcedLoginService: {
    redirectIfNeeded: vi.fn().mockResolvedValue(false),
    suppressOAuthAutoLogin: vi.fn(),
  },
}));
vi.mock("@/lib/auth", () => ({
  getEffectiveRoutePath: (pathname: string) => pathname.replace(/^\/zh/, ""),
}));
vi.mock("@/components/navigation/TopNavbar", () => ({ TopNavbar: () => null }));
vi.mock("@/components/navigation/SideNavigation", () => ({
  SideNavigation: () => <nav aria-label="Sidebar" />,
}));
vi.mock("@/components/quota/QuotaWarningMonitor", () => ({
  QuotaWarningMonitor: () => null,
}));
vi.mock("@/components/memory/MemoryEmbeddingMonitor", () => ({
  MemoryEmbeddingMonitor: () => null,
}));
vi.mock("@/components/navigation/FooterLayout", () => ({
  FooterLayout: () => null,
}));

afterEach(() => {
  cleanup();
  pathname = "/zh/share/snapshot-id";
  authenticationContext.isAuthPromptModalOpen = true;
  authenticationContext.isLoginModalOpen = false;
  authenticationContext.isAuthenticated = false;
  mustChangePassword = false;
});

function LoginTransitionHarness() {
  const auth = useAuthenticationUI({
    isAuthenticated: false,
    isAuthChecking: false,
    clearLocalSession: vi.fn(),
  });

  return (
    <>
      <button
        onClick={() => {
          auth.closeAuthPromptModal();
          auth.openLoginModal();
        }}
      >
        Continue to login
      </button>
      {auth.isLoginModalOpen && <p>Login modal open</p>}
    </>
  );
}

describe("conversation share layout authentication", () => {
  it("hides the home page behind login while keeping its sidebar", () => {
    pathname = "/zh/";
    authenticationContext.isAuthPromptModalOpen = false;
    authenticationContext.isLoginModalOpen = true;
    const home = (
      <ClientLayout>
        <main>Home page content</main>
      </ClientLayout>
    );
    const { rerender } = render(home);

    expect(screen.getByRole("navigation", { name: "Sidebar" })).toBeVisible();
    expect(screen.getByText("Home page content")).not.toBeVisible();
    authenticationContext.isLoginModalOpen = false;
    rerender(
      <ClientLayout>
        <main>Home page content</main>
      </ClientLayout>
    );
    expect(screen.getByText("Home page content")).toBeVisible();
  });

  it("renders required password change as a dialog with an explicit logout action", async () => {
    authenticationContext.isAuthenticated = true;
    mustChangePassword = true;
    render(<RequiredPasswordChangePage />);

    const dialog = await screen.findByRole("dialog", {
      name: "profile.changePassword",
    });
    expect(dialog).toHaveTextContent("auth.requiredPasswordChange");
    expect(
      screen.getByRole("button", { name: "common.save" })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "auth.logout" })
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();
  });

  it("renders the global login prompt for an unauthenticated conversation share route", () => {
    render(
      <ClientLayout>
        <main>Shared conversation</main>
      </ClientLayout>
    );

    expect(screen.getByText("Shared conversation")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "page.loginPrompt.login" })
    ).toBeInTheDocument();
  });

  it("keeps the conversation share return address when continuing from the login prompt", async () => {
    const user = userEvent.setup();
    render(
      <App>
        <LoginTransitionHarness />
      </App>
    );

    await user.click(screen.getByRole("button", { name: "Continue to login" }));

    await waitFor(() =>
      expect(screen.getByText("Login modal open")).toBeInTheDocument()
    );
    expect(routerPush).not.toHaveBeenCalled();
  });
});
