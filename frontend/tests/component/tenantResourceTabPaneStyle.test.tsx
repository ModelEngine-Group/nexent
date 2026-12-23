// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import UserManageComp from "../../app/[locale]/resource-manage/components/UserManageComp";
import AssetOwnerResourcesComp from "../../app/[locale]/resource-manage/components/AssetOwnerResourcesComp";

// Only the default "users" pane mounts for the asset-owner page; stub the
// heavy list so the style assertion stays the only subject under test.
vi.mock(
  "../../app/[locale]/resource-manage/components/resources/UserList",
  () => ({
    default: () => <div data-testid="user-list-stub" />,
  })
);

// The quota panel import chain reaches the real app i18n bootstrap, which is
// not available in the component test environment; the panel itself is only
// mounted on the knowledge tab and is irrelevant to the style assertion.
vi.mock("@/components/quota/PlatformQuotaPanel", () => ({
  PlatformQuotaPanel: () => <div data-testid="quota-stub" />,
}));

const { useTenantList } = vi.hoisted(() => ({
  useTenantList: vi.fn(),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
  // The import chain of the components under test reaches the real app i18n
  // bootstrap, which registers this plugin on the shared i18next instance.
  initReactI18next: { type: "3rdParty", init: () => {} },
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ locale: "en" }),
}));

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { id: "su-1", tenantId: "platform", roles: ["SU"] },
    refetch: vi.fn(async () => undefined),
  }),
}));

vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({
    isSpeedMode: false,
    enableAidpKnowledge: false,
    enableInvitation: false,
  }),
}));

vi.mock("@/hooks/tenant/useTenantList", () => ({
  useTenantList: (...args: unknown[]) => useTenantList(...args),
}));

vi.mock("@/hooks/permission/usePermission", () => ({
  usePermission: () => ({
    isReady: true,
    can: () => true,
    canAny: () => true,
  }),
}));

vi.mock("@/services/tenantService", () => ({
  createTenant: vi.fn(),
  updateTenant: vi.fn(),
  deleteTenant: vi.fn(),
  getTenantUsers: vi.fn(async () => ({ users: [] })),
  getTenant: vi.fn(async () => null),
}));

vi.mock("@/services/invitationService", () => ({
  createInvitation: vi.fn(),
  deleteInvitation: vi.fn(),
}));

function renderWithClient(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>
  );
}

/** Style rules that the component rendered into the document itself. */
function renderedTabCss(): string {
  return [...document.querySelectorAll("style")]
    .map((style) => style.textContent || "")
    .join("\n");
}

describe("resource tabs render their pane height chain", () => {
  beforeEach(() => {
    useTenantList.mockReturnValue({
      data: { data: [], total: 0 },
      isLoading: false,
      refetch: vi.fn(),
    });
  });

  it("UserManageComp mounts the tenant-resource-tabs rules with the mounted tree", async () => {
    // A super admin without a selected tenant renders the light page skeleton,
    // which must already contain the pane style inside the returned JSX: a
    // module-level <style> element is never mounted and the rules would be
    // missing from the document (the pre-fix regression).
    renderWithClient(<UserManageComp />);
    await screen.findByText("tenantResources.selectTenantFirst");

    const css = renderedTabCss();
    expect(css).toContain(".tenant-resource-tabs .ant-tabs-content");
    expect(css).toContain(".tenant-resource-tabs .ant-tabs-nav");
    // antd 6 has no .ant-tabs-tabpane element; the pane rules must target
    // .ant-tabs-content and clip it so panes fill and bound the tab body.
    expect(css).not.toMatch(/\.tenant-resource-tabs \.ant-tabs-tabpane\s*\{/);
    expect(css).toMatch(
      /\.tenant-resource-tabs \.ant-tabs-content \{[^}]*overflow: hidden/
    );
  });

  it("AssetOwnerResourcesComp mounts the asset-owner-tabs rules with the mounted tree", () => {
    renderWithClient(<AssetOwnerResourcesComp />);

    const css = renderedTabCss();
    expect(css).toContain(".asset-owner-tabs .ant-tabs-content");
    expect(css).toContain(".asset-owner-tabs .ant-tabs-nav");
    expect(css).not.toMatch(/\.asset-owner-tabs \.ant-tabs-tabpane\s*\{/);
    expect(css).toMatch(
      /\.asset-owner-tabs \.ant-tabs-content \{[^}]*overflow: hidden/
    );
  });
});
