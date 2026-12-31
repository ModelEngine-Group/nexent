// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { App } from "antd";
import { createInstance } from "i18next";
import { useState, type ReactElement } from "react";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { beforeEach, describe, expect, it, vi } from "vitest";
import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";
import { ResourceGrantAction } from "@/app/resource-manage/components/resources/ResourceGrantAction";
import KnowledgeBaseAccessCard from "@/app/knowledges/components/knowledge/KnowledgeBaseAccessCard";
import type { KnowledgeBase } from "@/types/knowledgeBase";
import { GroupResourceGrants } from "@/components/common/resource-grant/GroupResourceGrants";
import ResourceAccessSettings from "@/components/common/resource-grant/ResourceAccessSettings";
import ResourceGrantTable from "@/components/common/resource-grant/ResourceGrantTable";
import { ResourceGrantDialog } from "@/components/common/resource-grant/ResourceGrantDialog";
import { ResourceGrantField } from "@/components/common/resource-grant/ResourceGrantField";
import { toGrantPayload } from "@/services/resourceGrantService";
import { ApiError } from "@/services/api";
import { ErrorCode } from "@/const/errorCode";
import type { Group } from "@/services/groupService";
import type {
  GrantConfig,
  GrantDraft,
  GrantResourceType,
  GrantRow,
} from "@/types/resourceGrant";

const mocks = vi.hoisted(() => ({
  updateKnowledgeBase: vi.fn(),
  getGrantConfig: vi.fn(),
  getResourceGrants: vi.fn(),
  getGroupGrants: vi.fn(),
  fetchGroupTree: vi.fn(),
}));

// The queries and the draft conversion stay real; only the network calls are replaced.
vi.mock("@/services/resourceGrantService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/resourceGrantService")>()),
  getGrantConfig: mocks.getGrantConfig,
  getResourceGrants: mocks.getResourceGrants,
  getGroupGrants: mocks.getGroupGrants,
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { roles: ["USER"], tenantId: "tenant-a" } }),
}));
vi.mock("@/hooks/permission/usePermission", () => ({
  usePermission: () => ({ can: (key: string) => key === "kb:edit" }),
}));
vi.mock("@/services/knowledgeBaseService", () => ({
  default: { updateKnowledgeBase: mocks.updateKnowledgeBase },
}));
vi.mock("@/services/knowledgeBasePollingService", () => ({
  default: { triggerKnowledgeBaseListUpdate: vi.fn() },
}));

vi.mock("@/services/groupService", () => ({
  fetchGroupTree: mocks.fetchGroupTree,
}));

beforeEach(() => {
  mocks.getGrantConfig.mockReset();
  mocks.getResourceGrants.mockReset();
  mocks.getGroupGrants.mockReset();
  mocks.fetchGroupTree.mockReset();
});

const GROUPS: Group[] = [
  { group_id: 1, group_name: "医务科" },
  { group_id: 2, group_name: "内科" },
  { group_id: 3, group_name: "心血管内科", parent_group_id: 2 },
  { group_id: 4, group_name: "呼吸内科", parent_group_id: 2 },
  // A name that repeats at another level is told apart by its path.
  { group_id: 5, group_name: "呼吸内科", parent_group_id: 3 },
];

const GROUPS_SCOPE = {
  code: "groups",
  name_zh: "指定的用户组",
  name_en: "Selected groups",
} as const;
const ALL_SCOPE = {
  code: "all",
  name_zh: "租户内公开",
  name_en: "Everyone in this tenant",
} as const;
const VIEW = {
  code: "view",
  name_zh: "可查看",
  name_en: "View",
  description_zh: "",
} as const;
const EDIT = {
  code: "edit",
  name_zh: "可编辑",
  name_en: "Edit",
  description_zh: "",
} as const;
const USE = {
  code: "use",
  name_zh: "可使用",
  name_en: "Can use",
  description_zh: "",
} as const;
const KB_CONFIG: GrantConfig = {
  scopes: [GROUPS_SCOPE],
  actions: [VIEW, EDIT],
  default_scope: "groups",
  default_action: "view",
};
const MODEL_CONFIG: GrantConfig = {
  resource_type: "model",
  scopes: [ALL_SCOPE, GROUPS_SCOPE],
  actions: [USE],
  default_scope: "all",
  default_action: "use",
};
const EDIT_FOR_EVERYONE_CONFIG: GrantConfig = {
  scopes: [ALL_SCOPE, GROUPS_SCOPE],
  actions: [VIEW, EDIT],
  default_scope: "groups",
  default_action: "edit",
};

function granted(
  group_id: number,
  action: GrantRow["action"],
  group_name = `组${group_id}`
): GrantRow {
  return { group_id, action, group_name, group_path: group_name };
}

