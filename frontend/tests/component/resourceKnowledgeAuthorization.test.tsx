// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App, Tabs } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  AuthorizationProvider,
  useAuthorizationContext,
} from "@/components/providers/AuthorizationProvider";
import { ClientLayout } from "../../app/[locale]/layout.client";
import KnowledgeList from "../../app/[locale]/resource-manage/components/resources/KnowledgeList";
import { authEventUtils } from "@/lib/authEvents";

const state = vi.hoisted(() => ({
  request: vi.fn(),
  replace: vi.fn(),
  list: vi.fn(),
  grants: vi.fn(),
  refetch: vi.fn(),
  update: vi.fn(),
}));
vi.mock("next/navigation", () => {
  const router = { replace: state.replace };
  return { useRouter: () => router, usePathname: () => "/zh/resource-manage" };
});
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/lib/session", () => ({ checkSessionValid: () => true }));
vi.mock("@/services/authService", () => ({
  authService: { getCurrentUserInfo: () => state.request() },
}));
vi.mock("@/components/providers/AuthenticationProvider", () => ({
  useAuthenticationContext: () => ({ isLoginModalOpen: false }),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({ isSpeedMode: false }),
}));
vi.mock("@/components/navigation/SideNavigation", () => ({
  SideNavigation: () => null,
}));
vi.mock("@/components/auth/AuthDialogs", () => ({ AuthDialogs: () => null }));
vi.mock("@/components/providers/AuthenticationProvider", () => ({
  useAuthenticationContext: () => ({ isLoginModalOpen: false }),
}));
vi.mock("@/components/quota/QuotaWarningMonitor", () => ({
  QuotaWarningMonitor: () => null,
}));
vi.mock("@/components/memory/MemoryEmbeddingMonitor", () => ({
  MemoryEmbeddingMonitor: () => null,
}));
vi.mock("@/hooks/group/useGroupList", () => ({
  useGroupList: () => ({ data: { groups: [] } }),
}));
vi.mock("@/hooks/knowledge/useKnowledgeList", () => ({
  useKnowledgeList: () => ({
    data: state.list(),
    isLoading: false,
    refetch: state.refetch,
  }),
}));
vi.mock("@/services/knowledgeBaseService", () => ({
  default: { updateKnowledgeBase: state.update },
}));
vi.mock("@/services/groupService", () => ({
  fetchGroupTree: async () => [{ group_id: 1, group_name: "Engineering" }],
}));
vi.mock("@/services/resourceGrantService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/resourceGrantService")>()),
  getGrantConfig: async () => ({
    scopes: [{ code: "groups", name_en: "Groups" }, { code: "all" }],
    actions: [
      { code: "view", name_en: "View" },
      { code: "edit", name_en: "Edit" },
    ],
    default_action: "view",
  }),
  getResourceGrants: state.grants,
}));
vi.mock("@/hooks/tenant/useTenantList", () => ({
  useTenantList: () => ({ data: { data: [] }, isLoading: false }),
}));
vi.mock("@/components/common/markdownRenderer", () => ({
  MarkdownRenderer: () => null,
}));
vi.mock(
  "../../app/[locale]/knowledges/components/knowledge/KnowledgeBaseEditModal",
  () => ({ KnowledgeBaseEditModal: () => null })
);
vi.mock(
  "../../app/[locale]/resource-manage/components/resources/QuotaSettingsModal",
  () => ({ QuotaSettingsModal: () => null })
);
vi.mock("@/services/quotaService", () => ({
  default: {
    getQuotaUsage: vi.fn().mockResolvedValue({}),
    listPersonalCapacityUsers: vi
      .fn()
      .mockResolvedValue({ items: [], total: 0 }),
    getPersonalCapacitySummary: vi.fn().mockResolvedValue(null),
    getPersonalDefaultQuota: vi.fn().mockResolvedValue(null),
  },
}));

const clients: QueryClient[] = [];
const response = {
  user: {
    id: "admin",
    email: "admin@example.com",
    role: "ADMIN",
    tenantId: "tenant",
    groupIds: [],
    permissions: ["kb:full_scope"],
    accessiblePages: ["/resource-manage"],
  },
};

function Refresh() {
  const { refetch } = useAuthorizationContext();
  return <button onClick={() => void refetch()}>refresh authorization</button>;
}
function ResourceTabs() {
  return (
    <Tabs
      defaultActiveKey="users"
      items={[
        { key: "users", label: "Users", children: <div>Users content</div> },
        {
          key: "knowledge",
          label: "Knowledge",
          children: <KnowledgeList tenantId="tenant" />,
        },
      ]}
    />
  );
}
function renderResources() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  clients.push(client);
  return render(
    <QueryClientProvider client={client}>
      <App>
        <AuthorizationProvider>
          <Refresh />
          <ClientLayout>
            <ResourceTabs />
          </ClientLayout>
        </AuthorizationProvider>
      </App>
    </QueryClientProvider>
  );
}
beforeEach(() => {
  state.request.mockReset().mockResolvedValue(response);
  state.replace.mockClear();
  state.list.mockReturnValue([]);
  state.grants.mockResolvedValue({ scope: "all", items: [], action: "view" });
  state.update.mockReset().mockResolvedValue(undefined);
  state.refetch.mockClear();
});
afterEach(() => {
  clients.splice(0).forEach((client) => client.clear());
});

