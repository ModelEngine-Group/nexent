// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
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

// The queries, the radios and the table stay real. Only the network calls and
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
const AGENT_CONFIG: GrantConfig = {
  scopes: [
    { code: "groups", name_zh: "指定的用户组", name_en: "Selected groups" },
    { code: "all", name_zh: "租户内公开", name_en: "Tenant-wide" },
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

function switchMode(name: string) {
  fireEvent.click(screen.getByRole("radio", { name }));
}

function save() {
  return screen.getByRole("button", { name: "保存权限" });
}

describe("Agent configuration permissions", () => {
  it("restores the saved selection and keeps edits inline until confirmed", async () => {
    await show(<AgentDeployment highFidelity />);
    expect(await screen.findByRole("checkbox", { name: "内科" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "指定用户组" })).toBeChecked();
    expect(screen.getByText("已选择 1 个用户组")).toHaveClass(
      "text-body-1",
      "text-[var(--color-text-secondary)]"
    );
    expect(screen.getAllByRole("radio")).toHaveLength(3);
    expect(screen.getByRole("radio", { name: "租户内公开" })).not.toBeChecked();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(mocks.getResourceGrants).toHaveBeenCalledExactlyOnceWith(
      "agent",
      "42"
    );
    expect(mocks.fetchGroupTree).toHaveBeenCalledExactlyOnceWith("tenant-a");
    fireEvent.click(screen.getByRole("checkbox", { name: "医务科" }));
    switchMode("私有");
    expect(screen.getByText(HELP)).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    switchMode("指定用户组");
    expect(
      await screen.findByRole("checkbox", { name: "医务科" })
    ).toBeChecked();
    expect(mocks.updateAgent).not.toHaveBeenCalled();
    fireEvent.click(save());
    expect(mocks.updateAgent).toHaveBeenCalledExactlyOnceWith({
      grant: {
        scope: "groups",
        items: expect.arrayContaining([
          STORED.items[0],
          expect.objectContaining({ group_id: 1, action: "view" }),
        ]),
      },
    });
  });

  it("only revokes all grants after explicitly saving Private", async () => {
    await show(<AgentDeployment />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "内科" }));
    expect(save()).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: label("取消") }));
    expect(screen.getByRole("checkbox", { name: "内科" })).toBeChecked();
    switchMode("私有");
    fireEvent.click(screen.getByRole("button", { name: label("取消") }));
    expect(await screen.findByRole("checkbox", { name: "内科" })).toBeChecked();
    expect(mocks.updateAgent).not.toHaveBeenCalled();
    switchMode("私有");
    fireEvent.click(save());
    expect(mocks.updateAgent).toHaveBeenCalledExactlyOnceWith({
      grant: { scope: "groups", items: [] },
    });
  });

  it("starts private for an empty grant and saves per-group actions", async () => {
    mocks.store.editedAgent.grant = { scope: "groups", items: [] };
    await show(<AgentDeployment highFidelity />);
    expect(await screen.findByRole("radio", { name: "私有" })).toBeChecked();
    expect(mocks.getResourceGrants).not.toHaveBeenCalled();
    expect(mocks.fetchGroupTree).not.toHaveBeenCalled();
    switchMode("指定用户组");
    expect(save()).toBeDisabled();
    fireEvent.click(await screen.findByRole("checkbox", { name: "医务科" }));
    fireEvent.mouseDown(screen.getByRole("combobox", { name: "医务科的权限" }));
    fireEvent.click(await screen.findByText("可编辑"));
    fireEvent.click(screen.getByRole("checkbox", { name: "内科" }));
    fireEvent.click(save());
    expect(mocks.updateAgent).toHaveBeenCalledExactlyOnceWith({
      grant: {
        scope: "groups",
        items: expect.arrayContaining([
          expect.objectContaining({ group_id: 1, action: "edit" }),
          expect.objectContaining({ group_id: 2, action: "view" }),
        ]),
      },
    });
  });

  it("does not fetch stored grants without an agent id", async () => {
    mocks.store.agentId = null;
    await show(<AgentDeployment />);
    expect(screen.getByRole("radio", { name: "私有" })).toBeChecked();
    expect(mocks.getResourceGrants).not.toHaveBeenCalled();
  });

  it("shows assigned groups with no editing controls in read-only mode", async () => {
    mocks.readOnly = true;
    await show(<AgentDeployment highFidelity />);
    expect(await screen.findByText("可编辑")).toBeInTheDocument();
    expect(screen.getByText("内科")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "私有" })).toBeDisabled();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(mocks.fetchGroupTree).not.toHaveBeenCalled();
    expect(mocks.updateAgent).not.toHaveBeenCalled();
  });

  it("allows retry when stored grants cannot be read without assuming Private", async () => {
    mocks.getResourceGrants.mockRejectedValueOnce(new Error("unavailable"));
    await show(<AgentDeployment />);
    expect(await screen.findByText("加载授权信息失败")).toBeInTheDocument();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: label("重试") }));
    expect(await screen.findByRole("checkbox", { name: "内科" })).toBeChecked();
    expect(mocks.updateAgent).not.toHaveBeenCalled();
  });

  it("disables changes while the tenant is unknown", async () => {
    mocks.user = { tenantId: null };
    await show(<AgentDeployment />);
    expect(
      await screen.findByRole("radio", { name: "指定用户组" })
    ).toBeDisabled();
    expect(mocks.fetchGroupTree).not.toHaveBeenCalled();
    expect(mocks.updateAgent).not.toHaveBeenCalled();
  });
});
