// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { createInstance } from "i18next";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { beforeEach, expect, it, vi } from "vitest";
import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";
import AgentList from "@/app/resource-manage/components/resources/AgentList";
import { useAgentList } from "@/hooks/agent/useAgentList";
import { searchAgentInfo } from "@/services/agentConfigService";
import type { Group } from "@/services/groupService";
import type { GrantConfig } from "@/types/resourceGrant";

const mocks = vi.hoisted(() => ({
  getGrantConfig: vi.fn(),
  getResourceGrants: vi.fn(),
  fetchGroupTree: vi.fn(),
}));

vi.mock("@/hooks/agent/useAgentList", () => ({ useAgentList: vi.fn() }));
vi.mock("@/hooks/group/useGroupList", () => ({
  useGroupList: () => ({ data: { groups: [] } }),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: vi.fn() }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { roles: ["ADMIN"] } }),
}));
vi.mock("@/services/agentConfigService", () => ({
  deleteAgent: vi.fn(),
  searchAgentInfo: vi.fn(),
}));
vi.mock("@/services/agentVersionService", () => ({
  fetchAgentVersionList: vi.fn(),
}));
vi.mock("@/components/common/ExpandEditModal", () => ({
  default: () => null,
}));
vi.mock("@/components/agent/ManageOfficialAgentsModal", () => ({
  default: () => null,
}));
// The grant field stays real; only its network calls are replaced.
vi.mock("@/services/resourceGrantService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/resourceGrantService")>()),
  getGrantConfig: mocks.getGrantConfig,
  getResourceGrants: mocks.getResourceGrants,
}));
vi.mock("@/services/groupService", () => ({
  fetchGroupTree: mocks.fetchGroupTree,
}));

const GROUPS: Group[] = [
  { group_id: 1, group_name: "医务科" },
  { group_id: 2, group_name: "内科" },
];
const AGENT_CONFIG: GrantConfig = {
  scopes: [
    { code: "groups", name_zh: "指定的用户组", name_en: "Selected groups" },
  ],
  actions: [
    { code: "view", name_zh: "可查看", name_en: "View", description_zh: "" },
    { code: "edit", name_zh: "可编辑", name_en: "Edit", description_zh: "" },
  ],
  default_scope: "groups",
  default_action: "view",
};
const GRANTS = {
  scope: "groups",
  items: [
    { group_id: 2, action: "edit", group_name: "内科", group_path: "内科" },
    {
      group_id: 1,
      action: "view",
      group_name: "医务科",
      group_path: "医务科",
    },
  ],
};

beforeEach(() => {
  mocks.getGrantConfig.mockReset().mockResolvedValue(AGENT_CONFIG);
  mocks.getResourceGrants.mockReset().mockResolvedValue(GRANTS);
  mocks.fetchGroupTree.mockReset().mockResolvedValue(GROUPS);
  vi.mocked(useAgentList).mockReturnValue({
    agents: [
      {
        id: "7",
        name: "agent",
        display_name: "Agent",
        description: "description",
        group_ids: [1, 2],
        model_names: ["LLM"],
        is_available: true,
      },
    ],
    isLoading: false,
    refetch: vi.fn(),
  } as never);
  vi.mocked(searchAgentInfo).mockReset();
  vi.mocked(searchAgentInfo).mockResolvedValue({
    success: true,
    message: "",
    data: { display_name: "Agent", description: "description", prompt: "" },
  } as never);
});

// antd may print a space between the characters of a short Chinese button label.
function label(text: string) {
  return new RegExp(text.split("").join("\\s*"));
}

async function showList() {
  const instance = createInstance();
  await instance.use(initReactI18next).init({
    lng: "zh",
    fallbackLng: "en",
    defaultNS: "common",
    resources: { zh: { common: zh }, en: { common: en } },
    interpolation: { escapeValue: false },
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  const view = render(
    <I18nextProvider i18n={instance}>
      <QueryClientProvider client={client}>
        <App>
          <AgentList tenantId="a" />
        </App>
      </QueryClientProvider>
    </I18nextProvider>
  );
  return view;
}

// The first button of a row opens the view of the Agent.
function openView(view: ReturnType<typeof render>) {
  fireEvent.click(view.container.querySelector(".ant-table-tbody .ant-btn")!);
}

it("shows the grant of the viewed Agent with the permission of each group", async () => {
  openView(await showList());

  expect(
    await screen.findByText(
      "已授权 2 个用户组：内科、医务科（可编辑 1 个，可查看 1 个）"
    )
  ).toBeInTheDocument();
  expect(mocks.getResourceGrants).toHaveBeenCalledExactlyOnceWith("agent", "7");
  // The tenant-resource list only views an Agent; it has no grant settings.
  expect(screen.getByRole("button", { name: label("查看授权") })).toBeEnabled();
  expect(
    screen.queryByRole("button", { name: label("设置授权") })
  ).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: label("查看授权") }));
  const tree = await screen.findByRole("tree");
  // The grant dialog replaces a loading modal, so it is looked up by its tree.
  const grantDialog = within(tree.closest('[role="dialog"]')!);
  expect(mocks.fetchGroupTree).toHaveBeenCalledWith("a");

  expect(grantDialog.getByText("可编辑")).toBeInTheDocument();
  expect(grantDialog.getByText("可查看")).toBeInTheDocument();
  expect(grantDialog.queryByRole("combobox")).not.toBeInTheDocument();
  expect(
    grantDialog.queryByRole("button", { name: label("确定") })
  ).not.toBeInTheDocument();
  fireEvent.click(grantDialog.getByRole("button", { name: label("关闭") }));
  expect(screen.queryByRole("tree")).not.toBeInTheDocument();
});

it("reports grants that cannot be read instead of showing an ungranted Agent", async () => {
  mocks.getResourceGrants.mockRejectedValue(new Error("unavailable"));
  openView(await showList());

  expect(await screen.findByText("加载授权信息失败")).toBeInTheDocument();
  expect(screen.queryByText("未授权，仅自己可用")).not.toBeInTheDocument();
});

it("does not read the grant of an Agent before it is viewed", async () => {
  const view = await showList();
  expect(
    await screen.findByText("Agent", { selector: "strong" })
  ).toBeInTheDocument();

  expect(mocks.getResourceGrants).not.toHaveBeenCalled();
  expect(screen.queryByText("授权")).not.toBeInTheDocument();
  view.unmount();
});