async function show(ui: ReactElement, language: "zh" | "en" = "zh") {
  const instance = createInstance();
  await instance.use(initReactI18next).init({
    lng: language,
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
      <QueryClientProvider client={client}>{ui}</QueryClientProvider>
    </I18nextProvider>
  );
  return { ...view, instance };
}

// antd may print a space between the two characters of a short Chinese button label.
function label(text: string) {
  return new RegExp(text.split("").join("\\s*"));
}

function selectedGroups() {
  return document.querySelectorAll(".ant-table-row input[type=checkbox]:checked");
}

function grantedRows() {
  return [...document.querySelectorAll(".ant-table-tbody .ant-table-row")].map(
    (row) => row.textContent
  );
}

// The permission chosen for each granted group, in the order of the table.
function rowPermissions() {
  return [
    ...document.querySelectorAll(".ant-table-tbody .ant-select-content"),
  ].map((item) => item.textContent);
}

function check(groupName: string) {
  fireEvent.click(screen.getByRole("checkbox", { name: groupName }));
}

it.each(["skill", "mcp"] as const)("keeps %s private until tenant access is chosen", async (resourceType) => {
  mocks.getGrantConfig.mockResolvedValue({ ...KB_CONFIG, scopes: [GROUPS_SCOPE, ALL_SCOPE] });
  mocks.fetchGroupTree.mockResolvedValue(GROUPS);
  function Form() {
    const [value, setValue] = useState<GrantDraft | null>(null);
    return (
      <ResourceGrantTable
        resourceType={resourceType}
        tenantId="tenant-a"
        savedGrant={{ scope: "groups", items: [] }}
        value={value}
        readOnly={false}
        disabled={false}
        onChange={setValue}
      />
    );
  }
  await show(<Form />);
  const radio = (name: string) => screen.getByRole("radio", { name });
  expect(await screen.findByRole("radio", { name: "私有" })).toBeChecked();
  fireEvent.click(radio("指定用户组"));
  fireEvent.click(await screen.findByRole("checkbox", { name: "内科" }));
  fireEvent.click(radio("租户内公开"));
  expect(screen.getByText(zh.resourceGrant.tenantView)).toBeVisible();
  fireEvent.click(radio("指定用户组"));
  expect(screen.getByRole("checkbox", { name: "内科" })).toBeChecked();
  fireEvent.click(radio("私有"));
  expect(radio("私有")).toBeChecked();
});

it("applies tenant-wide Agent access without a separate save", async () => {
  const save = vi.fn();
  const stored: GrantDraft = { scope: "groups", items: [granted(1, "edit", "内科")] };
  await show(
    <App>
      <ResourceAccessSettings resourceType="agent" resourceId="7" tenantId="tenant-a" value={stored} onSave={save} />
    </App>
  );
  fireEvent.click(screen.getByRole("radio", { name: "租户内公开" }));
  expect(screen.queryByRole("button", { name: zh.resourceGrant.savePermissions })).toBeNull();
  expect(save).toHaveBeenCalledExactlyOnceWith({ scope: "all", items: [], action: "view" }, stored);
});

it("applies bulk changes to all selected groups across pages and filters only", async () => {
  mocks.getGrantConfig.mockResolvedValue(KB_CONFIG);
  mocks.fetchGroupTree.mockResolvedValue(
    Array.from({ length: 11 }, (_, i) => ({ group_id: i + 1, group_name: `组${i + 1}` }))
  );
  const change = vi.fn();
  function Form() {
    const [value, setValue] = useState<GrantDraft>({
      scope: "groups",
      items: [granted(1, "view", "组1"), granted(11, "view", "组11")],
    });
    return (
      <ResourceAccessSettings
        resourceType="kb"
        tenantId="tenant-a"
        value={value}
        onDraftChange={(next) => {
          change(toGrantPayload(next!));
          setValue(next!);
        }}
      />
    );
  }
  await show(<App><Form /></App>);
  const bulk = await screen.findByRole("button", { name: "批量设置" });
  expect(screen.queryByRole("checkbox", { name: "组11" })).toBeNull();
  fireEvent.click(bulk);
  fireEvent.click(await screen.findByRole("menuitem", { name: "可编辑" }));
  expect(change).toHaveBeenCalledExactlyOnceWith({
    scope: "groups",
    items: [{ group_id: 1, action: "edit" }, { group_id: 11, action: "edit" }],
  });
  fireEvent.click(screen.getByRole("checkbox", { name: "组2" }));
  expect(screen.getByRole("checkbox", { name: "组2" }).closest("tr")).toHaveTextContent("可查看");
  fireEvent.change(screen.getByPlaceholderText("搜索用户组"), { target: { value: "组11" } });
  fireEvent.click(bulk);
  fireEvent.click(await screen.findByRole("menuitem", { name: "可查看" }));
  expect(change).toHaveBeenLastCalledWith({
    scope: "groups",
    items: [1, 11, 2].map((group_id) => ({ group_id, action: "view" })),
  });
});

it.each(["create", "edit"])("uses the same knowledge grant controls on %s", async (mode) => {
  const config: GrantConfig = { ...KB_CONFIG, scopes: [GROUPS_SCOPE, ALL_SCOPE] };
  mocks.getGrantConfig.mockResolvedValue(config);
  mocks.fetchGroupTree.mockResolvedValue(GROUPS);
  await show(
    <App>
      {mode === "create" ? (
        <ResourceAccessSettings
          resourceType="kb"
          tenantId="tenant-a"
          value={{ scope: "groups", items: [] }}
          onDraftChange={vi.fn()}
        />
      ) : (
        <ResourceGrantDialog
          config={config}
          groups={GROUPS}
          initial={{ scope: "groups", items: [] }}
          readOnly={false}
          onCancel={vi.fn()}
          onConfirm={vi.fn()}
        />
      )}
    </App>
  );
  if (mode === "edit") {
    const help = screen.getByText(zh.resourceGrant.knowledgeHelp);
    expect(help.parentElement).toHaveClass("flex", "flex-col", "gap-4");
    fireEvent.click(screen.getByRole("radio", { name: "指定用户组" }));
  }
  const search = await screen.findByPlaceholderText("搜索用户组");
  const scope = screen.getByRole("radio", { name: "指定用户组" });
  const toolbar = screen.getByRole("group", { name: "用户组" });
  expect(scope).toBeChecked();
  expect(scope).toAppearBefore(toolbar);
  expect(toolbar.parentElement).toHaveClass("flex", "flex-col", "gap-4");
  expect(toolbar.parentElement).toContainElement(scope);
  expect(toolbar).not.toContainElement(scope);
  expect(toolbar).toContainElement(search);
  const count = within(toolbar).getByText("已选择 0 个用户组");
  const bulk = within(toolbar).getByRole("button", { name: "批量设置" });
  expect(search).toAppearBefore(count);
  expect(count.parentElement).toContainElement(bulk);
  expect(bulk).toBeDisabled();
  const firstRow = screen.getByRole("checkbox", { name: "医务科" });
  for (const hint of [zh.resourceGrant.selectGroupsHint, zh.resourceGrant.independentGroups]) {
    expect(firstRow).toAppearBefore(screen.getByText(hint));
  }
});

it("keeps knowledge creation grants independent across collapse, search and pagination", async () => {
  mocks.getGrantConfig.mockResolvedValue(KB_CONFIG);
  mocks.fetchGroupTree.mockResolvedValue([
    ...GROUPS,
    ...Array.from({ length: 6 }, (_, i) => ({ group_id: 6 + i, group_name: `组${6 + i}` })),
  ]);
  const change = vi.fn();
  function Form() {
    const [value, setValue] = useState<GrantDraft | undefined>({ scope: "groups", items: [] });
    return (
      <ResourceAccessSettings
        resourceType="kb"
        tenantId="tenant-a"
        value={value}
        onDraftChange={(next) => {
          change(next);
          setValue(next);
        }}
      />
    );
  }
  await show(<App><Form /></App>);
  const box = (name: string) => screen.getByRole("checkbox", { name });
  const collapse = await screen.findByRole("button", { name: "收起 内科" });
  expect(screen.getByText(zh.resourceGrant.independentGroups)).toBeVisible();
  expect(screen.queryByText("组6")).toBeNull();
  expect(document.querySelector(".ant-pagination")).not.toBeNull();
  fireEvent.click(box("内科"));
  expect(box("心血管内科")).not.toBeChecked();
  fireEvent.click(box("心血管内科"));
  fireEvent.mouseDown(screen.getByRole("combobox", { name: "心血管内科的权限" }));
  fireEvent.click(await screen.findByText("可编辑", { selector: ".ant-select-item-option-content" }));
  change.mockClear();
  fireEvent.click(collapse);
  expect(screen.queryByText("心血管内科")).toBeNull();
  expect(screen.getByText("组6")).toBeInTheDocument();
  const search = screen.getByPlaceholderText("搜索用户组");
  fireEvent.change(search, { target: { value: "心血管" } });
  expect(screen.getByText("内科 / 心血管内科")).toBeInTheDocument();
  expect(screen.getByText(zh.resourceGrant.independentGroups)).toBeVisible();
  fireEvent.change(search, { target: { value: "" } });
  expect(screen.queryByText("心血管内科")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "展开 内科" }));
  expect(box("心血管内科")).toBeChecked();
  expect(box("心血管内科").closest("tr")).toHaveTextContent("可编辑");
  expect(change).not.toHaveBeenCalled();
});

