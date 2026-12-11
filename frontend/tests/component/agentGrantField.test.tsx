// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { createInstance } from "i18next";
import type { ReactElement } from "react";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { beforeEach, describe, expect, it, vi } from "vitest";
import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";
import AgentDeployment from "../../app/[locale]/agents/[agentId]/components/agent-deployment";
import type { Group } from "@/services/groupService";
import type { GrantConfig, GrantDraft } from "@/types/resourceGrant";

const mocks = vi.hoisted(() => {
  const updateAgent = vi.fn();
  return {
    updateAgent,
    getGrantConfig: vi.fn(),
    getResourceGrants: vi.fn(),
    fetchGroupTree: vi.fn(),
    readOnly: false,
    user: { tenantId: "tenant-a" } as { tenantId: string | null },
    store: {
      agentId: 42 as number | null,
      updateAgentConfig: updateAgent,
      editedAgent: {
        name: "assistant",
        is_main_agent: true,
        is_a2a: false,
        grant: undefined as GrantDraft | undefined,
      },
    },
  };
});

// The queries, the summary and the dialog stay real. Only the network calls and
// the surrounding stores of the configuration page are replaced.
vi.mock("@/services/resourceGrantService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/resourceGrantService")>()),
  getGrantConfig: mocks.getGrantConfig,
  getResourceGrants: mocks.getResourceGrants,
}));
vi.mock("@/services/groupService", () => ({
  fetchGroupTree: mocks.fetchGroupTree,
}));
vi.mock("@/stores/agentStore", () => ({
  useAgentStore: (selector: (state: typeof mocks.store) => unknown) =>
    selector(mocks.store),
}));
vi.mock("@/hooks/agent/useAgentReadOnly", () => ({
  useAgentReadOnly: () => mocks.readOnly,
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: mocks.user }),
}));

const GROUPS: Group[] = [
  { group_id: 1, group_name: "医务科" },
  { group_id: 2, group_name: "内科" },
  { group_id: 3, group_name: "心血管内科", parent_group_id: 2 },
];
// The Agent grant offers groups only; there is no "everyone" scope.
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
const STORED: GrantDraft = {
  scope: "groups",
  items: [
    {
      group_id: 2,
      action: "edit",
      group_name: "内科",
      group_path: "内科",
    },
  ],
};
const STORED_SUMMARY = "已授权 1 个用户组：内科（可编辑 1 个，可查看 0 个）";
const HELP = "未授权时，此智能体只有创建者和可管理全部智能体的用户可用。";

beforeEach(() => {
  mocks.getGrantConfig.mockReset().mockResolvedValue(AGENT_CONFIG);
  mocks.getResourceGrants.mockReset().mockResolvedValue(STORED);
  mocks.fetchGroupTree.mockReset().mockResolvedValue(GROUPS);
  mocks.updateAgent.mockReset();
  mocks.readOnly = false;
  mocks.user = { tenantId: "tenant-a" };
  mocks.store.agentId = 42;
  mocks.store.editedAgent = {
    name: "assistant",
    is_main_agent: true,
    is_a2a: false,
    grant: undefined,
  };
});

async function show(ui: ReactElement) {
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
  return render(
    <I18nextProvider i18n={instance}>
      <QueryClientProvider client={client}>{ui}</QueryClientProvider>
    </I18nextProvider>
  );
}

// antd may print a space between the characters of a short Chinese button label.
function label(text: string) {
  return new RegExp(text.split("").join("\\s*"));
}

// jsdom does not run antd's opening animation, so a dialog is asserted by its
// content rather than by visibility. antd only renders the nodes of the
// expanded levels.
async function findTree() {
  return within(await screen.findByRole("tree"));
}

// The grant dialog replaces a loading modal, so it is looked up by its tree.
function grantDialog() {
  return within(screen.getByRole("tree").closest('[role="dialog"]')!);
}

function grantedRows() {
  return [...document.querySelectorAll(".ant-table-tbody .ant-table-row")].map(
    (row) => row.textContent
  );
}

function check(groupName: string) {
  const node = screen
    .getByRole("tree")
    .querySelectorAll(".ant-tree-title span");
  const title = [...node].find((item) => item.textContent === groupName);
  fireEvent.click(
    title!.closest(".ant-tree-treenode")!.querySelector(".ant-tree-checkbox")!
  );
}

