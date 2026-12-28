// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import { AvatarDropdown } from "@/components/auth/avatarDropdown";
import zhDefaults from "@/public/locales/zh/custom.json";
import enDefaults from "@/public/locales/en/custom.json";

const state = vi.hoisted(() => ({
  user: {
    username: "Admin",
    email: "admin@nexent.test",
    role: "ADMIN",
    avatarUrl: "",
  } as null | {
    username: string;
    email: string;
    role: string;
    avatarUrl: string;
    authProvider?: string;
  },
  loading: false,
  about: "open",
  version: "v2.6.0",
  monitoring: null as string | null,
  language: "zh",
  invitation: true,
  changeLanguage: vi.fn(),
  login: vi.fn(),
  register: vi.fn(),
  logout: vi.fn(),
  confirm: vi.fn(),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("next/link", () => ({
  default: ({
    children,
    prefetch,
    ...props
  }: React.AnchorHTMLAttributes<HTMLAnchorElement> & {
    prefetch?: boolean;
  }) => (
    <a {...props} data-prefetch={String(prefetch)}>
      {children}
    </a>
  ),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: state.user }),
}));
vi.mock("@/components/providers/AuthenticationProvider", () => ({
  useAuthenticationContext: () => ({
    isLoading: state.loading,
    logout: state.logout,
    openLoginModal: state.login,
    openRegisterModal: state.register,
  }),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({
    appVersion: state.version,
    enableInvitation: state.invitation,
  }),
}));
vi.mock("@/stores/global", () => ({
  useGlobalConfigStore: () => ({ config: { aboutConfig: state.about } }),
}));
vi.mock("@/hooks/useAccountMonitoring", () => ({
  useAccountMonitoring: () => state.monitoring,
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: state.confirm }),
}));
vi.mock("@/lib/language", () => ({
  useLanguageSwitch: () => ({
    currentLanguage: state.language,
    handleLanguageChange: state.changeLanguage,
  }),
}));

beforeEach(() => {
  state.user = {
    username: "Admin",
    email: "admin@nexent.test",
    role: "ADMIN",
    avatarUrl: "",
  };
  state.loading = false;
  state.about = "open";
  state.version = "v2.6.0";
  state.monitoring = null;
  state.language = "zh";
  state.invitation = true;
});

async function openMenu() {
  fireEvent.click(screen.getByRole("button", { name: "accountMenu.open" }));
  await screen.findByRole("menu");
  await waitFor(() => expect(screen.getByRole("menu")).toBeVisible());
}

test.each([
  ["zh", zhDefaults],
  ["en", enDefaults],
])(
  "%s defaults hide community links and explicit settings toggle them for signed-in users and guests",
  async (locale, defaults) => {
    state.language = locale;
    for (const user of [state.user, null]) {
      state.user = user;
      state.about = defaults.aboutConfig;
      const view = render(<AvatarDropdown rail />);
      await openMenu();
      const links = ["accountMenu.github", "ModelEngine", "page.termsOfUse"];
      for (const name of links) {
        expect(screen.queryByRole("link", { name })).toBeNull();
      }

      state.about = "open";
      view.rerender(<AvatarDropdown rail />);
      for (const name of links) {
        expect(await screen.findByRole("link", { name })).toBeVisible();
      }

      state.about = "close";
      view.rerender(<AvatarDropdown rail />);
      await waitFor(() => {
        for (const name of links) {
          expect(screen.queryByRole("link", { name })).toBeNull();
        }
      });
      view.unmount();
    }
  }
);

test("profile navigation uses the shared transition and keeps modified clicks native", async () => {
  const navigate = vi.fn();
  render(<AvatarDropdown onNavigate={navigate} />);
  await openMenu();
  const profile = screen.getByRole("link", { name: "profile.title" });
  fireEvent.click(profile, { ctrlKey: true });
  expect(navigate).not.toHaveBeenCalled();
  fireEvent.click(profile);
  expect(navigate).toHaveBeenCalledWith("/zh/users");
});

test.each([
  ["cas", "  CAS User  ", "CAS User"],
  ["cas", " \t", "admin@nexent.test"],
  ["local", "Local User", "Local User"],
  ["local", "", "admin@nexent.test"],
])(
  "%s account menu preserves identity display and its raw username",
  async (authProvider, username, expected) => {
    Object.assign(state.user!, { authProvider, username });
    render(<AvatarDropdown rail />);
    await openMenu();
    const menu = within(screen.getByRole("menu"));
    expect(menu.getByText(expected)).toBeVisible();
    expect(menu.getByTitle(expected)).toHaveTextContent(expected);
    expect(state.user!.username).toBe(username);
  }
);

test("account menu retains identity, profile and external links without copyright or appearance entries", async () => {
  state.monitoring = "https://monitoring.nexent.test";
  render(<AvatarDropdown rail />);
  await openMenu();
  expect(screen.getByText("Admin")).toBeVisible();
  expect(screen.getByText("user.role.admin")).toBeVisible();
  expect(screen.getByRole("link", { name: "profile.title" })).toHaveAttribute(
    "href",
    "/zh/users"
  );
  expect(screen.getByText("accountMenu.about")).toBeVisible();
  expect(screen.queryByText("accountMenu.version")).toBeNull();
  expect(screen.getByText("v2.6.0")).toBeVisible();
  expect(screen.queryByText("page.copyright")).toBeNull();
  expect(
    screen.getByRole("link", { name: "accountMenu.github" })
  ).toHaveAttribute("href", "https://github.com/ModelEngine-Group/nexent");
  expect(screen.getByRole("link", { name: "ModelEngine" })).toHaveAttribute(
    "href",
    "http://modelengine-ai.net"
  );
  expect(screen.getByRole("link", { name: "page.termsOfUse" })).toHaveAttribute(
    "href",
    "https://github.com/nexent-hub/nexent?tab=License-1-ov-file#readme"
  );
  const monitoringLink = screen.getByRole("link", {
    name: "accountMenu.openThirdPartyMonitoringDashboard",
  });
  expect(monitoringLink).toHaveAttribute("rel", "noopener noreferrer");
  expect(monitoringLink).toHaveAttribute("target", "_blank");
  expect(monitoringLink.lastElementChild).toHaveClass("lucide-arrow-up-right");
  expect(
    monitoringLink.closest("li")?.querySelector(".lucide-activity")
  ).toBeNull();
  expect(screen.queryByText(/appearance/i)).toBeNull();
});