it.each(["skill", "agent", "model"] as const)(
  "keeps nested groups independent in the %s table",
  async (resourceType) => {
    const model = resourceType === "model";
    mocks.getGrantConfig.mockResolvedValue(model ? MODEL_CONFIG : KB_CONFIG);
    mocks.fetchGroupTree.mockResolvedValue(GROUPS);
    const change = vi.fn();
    await show(
      <ResourceGrantTable
        resourceType={resourceType}
        tenantId="tenant-a"
        savedGrant={{ scope: "groups", items: [granted(99, model ? "use" : "edit", "原有组")] }}
        value={null}
        readOnly={false}
        disabled={false}
        onChange={change}
      />
    );
    const collapse = await screen.findByRole("button", { name: "收起 内科" });
    if (model) expect(screen.queryByText("批量设置")).toBeNull();
    expect(screen.getByText(model ? zh.resourceGrant.independentModelGroups : zh.resourceGrant.independentGroups)).toBeVisible();
    expect(screen.getByText("心血管内科")).toBeVisible();
    fireEvent.click(collapse);
    expect(screen.queryByText("心血管内科")).toBeNull();
    expect(screen.getByRole("checkbox", { name: "原有组" })).toBeChecked();
    expect(change).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("checkbox", { name: "内科" }));
    expect(toGrantPayload(change.mock.calls[0][0]).items).toEqual([
      { group_id: 99, action: model ? "use" : "edit" },
      { group_id: 2, action: model ? "use" : "view" },
    ]);
  }
);

it("omits the hierarchy hint when knowledge creation only has top-level groups", async () => {
  mocks.getGrantConfig.mockResolvedValue(KB_CONFIG);
  mocks.fetchGroupTree.mockResolvedValue(GROUPS.slice(0, 2));
  await show(
    <App>
      <ResourceAccessSettings
        resourceType="kb"
        tenantId="tenant-a"
        value={{ scope: "groups", items: [] }}
        onDraftChange={vi.fn()}
      />
    </App>
  );
  expect(await screen.findByText("内科")).toBeVisible();
  expect(screen.queryByText(zh.resourceGrant.independentGroups)).toBeNull();
});

const pageGroups = Array.from({ length: 11 }, (_, i) => ({
  group_id: i + 1,
  group_name: `组${i + 1}`,
}));

it.each(["all", "groups"] as const)("paginates model creation grants for %s", async (scope) => {
  mocks.getGrantConfig.mockResolvedValue(MODEL_CONFIG);
  mocks.fetchGroupTree.mockResolvedValue(pageGroups);
  const change = vi.fn();
  await show(
    <ResourceGrantTable
      resourceType="model"
      tenantId="tenant-a"
      savedGrant={{ scope, items: [] }}
      value={null}
      readOnly={false}
      disabled={false}
      onChange={change}
    />
  );
  await screen.findByText("组1");
  expect(grantedRows()).toHaveLength(5);
  expect(screen.getByText("共 11 条")).toBeVisible();
  expect(screen.queryByText("组6")).toBeNull();
  expect(screen.queryByText("组11")).toBeNull();
  fireEvent.click(document.querySelector(".ant-pagination-next button")!);
  expect(screen.getByText("组6")).toBeVisible();
  fireEvent.click(screen.getByText("3", { selector: ".ant-pagination-item a" }));
  expect(grantedRows()).toHaveLength(1);
  const last = screen.getByRole("checkbox", { name: "组11" });
  expect(change).not.toHaveBeenCalled();
  if (scope === "all") {
    expect(last).toBeDisabled();
    expect(last).toBeChecked();
    expect(last.closest("tr")).toHaveTextContent("可使用");
  } else {
    expect(last).toBeEnabled();
    expect(last).not.toBeChecked();
  }
});

