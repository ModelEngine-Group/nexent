// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { App } from "antd";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { LoginModal } from "@/components/auth/loginModal";
import { RegisterModal } from "@/components/auth/registerModal";

const mocks = vi.hoisted(() => ({
  getOAuthConfig: vi.fn(),
  getCasConfig: vi.fn(),
  login: vi.fn(),
  replace: vi.fn(),
  push: vi.fn(),
  suppressOAuthAutoLogin: vi.fn(),
  enableInvitation: true,
  searchParams: new URLSearchParams(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/zh",
  useRouter: () => ({ replace: mocks.replace, push: mocks.push }),
  useSearchParams: () => mocks.searchParams,
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({
    isSpeedMode: false,
    enableInvitation: mocks.enableInvitation,
  }),
}));
vi.mock("@/services/oauthService", () => ({
  oauthService: { getConfig: mocks.getOAuthConfig },
}));
vi.mock("@/services/casService", () => ({
  casService: { getConfig: mocks.getCasConfig },
}));
vi.mock("@/services/forcedLoginService", () => ({
  forcedLoginService: { suppressOAuthAutoLogin: mocks.suppressOAuthAutoLogin },
}));

const auth = vi.hoisted(() => ({
  state: {} as Record<string, unknown>,
  register: vi.fn(),
}));
vi.mock("@/components/providers/AuthenticationProvider", () => ({
  useAuthenticationContext: () => auth.state,
}));

function AuthModalHarness() {
  const [active, setActive] = useState<"login" | "register" | "oauth" | null>(
    null
  );
  auth.state = {
    isLoginModalOpen: active === "login",
    isRegisterModalOpen: active === "register" || active === "oauth",
    registerModalOptions:
      active === "oauth"
        ? {
            mode: "oauth_complete",
            email: "oauth@example.test",
            emailReadOnly: true,
          }
        : null,
    isAuthenticated: false,
    openLoginModal: () => setActive("login"),
    closeLoginModal: () => setActive(null),
    openRegisterModal: () => setActive("register"),
    closeRegisterModal: () => setActive(null),
    login: mocks.login,
    register: async (...args: unknown[]) => {
      await auth.register(...args);
      setActive(null);
    },
  };
  return (
    <App>
      <button onClick={() => setActive("login")}>Open login</button>
      <button onClick={() => setActive("oauth")}>
        Complete OAuth registration
      </button>
      <LoginModal />
      <RegisterModal />
    </App>
  );
}

async function findDialog(title: string) {
  const heading = await screen.findByText(title);
  return heading.closest<HTMLElement>('[role="dialog"]')!;
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.enableInvitation = true;
  mocks.searchParams = new URLSearchParams();
  mocks.getOAuthConfig.mockResolvedValue({
    login_mode: "disabled",
    providers: [],
  });
  mocks.getCasConfig.mockResolvedValue({ enabled: false });
  mocks.login.mockResolvedValue(undefined);
  auth.register.mockResolvedValue(undefined);
});

it("mounts forms on demand, unmounts them after closing and supports switching both ways", async () => {
  render(<AuthModalHarness />);

  expect(document.getElementById("login-form")).toBeNull();
  expect(document.getElementById("register-form")).toBeNull();
  expect(mocks.getOAuthConfig).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Open login" }));
  const login = await findDialog("auth.loginTitle");
  fireEvent.change(within(login).getByLabelText("auth.emailLabel"), {
    target: { value: "login@example.test" },
  });
  fireEvent.click(
    within(login).getByRole("button", { name: "auth.registerNow" })
  );

  const registration = await findDialog("auth.registerTitle");
  await waitFor(() => expect(document.getElementById("login-form")).toBeNull());
  fireEvent.click(
    within(registration).getByRole("button", { name: "auth.loginNow" })
  );

  const reopened = await findDialog("auth.loginTitle");
  expect(within(reopened).getByLabelText("auth.emailLabel")).toHaveValue("");
  await waitFor(() =>
    expect(document.getElementById("register-form")).toBeNull()
  );
  fireEvent.click(within(reopened).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(document.getElementById("login-form")).toBeNull());
});

it("submits the login form reopened after it was unmounted", async () => {
  render(<AuthModalHarness />);
  fireEvent.click(screen.getByRole("button", { name: "Open login" }));
  const first = await findDialog("auth.loginTitle");
  fireEvent.click(within(first).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(document.getElementById("login-form")).toBeNull());

  fireEvent.click(screen.getByRole("button", { name: "Open login" }));
  const login = await findDialog("auth.loginTitle");
  fireEvent.change(within(login).getByLabelText("auth.emailLabel"), {
    target: { value: "login@example.test" },
  });
  fireEvent.change(within(login).getByLabelText("auth.passwordLabel"), {
    target: { value: "ExamplePass1" },
  });
  fireEvent.click(within(login).getByRole("button", { name: "auth.login" }));
  await waitFor(() =>
    expect(mocks.login).toHaveBeenCalledWith(
      "login@example.test",
      "ExamplePass1"
    )
  );
  await waitFor(() => expect(document.getElementById("login-form")).toBeNull());
});

it("waits for invitation registration to be enabled and then prefills the OAuth email", async () => {
  mocks.enableInvitation = false;
  const { rerender } = render(<AuthModalHarness />);
  fireEvent.click(
    screen.getByRole("button", { name: "Complete OAuth registration" })
  );
  expect(document.getElementById("register-form")).toBeNull();
  mocks.enableInvitation = true;
  rerender(<AuthModalHarness />);

  const registration = await findDialog("auth.oauthCompleteTitle");
  const email = within(registration).getByLabelText("auth.emailLabel");
  expect(email).toHaveValue("oauth@example.test");
  expect(email).toBeDisabled();
});

it("submits registration after switching from login", async () => {
  render(<AuthModalHarness />);
  fireEvent.click(screen.getByRole("button", { name: "Open login" }));
  const login = await findDialog("auth.loginTitle");
  fireEvent.click(
    within(login).getByRole("button", { name: "auth.registerNow" })
  );

  const registration = await findDialog("auth.registerTitle");
  for (const [placeholder, value] of [
    ["your@email.com", "register@example.test"],
    ["auth.passwordRequired", "ExamplePass1"],
    ["auth.confirmPasswordRequired", "ExamplePass1"],
    ["auth.inviteCodePlaceholder", "test-invitation"],
  ]) {
    fireEvent.change(within(registration).getByPlaceholderText(placeholder), {
      target: { value },
    });
  }
  fireEvent.click(
    within(registration).getByRole("button", { name: "auth.register" })
  );
  await waitFor(() =>
    expect(auth.register).toHaveBeenCalledWith(
      "register@example.test",
      "ExamplePass1",
      "test-invitation"
    )
  );
  await waitFor(() =>
    expect(document.getElementById("register-form")).toBeNull()
  );
});

it("keeps an OAuth callback error available when the login form first mounts", async () => {
  mocks.searchParams = new URLSearchParams("oauth_error=provider_error");
  render(<AuthModalHarness />);
  await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith("/"));
  expect(mocks.suppressOAuthAutoLogin).toHaveBeenCalled();
  mocks.searchParams = new URLSearchParams();
  fireEvent.click(screen.getByRole("button", { name: "Open login" }));
  const login = await findDialog("auth.loginTitle");
  expect(
    within(login).getByText("auth.oauthLoginFailedGeneric")
  ).toBeInTheDocument();
});