test.each(["zh", "en"])(
  "profile uses %s route without automatic prefetch",
  async (language) => {
    state.language = language;
    render(<AvatarDropdown rail />);
    await openMenu();
    const profile = screen.getByRole("link", { name: "profile.title" });
    expect(profile).toHaveAttribute("href", `/${language}/users`);
    expect(profile).toHaveAttribute("data-prefetch", "false");
  }
);

test("guest menu shows the build version when the deployment version is unavailable", async () => {
  state.user = null;
  state.about = "closed";
  state.version = "";
  render(<AvatarDropdown rail />);
  await openMenu();
  const buildVersion = readFileSync(
    resolve(__dirname, "../../../VERSION"),
    "utf8"
  ).trim();
  expect(screen.getByText(buildVersion)).toBeVisible();
  expect(screen.getByText("accountMenu.language")).toBeVisible();
  expect(screen.queryByRole("link", { name: "ModelEngine" })).toBeNull();
  expect(screen.queryByRole("link", { name: "accountMenu.github" })).toBeNull();
  expect(screen.queryByRole("link", { name: "page.termsOfUse" })).toBeNull();
  expect(
    screen.queryByRole("link", {
      name: "accountMenu.openThirdPartyMonitoringDashboard",
    })
  ).toBeNull();
});

test.each(["login", "register"])(
  "anonymous menu retains %s and supplemental entries",
  async (action) => {
    state.user = null;
    render(<AvatarDropdown rail />);
    await openMenu();
    expect(screen.getByText("auth.notLoggedIn")).toBeVisible();
    expect(screen.getByText("accountMenu.language")).toBeVisible();
    expect(screen.getByText("v2.6.0")).toBeVisible();
    expect(screen.queryByText("auth.logout")).toBeNull();
    fireEvent.click(screen.getByText(`auth.${action}`));
    expect(
      action === "login" ? state.login : state.register
    ).toHaveBeenCalledOnce();
  }
);

test("anonymous menu hides the register entry when invitation registration is disabled", async () => {
  state.user = null;
  state.invitation = false;
  render(<AvatarDropdown rail />);
  await openMenu();
  expect(screen.getByText("auth.notLoggedIn")).toBeVisible();
  expect(screen.getByText("auth.login")).toBeVisible();
  expect(screen.queryByText("auth.register")).toBeNull();
});

test("anonymous rail aligns the status beside the icon when expanded and can reopen login", async () => {
  state.user = null;
  const { rerender } = render(<AvatarDropdown rail />);
  const account = screen.getByRole("button", { name: "accountMenu.open" });
  expect(within(account).queryByText("auth.notLoggedIn")).toBeNull();

  rerender(<AvatarDropdown rail expanded />);
  const label = within(account).getByText("auth.notLoggedIn");
  expect(label.parentElement).toBe(account);
  expect(
    label.previousElementSibling?.querySelector("svg")
  ).toBeInTheDocument();

  for (let attempt = 1; attempt <= 2; attempt++) {
    await openMenu();
    fireEvent.click(within(screen.getByRole("menu")).getByText("auth.login"));
    expect(state.login).toHaveBeenCalledTimes(attempt);
    await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
  }
});

test("language submenu checks current locale and delegates selected language", async () => {
  render(<AvatarDropdown rail />);
  await openMenu();
  fireEvent.mouseEnter(
    screen
      .getByText("accountMenu.language")
      .closest(".ant-dropdown-menu-submenu-title")!
  );
  await screen.findByText("English");
  expect(
    screen.getByLabelText("accountMenu.selectedLanguage").parentElement
  ).toHaveTextContent("简体中文");
  fireEvent.click(screen.getByText("English"));
  expect(state.changeLanguage).toHaveBeenCalledWith("en");
  await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
});

test("logout retains confirmation and does not logout before acceptance", async () => {
  render(<AvatarDropdown rail />);
  await openMenu();
  expect(screen.getByText("auth.logout").closest("li")).toHaveClass(
    "ant-dropdown-menu-item-danger"
  );
  fireEvent.click(screen.getByText("auth.logout"));
  expect(state.logout).not.toHaveBeenCalled();
  expect(state.confirm).toHaveBeenCalledWith(
    expect.objectContaining({
      title: "auth.confirmLogout",
      content: "auth.confirmLogoutPrompt",
    })
  );
  state.confirm.mock.calls[0][0].onOk();
  expect(state.logout).toHaveBeenCalledOnce();
});

test("loading has no actionable account menu; empty username falls back to email", async () => {
  state.loading = true;
  const { rerender } = render(<AvatarDropdown rail />);
  expect(screen.queryByRole("button")).toBeNull();
  state.loading = false;
  state.user!.username = " ";
  rerender(<AvatarDropdown rail />);
  await openMenu();
  expect(screen.getByText("admin@nexent.test")).toBeVisible();
});