describe("resource grant dialog", () => {
  it.each(["kb", "aidp_kb", "agent", "mcp", "skill", "model"] as const)(
    "uses five rows and numbered pages for %s grants",
    async (resourceType) => {
      await show(
        <ResourceGrantDialog
          resourceType={resourceType}
          config={resourceType === "model" ? MODEL_CONFIG : KB_CONFIG}
          groups={pageGroups.slice(0, 6)}
          initial={{ scope: "groups", items: [] }}
          readOnly={false}
          onCancel={vi.fn()}
          onConfirm={vi.fn()}
        />
      );
      await waitFor(() => expect(screen.getByRole("dialog")).toBeVisible());
      expect(grantedRows()).toHaveLength(5);
      expect(screen.getByText("5条/页")).toBeVisible();
      expect(screen.getByRole("spinbutton", { name: "跳转页码" })).toBeEnabled();
      fireEvent.click(screen.getByText("2", { selector: ".ant-pagination-item a" }));
      expect(grantedRows()).toHaveLength(1);
      expect(screen.getByText("组6")).toBeVisible();
      fireEvent.change(screen.getByPlaceholderText("搜索用户组"), {
        target: { value: "组1" },
      });
      expect(screen.getByText("组1")).toBeVisible();
      expect(document.querySelector(".ant-pagination")).toBeNull();
    }
  );

  const groups = Array.from({ length: 25 }, (_, i) => ({
    group_id: i + 1,
    group_name: `${i < 14 ? "医疗" : "其他"}${i + 1}`,
  }));
  const nextPage = () =>
    fireEvent.click(document.querySelector(".ant-pagination-next button")!);
  const shiftCheck = (name: string) =>
    fireEvent.click(screen.getByRole("checkbox", { name }), { shiftKey: true });

  async function openPagedDialog(rows: Group[] = groups) {
    const onConfirm = vi.fn();
    await show(
      <ResourceGrantDialog
        config={MODEL_CONFIG}
        groups={rows}
        initial={{ scope: "groups", items: [granted(11, "use", "医疗11")] }}
        readOnly={false}
        onCancel={vi.fn()}
        onConfirm={onConfirm}
      />
    );
    await waitFor(() => expect(screen.getByRole("dialog")).toBeVisible());
    return () => {
      fireEvent.click(screen.getByRole("button", { name: label("确定") }));
      return toGrantPayload(onConfirm.mock.calls[0][0]).items
        .map((item) => item.group_id)
        .sort((a, b) => a - b);
    };
  }

  it("keeps selected groups when jumping and changing the page size", async () => {
    const save = await openPagedDialog(groups.slice(0, 15));
    const input = screen.getByRole("spinbutton", { name: "跳转页码" });
    const jump = screen.getByRole("button", { name: label("跳转") });
    expect(jump).toBeDisabled();
    check("医疗1");
    fireEvent.change(input, { target: { value: "3" } });
    fireEvent.click(jump);
    expect(screen.getByRole("checkbox", { name: "医疗11" })).toBeChecked();
    expect(jump).toBeDisabled();

    async function resize(size: number) {
      fireEvent.mouseDown(screen.getByRole("combobox", { name: "每页条数" }));
      fireEvent.click(await screen.findByText(`${size}条/页`, {
        selector: ".ant-select-item-option-content",
      }));
    }
    await resize(20);
    expect(grantedRows()).toHaveLength(15);
    await resize(10);
    expect(grantedRows()).toHaveLength(10);
    expect(screen.getByRole("checkbox", { name: "医疗1" })).toBeChecked();
    fireEvent.change(input, { target: { value: "2" } });
    fireEvent.keyDown(input, { key: "Enter", code: "Enter", keyCode: 13 });
    expect(grantedRows()).toHaveLength(5);
    check("其他15");
    expect(save()).toEqual([1, 11, 15]);
  });

  it("resets the Shift range on page changes and preserves same-page ranges", async () => {
    const save = await openPagedDialog();
    nextPage();
    check("医疗8");
    shiftCheck("医疗10");
    nextPage();
    shiftCheck("医疗12");
    expect(save()).toEqual([8, 9, 10, 11, 12]);
  });

  it("starts and clears a multi-page search on page one without extending a stale range", async () => {
    const save = await openPagedDialog();
    check("医疗1");
    fireEvent.click(screen.getByText("4", { selector: ".ant-pagination-item a" }));
    check("其他20");
    const search = screen.getByPlaceholderText("搜索用户组");
    fireEvent.change(search, { target: { value: "医疗" } });
    expect(screen.getByText("医疗1")).toBeVisible();
    shiftCheck("医疗2");
    nextPage();
    nextPage();
    expect(grantedRows()).toHaveLength(4);
    fireEvent.change(search, { target: { value: "" } });
    expect(screen.getByText("医疗1")).toBeVisible();
    expect(save()).toEqual([1, 2, 11, 20]);
  });

  it("forgets the Shift range when collapsing a group changes row positions", async () => {
    const save = await openPagedDialog(
      groups.map((group) =>
        group.group_id === 2 ? { ...group, parent_group_id: 1 } : group
      )
    );
    check("医疗5");
    fireEvent.click(screen.getByRole("button", { name: "收起 医疗1" }));
    shiftCheck("医疗3");
    expect(save()).toEqual([3, 5, 11]);
  });

  it("selects and clears all pages including collapsed groups without replacing existing actions", async () => {
    const onConfirm = vi.fn();
    await show(
      <ResourceGrantDialog
        config={KB_CONFIG}
        groups={pageGroups.map((group) =>
          group.group_id === 2 ? { ...group, parent_group_id: 1 } : group
        )}
        initial={{ scope: "groups", items: [granted(11, "edit")] }}
        readOnly={false}
        onCancel={vi.fn()}
        onConfirm={onConfirm}
      />
    );
    await waitFor(() => expect(screen.getByRole("dialog")).toBeVisible());
    const header = () =>
      screen.getByRole("checkbox", { name: "全选 11 个用户组" });
    expect(header()).toBePartiallyChecked();
    fireEvent.click(screen.getByRole("button", { name: "收起 组1" }));
    fireEvent.click(header());
    expect(screen.getByText("已选择 11 个用户组")).toBeVisible();
    nextPage();
    expect(header()).toBeChecked();
    expect(selectedGroups()).toHaveLength(5);
    check("组10");
    expect(header()).toBePartiallyChecked();
    fireEvent.click(header());
    fireEvent.click(screen.getByRole("button", { name: label("确定") }));
    const payload = toGrantPayload(onConfirm.mock.calls[0][0]);
    expect(payload.scope).toBe("groups");
    expect(payload.items.sort((a, b) => a.group_id - b.group_id)).toEqual(
      pageGroups.map(({ group_id }) => ({
        group_id,
        action: group_id === 11 ? "edit" : "view",
      }))
    );
    fireEvent.click(header());
    expect(screen.getByText("已选择 0 个用户组")).toBeVisible();
    expect(header()).not.toBeChecked();
  });

  it("toggles only matching groups across pages and disables select-all for no matches", async () => {
    const save = await openPagedDialog();
    const search = screen.getByPlaceholderText("搜索用户组");
    fireEvent.change(search, { target: { value: "其他" } });
    const matches = () =>
      screen.getByRole("checkbox", { name: "全选匹配的 11 个用户组" });
    expect(matches()).not.toBePartiallyChecked();
    fireEvent.click(matches());
    expect(screen.getByText("已选择 12 个用户组")).toBeVisible();
    nextPage();
    expect(matches()).toBeChecked();
    fireEvent.click(matches());
    expect(screen.getByText("已选择 1 个用户组")).toBeVisible();
    fireEvent.change(search, { target: { value: "无匹配" } });
    expect(
      screen.getByRole("checkbox", { name: "全选匹配的 0 个用户组" })
    ).toBeDisabled();
    expect(save()).toEqual([11]);
  });

  it.each(["zh", "en"] as const)(
    "explains who retains model access with no group selected in %s",
    async (language) => {
      const messages = (language === "zh" ? zh : en).resourceGrant;
      await show(
        <ResourceGrantDialog
          config={MODEL_CONFIG}
          groups={GROUPS}
          initial={{ scope: "groups", items: [] }}
          readOnly={false}
          onCancel={vi.fn()}
          onConfirm={vi.fn()}
        />,
        language
      );
      expect(
        screen.getByRole("radio", { name: messages.tenantPublic })
      ).not.toBeChecked();
      expect(screen.getByText(messages.modelEmptyHelp)).toBeInTheDocument();
      expect(screen.queryByText(messages.empty)).toBeNull();
      check("内科");
      expect(
        screen.getByRole("checkbox", { name: "内科" }).closest("tr")
      ).toHaveTextContent(messages.actions.use);
    }
  );

  it("previews everyone as locked use grants without creating group selections", async () => {
    const editable = { readOnly: false, onCancel: vi.fn(), onConfirm: vi.fn() };
    const model = await show(
      <ResourceGrantDialog
        config={MODEL_CONFIG}
        groups={GROUPS}
        initial={{ scope: "all", items: [] }}
        {...editable}
      />
    );
    expect(screen.getByRole("radio", { name: "租户内公开" })).toBeChecked();
    expect(screen.getByText("指定用户组")).toBeInTheDocument();
    expect(
      screen.getByRole("columnheader", { name: "权限" })
    ).toBeInTheDocument();
    expect(screen.getAllByRole("checkbox")).toHaveLength(GROUPS.length + 1);
    for (const box of screen.getAllByRole("checkbox")) {
      expect(box).toBeChecked();
      expect(box).toBeDisabled();
    }
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByPlaceholderText("搜索用户组")).toBeNull();
    expect(screen.queryByText("批量设置")).toBeNull();
    expect(screen.getAllByText("可使用")).toHaveLength(GROUPS.length);
    expect(grantedRows().every((row) => row?.includes("可使用"))).toBe(true);
    await waitFor(() =>
      expect(screen.getByText(zh.resourceGrant.everyoneHint)).toBeVisible()
    );
    fireEvent.click(screen.getByRole("radio", { name: "指定用户组" }));
    expect(selectedGroups()).toHaveLength(0);
    check("内科");
    expect(
      screen.getByRole("checkbox", { name: "心血管内科" })
    ).not.toBeChecked();
    fireEvent.click(screen.getByRole("radio", { name: "租户内公开" }));
    expect(selectedGroups()).toHaveLength(GROUPS.length);
    fireEvent.click(screen.getByRole("radio", { name: "指定用户组" }));
    expect(selectedGroups()).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: label("确定") }));
    expect(toGrantPayload(editable.onConfirm.mock.calls[0][0])).toEqual({
      scope: "groups",
      items: [{ group_id: 2, action: "use" }],
    });
    model.unmount();

    await show(
      <ResourceGrantDialog
        config={KB_CONFIG}
        groups={GROUPS}
        initial={{ scope: "groups", items: [] }}
        {...editable}
      />
    );
    expect(screen.queryByText("授权范围")).not.toBeInTheDocument();
    expect(screen.getByText(zh.resourceGrant.empty)).toBeInTheDocument();
    expect(
      screen.getByRole("columnheader", { name: "权限" })
    ).toBeInTheDocument();
    expect(screen.getByText("医务科")).toBeInTheDocument();
    expect(screen.getAllByText("呼吸内科")).toHaveLength(2);
  });

  it.each(["kb", "agent", "mcp", "skill"] as const)(
    "keeps the %s tenant preview separate from explicit group edits",
    async (resourceType) => {
      const onConfirm = vi.fn();
      await show(
        <ResourceGrantDialog
          resourceName="Example"
          config={{
            ...KB_CONFIG,
            resource_type: resourceType,
            scopes: [GROUPS_SCOPE, ALL_SCOPE],
          }}
          groups={GROUPS}
          initial={{ scope: "groups", items: [granted(2, "edit", "内科")] }}
          readOnly={false}
          onCancel={vi.fn()}
          onConfirm={onConfirm}
        />
      );
      const choose = (name: string) =>
        fireEvent.click(screen.getByRole("radio", { name }));
      choose("租户内公开");
      expect(selectedGroups()).toHaveLength(GROUPS.length);
      for (const box of screen.getAllByRole("checkbox")) {
        expect(box).toBeDisabled();
        expect(box).toBeChecked();
      }
      expect(grantedRows().every((row) => row?.includes("可查看"))).toBe(true);
      expect(screen.queryByRole("combobox")).toBeNull();
      expect(screen.queryByText("批量设置")).toBeNull();
      choose("私有");
      expect(screen.queryByRole("checkbox")).toBeNull();
      choose("指定用户组");
      expect(selectedGroups()).toHaveLength(1);
      expect(rowPermissions()).toEqual(["可编辑"]);
      check("内科");
      expect(
        screen.getByRole("button", { name: label("保存") })
      ).toBeDisabled();
      choose("租户内公开");
      fireEvent.click(screen.getByRole("button", { name: label("保存") }));
      expect(toGrantPayload(onConfirm.mock.calls[0][0])).toEqual({
        scope: "all",
        items: [],
      });
    }
  );

  it("selects only the parent until the subgroup shortcut is used", async () => {
    const onConfirm = vi.fn();
    await show(
      <ResourceGrantDialog
        config={KB_CONFIG}
        groups={GROUPS}
        initial={{ scope: "groups", items: [] }}
        readOnly={false}
        onCancel={vi.fn()}
        onConfirm={onConfirm}
      />
    );

    check("内科");
    expect(selectedGroups()).toHaveLength(1);
    expect(screen.getByRole("checkbox", { name: "内科" })).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "心血管内科" })
    ).not.toBeChecked();
    const node = screen.getByText("内科").closest("tr")!;
    const shortcut = within(node).getByRole("button", {
      name: "同时选中下级组",
    });
    expect(shortcut.textContent).toBe("");
    fireEvent.focus(shortcut);
    expect(await screen.findByRole("tooltip")).toHaveTextContent(
      "同时选中下级组"
    );
    fireEvent.click(shortcut);
    expect(selectedGroups()).toHaveLength(4);
    expect(
      screen.getByTitle("内科 / 心血管内科 / 呼吸内科")
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: label("确定") }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    const [draft] = onConfirm.mock.calls[0] as [GrantDraft];
    expect(draft.scope).toBe("groups");
    expect(draft.items.map((item) => item.group_id)).toEqual([2, 3, 4, 5]);
    expect(draft.items.every((item) => item.action === "view")).toBe(true);
    expect(draft.items.at(-1)?.group_path).toBe("内科 / 心血管内科 / 呼吸内科");
    expect(mocks.getResourceGrants).not.toHaveBeenCalled();
    expect(mocks.getGroupGrants).not.toHaveBeenCalled();
  });

  it("preserves existing actions and allows each group to be unchecked independently", async () => {
    const onConfirm = vi.fn();
    await show(
      <ResourceGrantDialog
        config={KB_CONFIG}
        groups={GROUPS}
        initial={{ scope: "groups", items: [granted(3, "edit", "心血管内科")] }}
        readOnly={false}
        onCancel={vi.fn()}
        onConfirm={onConfirm}
      />
    );
    expect(selectedGroups()).toHaveLength(1);
    check("内科");
    expect(selectedGroups()).toHaveLength(2);
    check("内科");
    expect(selectedGroups()).toHaveLength(1);
    check("内科");
    fireEvent.click(screen.getByRole("button", { name: label("确定") }));
    expect(toGrantPayload(onConfirm.mock.calls[0][0]).items).toEqual([
      { group_id: 3, action: "edit" },
      { group_id: 2, action: "view" },
    ]);
  });

  it("allows separate permissions and offers the same bulk action as creation", async () => {
    const onConfirm = vi.fn();
    const initial: GrantDraft = {
      scope: "groups",
      items: [granted(1, "view", "医务科"), granted(2, "view", "内科")],
    };
    await show(
      <ResourceGrantDialog
        config={KB_CONFIG}
        groups={GROUPS}
        initial={initial}
        readOnly={false}
        onCancel={vi.fn()}
        onConfirm={onConfirm}
      />
    );
    expect(selectedGroups()).toHaveLength(2);
    expect(screen.getByRole("button", { name: "批量设置" })).toBeEnabled();
    expect(screen.getAllByRole("combobox")).toHaveLength(2);
    expect(rowPermissions()).toEqual(["可查看", "可查看"]);
    fireEvent.mouseDown(screen.getByRole("combobox", { name: "医务科的权限" }));
    fireEvent.click(await screen.findByText("可编辑"));
    expect(rowPermissions()).toEqual(["可编辑", "可查看"]);
    fireEvent.click(screen.getByRole("button", { name: label("确定") }));
    const [draft] = onConfirm.mock.calls[0] as [GrantDraft];
    expect(draft.items.map((item) => item.action)).toEqual(["edit", "view"]);
  });

  it("keeps every setting unchanged for a viewer", async () => {
    const initial: GrantDraft = {
      scope: "groups",
      items: [granted(2, "edit", "内科")],
    };
    const onConfirm = vi.fn();
    await show(
      <ResourceGrantDialog
        config={KB_CONFIG}
        groups={GROUPS}
        initial={initial}
        readOnly
        onCancel={vi.fn()}
        onConfirm={onConfirm}
      />
    );
    expect(screen.getByText("可编辑")).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: label("移除") })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "同时选中下级组" })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: label("确定") })
    ).not.toBeInTheDocument();
    expect(selectedGroups()).toHaveLength(1);
    for (const box of screen.getAllByRole("checkbox"))
      expect(box).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: label("关闭") }));
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("narrows a stored tenant-wide grant to groups without offering the way back", async () => {
    const onConfirm = vi.fn();
    // The grant was stored while the resource still offered the tenant-wide
    // scope; its options now only offer groups and default to "view".
    const initial: GrantDraft = { scope: "all", items: [], action: "edit" };
    await show(
      <ResourceGrantDialog
        config={KB_CONFIG}
        groups={GROUPS}
        initial={initial}
        readOnly={false}
        onCancel={vi.fn()}
        onConfirm={onConfirm}
      />
    );

    // The stored action is shown, not the default action of the resource.
    expect(screen.getByText("租户内公开（可编辑）")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "租户内公开" })).toBeChecked();
    fireEvent.click(screen.getByRole("radio", { name: "指定用户组" }));

    // The tenant-wide scope is offered only while the draft still is tenant-wide.
    expect(
      screen.queryByRole("radio", { name: "租户内公开" })
    ).not.toBeInTheDocument();
    expect(screen.queryByText("授权范围")).not.toBeInTheDocument();
    check("内科");
    fireEvent.click(screen.getByRole("button", { name: label("确定") }));

    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(toGrantPayload(onConfirm.mock.calls[0][0])).toEqual({
      scope: "groups",
      items: [{ group_id: 2, action: "view" }],
    });
  });

  it("keeps a tenant-wide grant and its action when it is confirmed unchanged", async () => {
    const onConfirm = vi.fn();
    await show(
      <ResourceGrantDialog
        config={KB_CONFIG}
        groups={GROUPS}
        initial={{ scope: "all", items: [], action: "edit" }}
        readOnly={false}
        onCancel={vi.fn()}
        onConfirm={onConfirm}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: label("确定") }));

    expect(onConfirm).toHaveBeenCalledWith({
      scope: "all",
      items: [],
      action: "edit",
    });
  });

  it("does not let a viewer narrow a tenant-wide grant", async () => {
    await show(
      <ResourceGrantDialog
        config={KB_CONFIG}
        groups={GROUPS}
        initial={{ scope: "all", items: [], action: "edit" }}
        readOnly
        onCancel={vi.fn()}
        onConfirm={vi.fn()}
      />
    );

    expect(screen.getByRole("radio", { name: "租户内公开" })).toBeDisabled();
    expect(screen.getByRole("radio", { name: "指定用户组" })).toBeDisabled();
  });
});