async function openShield(permission: "EDIT" | "CREATOR") {
  state.request.mockResolvedValue({
    user: {
      ...response.user,
      groupIds: [1],
      permissions: ["kb:view", "kb:edit"],
    },
  });
  state.list.mockReturnValue([
    { id: "kb", name: "Shared", source: "nexent", permission },
  ]);
  renderResources();
  fireEvent.click(await screen.findByRole("tab", { name: "Knowledge" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "resourceGrant.edit" })
  );
  return within(await screen.findByRole("dialog"));
}

it("keeps the private draft on cancellation and only revokes the administrator's access after confirmation", async () => {
  const dialog = await openShield("EDIT");
  const privateOption = dialog.getByRole("radio", {
    name: "knowledgeBase.create.access.PRIVATE",
  });
  fireEvent.click(privateOption);
  fireEvent.click(dialog.getByText("common.save"));
  const warning = await screen.findByText(
    "resourceGrant.knowledgePrivateWarning"
  );
  expect(state.update).not.toHaveBeenCalled();
  fireEvent.click(
    within(warning.closest<HTMLElement>('[role="dialog"]')!).getByText(
      "common.cancel"
    )
  );
  await waitFor(() => expect(warning).not.toBeInTheDocument());
  expect(privateOption).toBeChecked();
  expect(state.update).not.toHaveBeenCalled();
  expect(state.refetch).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByText("common.save"));
  fireEvent.click(
    await screen.findByText("resourceGrant.knowledgeMakePrivate")
  );
  await waitFor(() => expect(state.refetch).toHaveBeenCalledTimes(1));
  expect(state.update).toHaveBeenCalledTimes(1);
  expect(state.update).toHaveBeenCalledWith("kb", {
    grant: { scope: "groups", items: [] },
  });
});

it("saves a creator's private grant without a warning", async () => {
  const dialog = await openShield("CREATOR");
  fireEvent.click(
    dialog.getByRole("radio", { name: "knowledgeBase.create.access.PRIVATE" })
  );
  fireEvent.click(dialog.getByText("common.save"));
  await waitFor(() => expect(state.update).toHaveBeenCalledTimes(1));
  expect(
    screen.queryByText("resourceGrant.knowledgePrivateWarning")
  ).toBeNull();
});

it("skips confirmation when the administrator retains edit access without a group grant", async () => {
  state.grants.mockResolvedValueOnce({
    scope: "groups",
    items: [
      {
        group_id: 1,
        group_name: "Engineering",
        group_path: "Engineering",
        action: "edit",
      },
    ],
  });
  const dialog = await openShield("EDIT");
  fireEvent.click(
    dialog.getByRole("radio", { name: "resourceGrant.tenantPublic" })
  );
  fireEvent.click(dialog.getByText("common.save"));
  await waitFor(() =>
    expect(state.update).toHaveBeenCalledWith("kb", {
      grant: { scope: "all", items: [] },
    })
  );
  expect(screen.queryByText("resourceGrant.knowledgeEditWarning")).toBeNull();
});

it("keeps the grant dialog open when a confirmed private save fails", async () => {
  state.update.mockRejectedValueOnce(new Error("failed"));
  const dialog = await openShield("EDIT");
  fireEvent.click(
    dialog.getByRole("radio", { name: "knowledgeBase.create.access.PRIVATE" })
  );
  fireEvent.click(dialog.getByText("common.save"));
  fireEvent.click(
    await screen.findByText("resourceGrant.knowledgeMakePrivate")
  );
  await screen.findByText("resourceGrant.saveFailed");
  expect(dialog.getByText("common.save")).toBeVisible();
  expect(state.refetch).not.toHaveBeenCalled();
});

it("opens shared and personal knowledge without reinitializing authorization or resetting tabs", async () => {
  renderResources();
  fireEvent.click(await screen.findByRole("tab", { name: "Knowledge" }));
  await waitFor(() =>
    expect(screen.getByRole("tab", { name: "Knowledge" })).toHaveAttribute(
      "aria-selected",
      "true"
    )
  );
  expect(state.request).toHaveBeenCalledTimes(1);
  expect(screen.getByText("quota.quotaManagement")).toBeVisible();
  fireEvent.click(
    screen.getByText("tenantResources.personalCapacity.personalKnowledgeBases")
  );
  await waitFor(() => expect(state.request).toHaveBeenCalledTimes(1));
  expect(screen.getByRole("tab", { name: "Knowledge" })).toHaveAttribute(
    "aria-selected",
    "true"
  );
});

it.each(["success", "failure"])(
  "keeps selected tab and mounted content through background authorization %s",
  async (outcome) => {
    renderResources();
    fireEvent.click(await screen.findByRole("tab", { name: "Knowledge" }));
    const tab = screen.getByRole("tab", { name: "Knowledge" });
    let resolve!: (value: typeof response) => void;
    let reject!: (reason: Error) => void;
    state.request.mockImplementationOnce(
      () =>
        new Promise((res, rej) => {
          resolve = res;
          reject = rej;
        })
    );
    fireEvent.click(screen.getByText("refresh authorization"));
    await waitFor(() => expect(state.request).toHaveBeenCalledTimes(2));
    expect(screen.getByRole("tab", { name: "Knowledge" })).toBe(tab);
    expect(tab).toHaveAttribute("aria-selected", "true");
    await act(async () => {
      if (outcome === "success") resolve(response);
      else reject(new Error("Background authorization unavailable"));
    });
    expect(screen.getByRole("tab", { name: "Knowledge" })).toBe(tab);
    expect(tab).toHaveAttribute("aria-selected", "true");
    act(() => authEventUtils.emitLogout());
    expect(screen.queryByRole("tab", { name: "Knowledge" })).toBeNull();
  }
);
