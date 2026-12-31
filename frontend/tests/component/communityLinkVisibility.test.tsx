// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, render, screen, waitFor, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { MemoryRouter } from "react-router";

import { AuthDialogs } from "@/components/auth/AuthDialogs";
import { FooterLayout } from "@/components/navigation/FooterLayout";
import { TopNavbar } from "@/components/navigation/TopNavbar";
import { useGlobalConfigStore } from "@/stores/global";
import zhDefaults from "@/public/locales/zh/custom.json";
import enDefaults from "@/public/locales/en/custom.json";
import zh from "@/public/locales/zh/common.json";
import en from "@/public/locales/en/common.json";

const state = vi.hoisted(() => ({ locale: "zh" }));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => {
      const messages = state.locale === "en" ? en : zh;
      const value = (messages as Record<string, unknown>)[key];
      return typeof value === "string" ? value : key;
    },
  }),
}));
vi.mock("@/components/providers/AuthenticationProvider", () => ({
  useAuthenticationContext: () => ({
    isAuthPromptModalOpen: true,
    isSessionExpiredModalOpen: false,
    closeSessionExpiredModal: vi.fn(),
    openLoginModalAfterSessionExpired: vi.fn(),
    closeAuthPromptModal: vi.fn(),
    openLoginModal: vi.fn(),
    openRegisterModal: vi.fn(),
  }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: null,
    isAuthzPromptModalOpen: false,
    closeAuthzPromptModal: vi.fn(),
  }),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({
    appVersion: "v2.6.0",
    enableInvitation: true,
    isSpeedMode: false,
  }),
}));
vi.mock("@/lib/language", () => ({
  useLanguageSwitch: () => ({
    currentLanguage: state.locale,
    handleLanguageChange: vi.fn(),
  }),
}));

test.each([
  ["zh", zhDefaults, zh],
  ["en", enDefaults, en],
])(
  "%s defaults hide navigation, footer and login community links; explicit settings toggle them",
  async (locale, defaults, messages) => {
    state.locale = locale;
    useGlobalConfigStore
      .getState()
      .setConfig({ aboutConfig: defaults.aboutConfig });
    const view = render(
      <MemoryRouter>
        <TopNavbar />
        <FooterLayout />
        <AuthDialogs />
      </MemoryRouter>
    );
    const dialog = within(await screen.findByRole("dialog"));
    const page = within(view.container);
    const targets = [
      [page, "Github"],
      [page, "ModelEngine"],
      [page, messages["page.termsOfUse"]],
      [dialog, messages["page.loginPrompt.githubSupport"]],
    ] as const;
    for (const [scope, name] of targets) {
      expect(scope.queryByRole("link", { name })).toBeNull();
    }

    act(() =>
      useGlobalConfigStore.getState().setConfig({ aboutConfig: "open" })
    );
    for (const [scope, name] of targets) {
      expect(await scope.findByRole("link", { name })).toBeVisible();
    }
    expect(page.getByRole("link", { name: "Github" })).toHaveAttribute(
      "href",
      "https://github.com/ModelEngine-Group/nexent"
    );
    expect(page.getByRole("link", { name: "ModelEngine" })).toHaveAttribute(
      "href",
      "http://modelengine-ai.net"
    );

    act(() =>
      useGlobalConfigStore.getState().setConfig({ aboutConfig: "close" })
    );
    await waitFor(() => {
      for (const [scope, name] of targets) {
        expect(scope.queryByRole("link", { name })).toBeNull();
      }
    });
  }
);