const SUMMARY_CASES: [
  string,
  GrantDraft | undefined,
  GrantResourceType,
  GrantConfig,
  string,
][] = [
  ["nothing granted yet", undefined, "kb", KB_CONFIG, "未授权，仅自己可用"],
  [
    "no group granted",
    { scope: "groups", items: [] },
    "kb",
    KB_CONFIG,
    "未授权，仅自己可用",
  ],
  [
    "a model for everyone",
    { scope: "all", items: [] },
    "model",
    MODEL_CONFIG,
    "租户内公开（可使用）",
  ],
  [
    "an editable resource for everyone",
    { scope: "all", items: [] },
    "kb",
    EDIT_FOR_EVERYONE_CONFIG,
    "租户内公开（可编辑）",
  ],
  [
    "a tenant-wide grant that was loaded with its own action",
    { scope: "all", items: [], action: "use" },
    "kb",
    KB_CONFIG,
    "租户内公开（可使用）",
  ],
  [
    "a new model that starts as everyone",
    undefined,
    "model",
    MODEL_CONFIG,
    "租户内公开（可使用）",
  ],
  [
    "one group",
    { scope: "groups", items: [granted(2, "edit", "内科")] },
    "kb",
    KB_CONFIG,
    "已授权 1 个用户组：内科（可编辑 1 个，可查看 0 个）",
  ],
  [
    "a resource with a single action",
    {
      scope: "groups",
      items: [granted(2, "use", "内科"), granted(1, "use", "医务科")],
    },
    "model",
    MODEL_CONFIG,
    "已授权 2 个用户组：内科、医务科",
  ],
];

