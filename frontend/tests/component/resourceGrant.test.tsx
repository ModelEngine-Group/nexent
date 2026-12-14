// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createInstance } from "i18next";
import { useState, type ReactElement } from "react";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { beforeEach, describe, expect, it, vi } from "vitest";
import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";
import { GroupResourceGrants } from "@/components/common/resource-grant/GroupResourceGrants";
import { ResourceGrantDialog } from "@/components/common/resource-grant/ResourceGrantDialog";
import { ResourceGrantField } from "@/components/common/resource-grant/ResourceGrantField";
import { toGrantPayload } from "@/services/resourceGrantService";
import type { Group } from "@/services/groupService";
import type {
  GrantConfig,
  GrantDraft,
  GrantResourceType,
  GrantRow,
} from "@/types/resourceGrant";

const mocks = vi.hoisted(() => ({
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
  useAuthorizationContext: () => ({ user: undefined }),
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
  name_zh: "所有人",
  name_en: "Everyone",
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

function tree() {
  return within(screen.getByRole("tree"));
}

// jsdom does not run antd's opening animation, so a dialog is asserted by its content
// rather than by visibility. antd only renders the nodes of the expanded levels.
async function findTree() {
  return within(await screen.findByRole("tree"));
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
  const node = tree().getByText(groupName).closest(".ant-tree-treenode")!;
  fireEvent.click(node.querySelector(".ant-tree-checkbox")!);
}

describe("resource grant dialog", () => {
  it("shows the scope row and the permission column only when the options offer a choice", async () => {
    const editable = { readOnly: false, onCancel: vi.fn(), onConfirm: vi.fn() };
    const model = await show(
      <ResourceGrantDialog
        config={MODEL_CONFIG}
        groups={GROUPS}
        initial={{ scope: "all", items: [] }}
        {...editable}
      />
    );
    expect(screen.getByText("所有人")).toBeInTheDocument();
    expect(screen.getByText("指定的用户组")).toBeInTheDocument();
    expect(
      screen.queryByRole("columnheader", { name: "权限" })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("tree")).not.toBeInTheDocument();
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
    expect(
      screen.getByRole("columnheader", { name: "权限" })
    ).toBeInTheDocument();
    // The first level is expanded, deeper levels start collapsed.
    expect(tree().getByText("医务科")).toBeInTheDocument();
    expect(tree().getAllByText("呼吸内科")).toHaveLength(1);
  });

  it("grants only the checked group until all of its subgroups are included", async () => {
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
    expect(grantedRows()).toHaveLength(1);
    expect(grantedRows()[0]).toContain("内科");
    // A check of one group never grants its subgroups by itself.
    expect(tree().getAllByText("呼吸内科")).toHaveLength(1);

    const node = tree()
      .getByText("内科")
      .closest<HTMLElement>('[role="treeitem"]')!;
    fireEvent.click(
      within(node).getByRole("button", { name: "同时选中下级组" })
    );
    expect(grantedRows()).toHaveLength(4);
    expect(grantedRows().at(-1)).toContain("内科 / 心血管内科 / 呼吸内科");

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

  it("applies one permission to the selected rows", async () => {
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
    const boxes = document.querySelectorAll<HTMLInputElement>(
      ".ant-table-tbody .ant-table-row input[type=checkbox]"
    );
    expect(rowPermissions()).toEqual(["可查看", "可查看"]);
    fireEvent.click(boxes[0]!);
    fireEvent.click(boxes[1]!);
    // antd opens a select on mouse down, not on click.
    fireEvent.mouseDown(screen.getByRole("combobox", { name: "批量设置权限" }));
    fireEvent.click(await screen.findByText("可编辑"));
    fireEvent.click(screen.getByRole("button", { name: label("应用") }));

    expect(rowPermissions()).toEqual(["可编辑", "可编辑"]);
    fireEvent.click(screen.getByRole("button", { name: label("确定") }));
    const [draft] = onConfirm.mock.calls[0] as [GrantDraft];
    expect(draft.items.map((item) => item.action)).toEqual(["edit", "edit"]);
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
    const checkboxes = document.querySelectorAll(".ant-tree-checkbox");
    expect(checkboxes.length).toBeGreaterThan(0);
    expect(
      [...checkboxes].every((checkbox) =>
        checkbox.classList.contains("ant-tree-checkbox-disabled")
      )
    ).toBe(true);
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
    expect(screen.getByText("所有人可编辑")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "所有人" })).toBeChecked();
    fireEvent.click(screen.getByRole("radio", { name: "指定的用户组" }));

    // The tenant-wide scope is offered only while the draft still is tenant-wide.
    expect(
      screen.queryByRole("radio", { name: "所有人" })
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

    expect(screen.getByRole("radio", { name: "所有人" })).toBeDisabled();
    expect(screen.getByRole("radio", { name: "指定的用户组" })).toBeDisabled();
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
    "所有人可用",
  ],
  [
    "an editable resource for everyone",
    { scope: "all", items: [] },
    "kb",
    EDIT_FOR_EVERYONE_CONFIG,
    "所有人可编辑",
  ],
  [
    "a tenant-wide grant that was loaded with its own action",
    { scope: "all", items: [], action: "use" },
    "kb",
    KB_CONFIG,
    "所有人可用",
  ],
  [
    "a new model that starts as everyone",
    undefined,
    "model",
    MODEL_CONFIG,
    "所有人可用",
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

  it("only records the confirmed grant in the form", async () => {
    mocks.getGrantConfig.mockResolvedValue(KB_CONFIG);
    mocks.fetchGroupTree.mockResolvedValue(GROUPS);
    const onChange = vi.fn();
    function Form() {
      const [grant, setGrant] = useState<GrantDraft>();
      return (
        <ResourceGrantField
          resourceType="kb"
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
    await findTree();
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
    expect(grantedRows()).toEqual([expect.stringContaining("内科")]);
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
    expect(screen.queryByRole("tree")).not.toBeInTheDocument();
    mocks.fetchGroupTree.mockResolvedValue(GROUPS);
    fireEvent.click(screen.getByRole("button", { name: label("重试") }));

    expect((await findTree()).getByText("内科")).toBeInTheDocument();
    expect(mocks.fetchGroupTree).toHaveBeenCalledTimes(2);
  });
});

describe("resources granted to a group", () => {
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
      expect.stringContaining("知识库"),
      expect.stringContaining("智能体"),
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