describe("Agent configuration grant field", () => {
  it("shows the stored grants of the Agent and hands a confirmed grant to the Agent draft", async () => {
    await show(<AgentDeployment />);

    expect(await screen.findByText(STORED_SUMMARY)).toBeInTheDocument();
    expect(screen.getByText(HELP)).toBeInTheDocument();
    expect(mocks.getResourceGrants).toHaveBeenCalledExactlyOnceWith(
      "agent",
      "42"
    );

    fireEvent.click(screen.getByRole("button", { name: label("设置授权") }));
    expect(mocks.fetchGroupTree).toHaveBeenCalledExactlyOnceWith("tenant-a");
    await findTree();
    // Agents are granted to groups only, so the dialog offers no scope choice.
    expect(screen.queryByText("授权范围")).not.toBeInTheDocument();
    expect(screen.queryByText("所有人")).not.toBeInTheDocument();
    expect(grantedRows()).toEqual([expect.stringContaining("内科")]);

    check("医务科");
    expect(grantedRows()).toEqual([
      expect.stringContaining("内科"),
      expect.stringContaining("医务科"),
    ]);
    fireEvent.click(screen.getByRole("button", { name: label("确定") }));

    expect(mocks.updateAgent).toHaveBeenCalledTimes(1);
    expect(mocks.updateAgent.mock.calls[0][0]).toEqual({
      grant: {
        scope: "groups",
        items: [
          {
            group_id: 2,
            action: "edit",
            group_name: "内科",
            group_path: "内科",
          },
          // A group that is newly granted gets the default permission.
          {
            group_id: 1,
            action: "view",
            group_name: "医务科",
            group_path: "医务科",
          },
        ],
      },
    });
    expect(screen.queryByRole("tree")).not.toBeInTheDocument();
  });

  it("only views the grants while the Agent cannot be edited", async () => {
    mocks.readOnly = true;
    await show(<AgentDeployment />);

    expect(await screen.findByText(STORED_SUMMARY)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: label("设置授权") })
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: label("查看授权") }));
    await findTree();
    const dialog = grantDialog();

    expect(dialog.getByText("可编辑")).toBeInTheDocument();
    expect(dialog.queryByRole("combobox")).not.toBeInTheDocument();
    expect(
      dialog.queryByRole("button", { name: label("移除") })
    ).not.toBeInTheDocument();
    expect(
      dialog.queryByRole("button", { name: label("确定") })
    ).not.toBeInTheDocument();
    fireEvent.click(dialog.getByRole("button", { name: label("关闭") }));

    expect(screen.queryByRole("tree")).not.toBeInTheDocument();
    expect(mocks.updateAgent).not.toHaveBeenCalled();
  });

  it("shows the grant being edited instead of the stored grants", async () => {
    mocks.store.editedAgent.grant = {
      scope: "groups",
      items: [
        {
          group_id: 1,
          action: "view",
          group_name: "医务科",
          group_path: "医务科",
        },
      ],
    };
    await show(<AgentDeployment />);

    expect(
      await screen.findByText(
        "已授权 1 个用户组：医务科（可编辑 0 个，可查看 1 个）"
      )
    ).toBeInTheDocument();
    expect(mocks.getResourceGrants).not.toHaveBeenCalled();
  });

  it("keeps a grant emptied in the draft and does not fall back to the stored grants", async () => {
    mocks.store.editedAgent.grant = { scope: "groups", items: [] };
    await show(<AgentDeployment />);

    expect(await screen.findByText("未授权，仅自己可用")).toBeInTheDocument();
    expect(mocks.getResourceGrants).not.toHaveBeenCalled();
  });

  it("reports grants that cannot be read instead of showing an empty grant", async () => {
    mocks.getResourceGrants.mockRejectedValue(new Error("unavailable"));
    await show(<AgentDeployment />);

    expect(await screen.findByText("加载授权信息失败")).toBeInTheDocument();
    expect(screen.queryByText("未授权，仅自己可用")).not.toBeInTheDocument();
  });

  it("offers the same grant field in the high-fidelity layout", async () => {
    await show(<AgentDeployment highFidelity />);

    expect(await screen.findByText(STORED_SUMMARY)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: label("设置授权") })
    ).toBeEnabled();
    // The layout change does not bring back a permission for all groups.
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  });

  it("disables the grant settings while the tenant of the user is unknown", async () => {
    mocks.user = { tenantId: null };
    await show(<AgentDeployment />);

    expect(await screen.findByText(STORED_SUMMARY)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: label("设置授权") })
    ).toBeDisabled();
  });
});