describe("personal knowledge base access", () => {
  const kb = { id: "kb1", name: "Test", source: "nexent", permission: "CREATOR" } as KnowledgeBase;

  it.each([403, ErrorCode.FORBIDDEN])("explains lost access without offering a retry for %s", async (code) => {
    mocks.getResourceGrants.mockRejectedValue(new ApiError(code, "Forbidden"));
    await show(
      <KnowledgeBaseAccessCard
        knowledgeBase={{ ...kb, permission: "EDIT" }}
        onChange={vi.fn()}
      />
    );
    expect(await screen.findByText(zh.resourceGrant.knowledgeAccessLost)).toBeVisible();
    expect(screen.queryByRole("button", { name: zh.resourceGrant.retry })).toBeNull();
  });

  it.each(["CREATOR", "EDIT"] as const)("restores private access for %s after an autosave failure and allows retry", async (permission) => {
    mocks.updateKnowledgeBase.mockClear();
    mocks.getGrantConfig.mockResolvedValue(KB_CONFIG);
    mocks.fetchGroupTree.mockResolvedValue(GROUPS);
    mocks.getResourceGrants.mockResolvedValue({ scope: "groups", items: [] });
    mocks.updateKnowledgeBase.mockRejectedValueOnce(new Error("failed")).mockResolvedValue(undefined);
    await show(
      <App>
        <KnowledgeBaseAccessCard knowledgeBase={{ ...kb, permission }} onChange={vi.fn()} />
      </App>
    );
    expect(await screen.findByRole("radio", { name: "私有" })).toBeChecked();
    fireEvent.click(screen.getByRole("radio", { name: "指定用户组" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "内科" }));
    expect(screen.queryByRole("button", { name: "保存权限" })).toBeNull();
    await waitFor(() => expect(mocks.updateKnowledgeBase).toHaveBeenCalledWith("kb1", {
      grant: { scope: "groups", items: [{ group_id: 2, action: "view" }] },
    }));
    expect(await screen.findByText("保存授权失败，请重试")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "私有" })).toBeChecked();
    fireEvent.click(screen.getByRole("radio", { name: "指定用户组" }));
    expect(mocks.updateKnowledgeBase).toHaveBeenCalledTimes(1);
    fireEvent.click(await screen.findByRole("checkbox", { name: "内科" }));
    expect(await screen.findByText("授权已保存")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "内科" })).toBeChecked();
    expect(mocks.updateKnowledgeBase).toHaveBeenCalledTimes(2);
  });

  it.each(["READ_ONLY", ""])("hides sharing when permission is %s", async (permission) => {
    await show(
      <KnowledgeBaseAccessCard knowledgeBase={{ ...kb, permission }} onChange={vi.fn()} />
    );
    expect(screen.queryByRole("radio", { name: "指定用户组" })).toBeNull();
    expect(mocks.getResourceGrants).not.toHaveBeenCalled();
  });
});

it.each([
  [true, [], "租户内公开"],
  [false, [], "私有"],
  [true, [granted(2, "edit", "内科")], "指定用户组"],
] as const)("shows skill access for official=%s with %j as %s", async (official, items, expected) => {
  mocks.getGrantConfig.mockResolvedValue({ ...KB_CONFIG, scopes: [GROUPS_SCOPE, ALL_SCOPE] });
  mocks.fetchGroupTree.mockResolvedValue(GROUPS);
  mocks.getResourceGrants.mockResolvedValue({
    scope: "groups",
    items,
    can_manage_grants: true,
  });
  const save = vi.fn();
  await show(
    <ResourceGrantAction
      resourceType="skill"
      isOfficialSkill={official}
      resourceId="7"
      name="example"
      tenantId="tenant-a"
      onSave={save}
      onSaved={vi.fn()}
    />
  );
  fireEvent.click(screen.getByRole("button", { name: "设置授权" }));
  expect(await screen.findByRole("radio", { name: expected })).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: label("保存") }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(save).not.toHaveBeenCalled();
});

describe("resource grant summary", () => {
  it.each(SUMMARY_CASES)(
    "describes %s",
    async (_, draft, resourceType, config, expected) => {
      mocks.getGrantConfig.mockResolvedValue(config);
      await show(
        <ResourceGrantField
          resourceType={resourceType}
          tenantId="tenant-a"
          value={draft}
          onChange={vi.fn()}
          help="提示"
        />
      );

      expect(await screen.findByText(expected)).toBeVisible();
      expect(screen.getByText("提示")).toBeVisible();
      expect(screen.getByRole("button", { name: "设置授权" })).toBeEnabled();
    }
  );

  it("names three of four groups and counts both permissions", async () => {
    mocks.getGrantConfig.mockResolvedValue(KB_CONFIG);
    const draft: GrantDraft = {
      scope: "groups",
      items: [
        granted(2, "edit", "内科"),
        granted(3, "view", "心血管内科"),
        granted(1, "edit", "医务科"),
        granted(9, "view", "外科"),
      ],
    };
    await show(
      <ResourceGrantField resourceType="kb" tenantId="tenant-a" value={draft} />
    );

    expect(
      await screen.findByText(
        "已授权 4 个用户组：内科、心血管内科、医务科 等（可编辑 2 个，可查看 2 个）"
      )
    ).toBeVisible();
    // Without a change handler the summary is for viewers only.
    expect(screen.getByRole("button", { name: "查看授权" })).toBeEnabled();
  });

  it.each([
    [false, "查看授权"],
    [true, "设置授权"],
  ])("uses the skill grant-management decision %s", async (canManage, text) => {
    mocks.getGrantConfig.mockResolvedValue(KB_CONFIG);
    mocks.getResourceGrants.mockResolvedValue({
      scope: "groups",
      items: [granted(2, "edit", "内科")],
      can_manage_grants: canManage,
    } satisfies GrantDraft);
    await show(
      <ResourceGrantField
        resourceType="skill"
        resourceId="7"
        tenantId="tenant-a"
        onChange={vi.fn()}
      />
    );

    await waitFor(() =>
      expect(screen.getByRole("button", { name: text })).toBeEnabled()
    );
    expect(mocks.getResourceGrants).toHaveBeenCalledWith("skill", "7");
  });

  it.each([
    [
      1,
      ["Cardiology"],
      "Access granted to 1 group: Cardiology (1 can edit, 0 can view)",
    ],
    [
      2,
      ["Cardiology", "Surgery"],
      "Access granted to 2 groups: Cardiology, Surgery (2 can edit, 0 can view)",
    ],
  ])(
    "uses the English plural form for %i group(s)",
    async (_, names, expected) => {
      mocks.getGrantConfig.mockResolvedValue(KB_CONFIG);
      await show(
        <ResourceGrantField
          resourceType="kb"
          tenantId="tenant-a"
          value={{
            scope: "groups",
            items: names.map((group_name, index) =>
              granted(index + 1, "edit", group_name)
            ),
          }}
          onChange={vi.fn()}
        />,
        "en"
      );

      expect(await screen.findByText(expected)).toBeVisible();
      expect(screen.getByRole("button", { name: "Set access" })).toBeEnabled();
    }
  );

  it.each(["kb", "aidp_kb"] as const)("records an ordinary user's confirmed %s grant in the form", async (resourceType) => {
    mocks.getGrantConfig.mockResolvedValue(KB_CONFIG);
    mocks.fetchGroupTree.mockResolvedValue(GROUPS);
    const onChange = vi.fn();
    function Form() {
      const [grant, setGrant] = useState<GrantDraft>();
      return (
        <ResourceGrantField
          resourceType={resourceType}
          tenantId="tenant-a"
          value={grant}
          onChange={(next) => {
            setGrant(next);
            onChange(next);
          }}
        />
      );
    }
    await show(<Form />);

    expect(await screen.findByText("未授权，仅自己可用")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "设置授权" }));
    await screen.findByRole("checkbox", { name: "内科" });
    check("内科");
    fireEvent.click(screen.getByRole("button", { name: label("确定") }));

    // The summary follows at once and nothing was stored or reloaded.
    // A group that is newly granted gets the default permission of the resource.
    expect(
      await screen.findByText(
        "已授权 1 个用户组：内科（可编辑 0 个，可查看 1 个）"
      )
    ).toBeVisible();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(mocks.getResourceGrants).not.toHaveBeenCalled();
    expect(mocks.getGroupGrants).not.toHaveBeenCalled();
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(toGrantPayload(onChange.mock.calls[0][0])).toEqual({
      scope: "groups",
      items: [{ group_id: 2, action: "view" }],
    });
  });

  it("reloads a saved grant that could not be loaded when the settings are opened", async () => {
    mocks.getGrantConfig.mockResolvedValue(KB_CONFIG);
    mocks.fetchGroupTree.mockResolvedValue(GROUPS);
    mocks.getResourceGrants.mockRejectedValue(new Error("unavailable"));
    await show(
      <ResourceGrantField
        resourceType="kb"
        resourceId="handbook"
        tenantId="tenant-a"
        onChange={vi.fn()}
      />
    );

    expect(await screen.findByText("加载授权信息失败")).toBeVisible();
    expect(mocks.getResourceGrants).toHaveBeenCalledWith("kb", "handbook");

    mocks.getResourceGrants.mockResolvedValue({
      scope: "groups",
      items: [granted(2, "edit", "内科")],
    });
    // Opening the settings loads the grant again instead of showing an empty draft.
    fireEvent.click(screen.getByRole("button", { name: "设置授权" }));

    expect(
      await screen.findByText(
        "已授权 1 个用户组：内科（可编辑 1 个，可查看 0 个）"
      )
    ).toBeVisible();
    expect(await screen.findByRole("checkbox", { name: "内科" })).toBeChecked();
    expect(selectedGroups()).toHaveLength(1);
    expect(mocks.getResourceGrants).toHaveBeenCalledTimes(2);
  });

  it("offers a retry inside the settings while the group tree cannot be loaded", async () => {
    mocks.getGrantConfig.mockResolvedValue(KB_CONFIG);
    mocks.fetchGroupTree.mockRejectedValue(new Error("unavailable"));
    await show(
      <ResourceGrantField
        resourceType="kb"
        tenantId="tenant-a"
        onChange={vi.fn()}
      />
    );
    expect(await screen.findByText("未授权，仅自己可用")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "设置授权" }));

    expect(await screen.findByText("加载授权信息失败")).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    mocks.fetchGroupTree.mockResolvedValue(GROUPS);
    fireEvent.click(screen.getByRole("button", { name: label("重试") }));

    expect(await screen.findByRole("checkbox", {name:"内科"})).toBeEnabled();
    expect(mocks.fetchGroupTree).toHaveBeenCalledTimes(2);
  });
});

describe("resources granted to a group", () => {
  const filter = (name: RegExp) =>
    screen.getByRole("button", { name, pressed: true });
  const section = (name: RegExp, expanded = true) =>
    screen.getByRole("button", { name, expanded });
  const goTo = (page: string) =>
    fireEvent.click(
      screen.getByText(page, { selector: ".ant-pagination-item a" })
    );
  const agents = Array.from({ length: 12 }, (_, index) => ({
    resource_type: "agent",
    resource_id: String(index),
    resource_name: `Agent ${index + 1}`,
    action: "view",
  }));
  const skills = agents.slice(0, 5).map((item, index) => ({
    ...item,
    resource_type: "skill",
    resource_name: `Skill ${index + 1}`,
    action: "edit",
  }));

  it("previews five grants per type and lets each type collapse independently", async () => {
    mocks.getGroupGrants.mockResolvedValue([...skills, ...agents]);
    await show(<GroupResourceGrants tenantId="tenant-a" groupId={7} />);
    await screen.findByText("Agent 1");
    expect(
      screen.getAllByRole("columnheader").map((node) => node.textContent)
    ).toEqual(["名称", "权限"]);
    expect(filter(/全部\s*17/)).toBeVisible();
    expect(screen.getByText("Agent 5")).toAppearBefore(
      screen.getByText("Skill 1")
    );
    expect(screen.queryByText("Agent 6")).toBeNull();
    expect(screen.getByText("Skill 5")).toBeVisible();
    expect(screen.queryByText(/查看全部.*技能/)).toBeNull();
    fireEvent.click(section(/智能体\s*12/));
    expect(screen.queryByText("Agent 1")).toBeNull();
    expect(screen.queryByText(/查看全部.*智能体/)).toBeNull();
    expect(screen.getByText("Skill 1")).toBeVisible();
    fireEvent.click(section(/技能\s*5/));
    fireEvent.click(section(/智能体\s*12/, false));
    expect(screen.getByText("Agent 1")).toBeVisible();
    expect(screen.queryByText("Skill 1")).toBeNull();
    expect(mocks.getGroupGrants).toHaveBeenCalledOnce();
  });

  it("opens the selected type, searches across pages and resets the view for another group", async () => {
    mocks.getGroupGrants
      .mockResolvedValueOnce([...agents, ...skills])
      .mockResolvedValueOnce(skills);
    function Panel() {
      const [id, setId] = useState(7);
      return (
        <>
          <button onClick={() => setId(8)}>Switch group</button>
          <GroupResourceGrants tenantId="tenant-a" groupId={id} />
        </>
      );
    }
    await show(<Panel />);
    fireEvent.click(
      await screen.findByRole("button", { name: /查看全部 12 个智能体/ })
    );
    expect(filter(/智能体\s*12/)).toBeVisible();
    expect(grantedRows()).toHaveLength(10);
    expect(screen.queryByText("Skill 1")).toBeNull();
    goTo("2");
    expect(grantedRows()).toEqual(["Agent 11可查看", "Agent 12可查看"]);
    const search = screen.getByPlaceholderText("搜索资源名称");
    fireEvent.change(search, { target: { value: "  aGEnt  " } });
    expect(grantedRows()[0]).toBe("Agent 1可查看");
    fireEvent.change(search, { target: { value: "1" } });
    expect(filter(/智能体\s*4/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /全部\s*5/ }));
    expect(screen.getByText("Agent 11")).toBeVisible();
    expect(screen.getByText("Skill 1")).toBeVisible();
    fireEvent.change(search, { target: { value: "可编辑" } });
    expect(screen.getByText("没有匹配的资源")).toBeVisible();
    fireEvent.change(search, { target: { value: "" } });
    fireEvent.click(
      screen.getByRole("button", { name: /智能体\s*12/, pressed: false })
    );
    fireEvent.change(search, { target: { value: "Agent" } });
    goTo("2");
    expect(mocks.getGroupGrants).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByText("Switch group"));
    expect(await screen.findByText("Skill 1")).toBeVisible();
    expect(screen.getByPlaceholderText("搜索资源名称")).toHaveValue("");
    expect(filter(/全部\s*5/)).toBeVisible();
    expect(section(/技能\s*5/)).toBeVisible();
    expect(mocks.getGroupGrants).toHaveBeenLastCalledWith("tenant-a", 8);
  });

  it("paginates a single type at 10, 20 and 50 rows without losing permissions", async () => {
    mocks.getGroupGrants.mockResolvedValue(
      Array.from({ length: 23 }, (_, index) => ({
        resource_type: "model",
        resource_id: String(index),
        resource_name: `Model ${index + 1}`,
        action: "use",
      }))
    );
    await show(<GroupResourceGrants tenantId="tenant-a" groupId={7} />);
    expect(await screen.findByText("Model 1")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /查看全部 23 个模型/ }));
    for (const size of [20, 50, 10]) {
      fireEvent.mouseDown(screen.getByRole("combobox"));
      fireEvent.click(
        await screen.findByText(`${size} / page`, {
          selector: ".ant-select-item-option-content",
        })
      );
      const count = Math.min(23, size);
      await waitFor(() => expect(grantedRows()).toHaveLength(count));
      expect(grantedRows().at(-1)).toBe(`Model ${count}可使用`);
    }
    expect(mocks.getGroupGrants).toHaveBeenCalledOnce();
  });

  it("groups interleaved grants by type and preserves each name and permission", async () => {
    mocks.getGroupGrants.mockResolvedValue([
      {
        resource_type: "agent",
        resource_id: "7",
        resource_name: "First",
        action: "edit",
      },
      {
        resource_type: "model",
        resource_id: "7",
        resource_name: "Chat",
        action: "use",
      },
      {
        resource_type: "agent",
        resource_id: "8",
        resource_name: "Second",
        action: "view",
      },
    ]);
    await show(<GroupResourceGrants tenantId="tenant-a" groupId={7} />);
    expect(await screen.findByText("First")).toBeVisible();
    expect(grantedRows()).toEqual([
      "智能体2",
      "First可编辑",
      "Second可查看",
      "模型1",
      "Chat可使用",
    ]);
    expect(section(/智能体\s*2/)).toBeVisible();
  });

  it("lists each granted resource with its type, name and permission", async () => {
    mocks.getGroupGrants.mockResolvedValue([
      {
        resource_type: "kb",
        resource_id: "handbook",
        resource_name: "Handbook",
        action: "edit",
      },
      {
        resource_type: "agent",
        resource_id: "7",
        resource_name: "Helper",
        action: "view",
      },
    ]);
    await show(<GroupResourceGrants tenantId="tenant-a" groupId={7} />);

    expect(await screen.findByText("Helper")).toBeVisible();
    expect(grantedRows()).toEqual([
      "智能体1",
      "Helper可查看",
      "知识库1",
      "Handbook可编辑",
    ]);
    expect(screen.getByText("可编辑")).toBeVisible();
    expect(screen.getByText("可查看")).toBeVisible();
    expect(mocks.getGroupGrants).toHaveBeenCalledWith("tenant-a", 7);
  });

  it("offers a retry when the list cannot be loaded", async () => {
    mocks.getGroupGrants.mockRejectedValue(new Error("unavailable"));
    await show(<GroupResourceGrants tenantId="tenant-a" groupId={7} />);

    expect(await screen.findByText("加载授权信息失败")).toBeVisible();

    mocks.getGroupGrants.mockResolvedValue([]);
    fireEvent.click(screen.getByRole("button", { name: label("重试") }));
    expect(await screen.findByText("暂无授权给本组的资源")).toBeVisible();
  });
});
