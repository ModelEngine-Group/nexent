// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App } from "antd";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import RoleList from "@/app/resource-manage/components/resources/RoleList";
import MenuPreview from "@/app/resource-manage/components/resources/role/MenuPreview";
import PermissionSelector from "@/app/resource-manage/components/resources/role/PermissionSelector";
import {
  RoleEmptyState,
  RoleErrorState,
  RoleLoadingState,
} from "@/app/resource-manage/components/resources/role/RoleStateViews";
import {
  createEmptyDraft,
  type RoleDraft,
} from "@/app/resource-manage/components/resources/role/roleConstants";
import {
  missingDependencies,
  restoreDraftTabs,
  setDraftPermissions,
  setDraftTabHidden,
  toggleDraftMenu,
  toggleDraftPermission,
} from "@/app/resource-manage/components/resources/role/roleDraft";
import { buildCatalogIndex } from "@/app/resource-manage/components/resources/role/roleUtils";
import { useMenuPreview } from "@/app/resource-manage/components/resources/role/useMenuPreview";
import * as roleService from "@/services/roleService";
import type {
  PermissionAction,
  PermissionPage,
  RoleDetail,
  RoleSummary,
} from "@/services/roleService";
import type { User } from "@/services/userService";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: "zh" },
  }),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({
    enableAidpKnowledge: false,
    enableInvitation: true,
    isSpeedMode: false,
  }),
}));
vi.mock("@/services/roleService", () => ({
  listRoles: vi.fn(),
  getRoleDetail: vi.fn(),
  getRoleOptions: vi.fn(),
  getPermissionCatalog: vi.fn(),
  createRole: vi.fn(),
  updateRole: vi.fn(),
  deleteRole: vi.fn(),
  getRoleUsers: vi.fn(),
  bindRoleUsers: vi.fn(),
  unbindRoleUser: vi.fn(),
}));
vi.mock("@/services/userService", () => ({ listUsers: vi.fn() }));
vi.mock("@/hooks/group/useGroupTree", () => ({
  useGroupTree: () => ({
    flat: [
      {
        group_id: 7,
        group_name: "研发部",
        parent_group_id: null,
        group_path: "/7/",
        user_count: 1,
      },
    ],
    isError: false,
  }),
}));

const ACTIONS: PermissionAction[] = [
  { code: "view", name_zh: "查看", name_en: "View" },
  { code: "create", name_zh: "新建", name_en: "Create" },
  { code: "use", name_zh: "使用", name_en: "Use" },
];

function point(resource: string, action: string, requires?: string[]) {
  return {
    code: `${resource}:${action}`,
    name_zh: `${resource} ${action}`,
    name_en: `${resource} ${action}`,
    description_zh: `${resource}:${action} 说明`,
    description_en: `${resource}:${action} description`,
    requires,
  };
}

function resource(
  key: string,
  nameZh: string,
  nameEn: string,
  points: ReturnType<typeof point>[]
) {
  return {
    key,
    name_zh: nameZh,
    name_en: nameEn,
    description_zh: "",
    description_en: "",
    points,
  };
}

const CATALOG: PermissionPage[] = [
  {
    key: "resource",
    name_zh: "资源管理",
    name_en: "Resource Management",
    route: "/resource-manage",
    fixed: false,
    resources: [
      resource("user", "用户管理", "User Management", [
        point("user", "view"),
        point("user", "create", ["user:view"]),
      ]),
      resource("group", "用户组", "Groups", [point("group", "view")]),
    ],
  },
  {
    key: "model",
    name_zh: "模型配置",
    name_en: "Model Settings",
    route: "/models",
    fixed: false,
    resources: [
      resource("model", "模型管理", "Models", [
        point("model", "view"),
        point("model", "use"),
      ]),
    ],
  },
  {
    key: "kb",
    name_zh: "知识库配置",
    name_en: "Knowledge Base",
    route: "/knowledges",
    fixed: false,
    resources: [
      resource("kb", "知识库", "Knowledge Base", [
        point("kb", "view"),
        point("kb", "create", ["kb:view", "model:use"]),
      ]),
    ],
  },
  {
    key: "memory",
    name_zh: "记忆配置",
    name_en: "Memory",
    route: "/memory",
    fixed: true,
    resources: [
      resource("mem.tenant", "记忆", "Memory", [point("mem.tenant", "view")]),
    ],
  },
];

const ROLES: RoleSummary[] = [
  {
    role_id: "ADMIN",
    role_name: "Admin",
    description: "系统管理员",
    is_builtin: true,
    user_count: 2,
    create_time: "2026-01-01T08:00:00",
    update_time: "2026-02-01T08:00:00",
  },
  {
    role_id: "R1001",
    role_name: "审计员",
    description: "只读审计",
    is_builtin: false,
    user_count: 3,
    create_time: "2026-01-05T08:00:00",
    update_time: "2026-02-05T08:00:00",
  },
];

const DETAILS: Record<string, RoleDetail> = {
  ADMIN: {
    ...ROLES[0],
    permissions: [],
    menus: [],
    hidden_tabs: [],
    simplified: true,
  },
  R1001: {
    ...ROLES[1],
    permissions: ["user:view"],
    menus: ["/resource-manage"],
    hidden_tabs: [],
  },
};

const MEMBER = {
  user_id: "u1",
  email: "a@x.test",
  roles: ["R1001", "ADMIN"],
  group_ids: [7],
  role_names: { R1001: "审计员" },
};
const CANDIDATE: User = {
  id: "u2",
  username: "b",
  email: "b@x.test",
  role: "USER",
  roles: ["USER"],
  group_ids: [8],
};

const index = buildCatalogIndex(CATALOG);
const noop = () => undefined;

beforeEach(() => {
  vi.mocked(roleService.listRoles).mockImplementation(
    async (_tenant, options) => {
      const all =
        options?.roleType === "custom"
          ? ROLES.filter((role) => !role.is_builtin)
          : ROLES;
      return { data: all, total: all.length };
    }
  );
  vi.mocked(roleService.getPermissionCatalog).mockResolvedValue({
    pages: CATALOG,
    actions: ACTIONS,
  });
  vi.mocked(roleService.getRoleOptions).mockResolvedValue(ROLES);
  vi.mocked(roleService.getRoleDetail).mockImplementation(
    async (roleId) => DETAILS[roleId]
  );
  vi.mocked(roleService.getRoleUsers).mockResolvedValue({
    data: [MEMBER],
    total: 1,
  });
  vi.mocked(roleService.createRole).mockResolvedValue({} as RoleDetail);
  vi.mocked(roleService.updateRole).mockResolvedValue({} as RoleDetail);
  vi.mocked(roleService.deleteRole).mockResolvedValue(undefined);
  vi.mocked(roleService.bindRoleUsers).mockResolvedValue({
    bound: ["u2"],
    skipped: [],
    failed: [],
  });
  vi.mocked(roleService.unbindRoleUser).mockResolvedValue(undefined);
  vi.mocked(listUsers).mockResolvedValue({ users: [CANDIDATE], total: 1 });
});

import { listUsers } from "@/services/userService";

/**
 * Role queries walk the whole antd table; the first one in a test pays for
 * jsdom parsing the injected styles, so it needs more than the 1s default.
 */
function findButton(options: Parameters<typeof screen.findByRole>[1]) {
  return screen.findByRole("button", options, { timeout: 5000 });
}

function renderRoleList(readOnly = false) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={client}>
      <App>
        <RoleList tenantId="tenant-1" readOnly={readOnly} />
      </App>
    </QueryClientProvider>
  );
  return { ...view, client };
}

describe("role draft rules", () => {
  it("auto-selects a required dependency and opens the menu of its page", () => {
    const { draft, added } = toggleDraftPermission(
      createEmptyDraft(),
      "user:create",
      true,
      index
    );
    expect([...draft.permissions].sort()).toEqual(["user:create", "user:view"]);
    expect(added).toContain("user:view");
    expect([...draft.menus]).toEqual(["/resource-manage"]);
  });

  it("refuses to remove a dependency its dependent still needs", () => {
    const first = toggleDraftPermission(
      createEmptyDraft(),
      "user:create",
      true,
      index
    ).draft;
    const second = toggleDraftPermission(first, "user:view", false, index);
    expect([...second.draft.permissions].sort()).toEqual([
      "user:create",
      "user:view",
    ]);
    expect(second.added).toEqual([]);
    expect(missingDependencies(second.draft.permissions, index)).toEqual([]);
    expect([...second.draft.menus]).toEqual(["/resource-manage"]);
    // Removing the dependent first frees the dependency.
    const third = toggleDraftPermission(
      second.draft,
      "user:create",
      false,
      index
    );
    const fourth = toggleDraftPermission(
      third.draft,
      "user:view",
      false,
      index
    );
    expect([...fourth.draft.permissions]).toEqual([]);
  });

  it("full_scope widens scope without forcing the edit action", () => {
    const catalogWithScope: PermissionPage[] = CATALOG.map((page) =>
      page.key === "kb"
        ? {
            ...page,
            resources: page.resources.map((resource) => ({
              ...resource,
              points: [
                ...resource.points,
                point("kb", "full_scope", ["kb:view"]),
              ],
            })),
          }
        : page
    );
    const scopedIndex = buildCatalogIndex(catalogWithScope);
    const { draft, added } = toggleDraftPermission(
      createEmptyDraft(),
      "kb:full_scope",
      true,
      scopedIndex
    );
    expect([...draft.permissions].sort()).toEqual(["kb:full_scope", "kb:view"]);
    expect(added).toContain("kb:view");
    expect(draft.permissions.has("kb:edit")).toBe(false);
  });

  it("does not open the model menu when a cross-resource dependency is pulled in", () => {
    const { draft, added } = toggleDraftPermission(
      createEmptyDraft(),
      "kb:create",
      true,
      index
    );
    expect(added).toContain("model:use");
    expect([...draft.permissions].sort()).toEqual([
      "kb:create",
      "kb:view",
      "model:use",
    ]);
    // Only the knowledge page opens; model:use is a capability only.
    expect([...draft.menus]).toEqual(["/knowledges"]);
  });

  it("does not open a menu for a use-only point", () => {
    const { draft } = toggleDraftPermission(
      createEmptyDraft(),
      "model:use",
      true,
      index
    );
    expect([...draft.permissions]).toEqual(["model:use"]);
    expect(draft.menus.size).toBe(0);
  });

  it("clears in bulk without touching menus of other pages", () => {
    const both = setDraftPermissions(
      createEmptyDraft(),
      ["user:view", "model:view"],
      true,
      index
    ).draft;
    expect([...both.menus].sort()).toEqual(["/models", "/resource-manage"]);
    const cleared = setDraftPermissions(
      both,
      ["user:view"],
      false,
      index
    ).draft;
    expect([...cleared.permissions]).toEqual(["model:view"]);
    expect([...cleared.menus]).toEqual(["/models"]);
  });

  it("hides and restores single tabs independently of the menu", () => {
    let draft = createEmptyDraft();
    draft = toggleDraftMenu(draft, "/resource-manage", true);
    draft = setDraftTabHidden(draft, "resource.users", true);
    draft = setDraftTabHidden(draft, "resource.groups", true);
    expect([...draft.hiddenTabs].sort()).toEqual([
      "resource.groups",
      "resource.users",
    ]);
    draft = restoreDraftTabs(draft, ["resource.users"]);
    expect([...draft.hiddenTabs]).toEqual(["resource.groups"]);
    expect([...draft.menus]).toEqual(["/resource-manage"]);
  });
});

function renderSelector(
  overrides: Partial<React.ComponentProps<typeof PermissionSelector>> = {}
) {
  const onToggle = vi.fn();
  const onBulk = vi.fn();
  const view = render(
    <PermissionSelector
      catalog={CATALOG}
      actions={ACTIONS}
      index={index}
      permissions={new Set(["user:view"])}
      editable
      activePageKey={null}
      onActivePageChange={noop}
      onToggle={onToggle}
      onBulk={onBulk}
      {...overrides}
    />
  );
  return { ...view, onToggle, onBulk };
}

describe("PermissionSelector", () => {
  it("renders one card per menu and a checkbox per resource and action", () => {
    renderSelector();
    expect(
      screen.getByRole("checkbox", { name: "用户管理 · 查看" })
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "用户管理 · 新建" })
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "用户组 · 查看" })
    ).not.toBeChecked();
    // A single-resource page is named after its menu.
    expect(
      screen.getByRole("checkbox", { name: "模型配置 · 查看" })
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "记忆配置 · 查看" })
    ).not.toBeChecked();
    expect(
      screen.queryByRole("checkbox", { name: "用户管理 · 使用" })
    ).toBeNull();
    expect(
      screen.getByRole("checkbox", { name: "资源管理 · common.selectAll" })
    ).toHaveAttribute("aria-checked", "mixed");
  });

  it("reports a single toggle and a whole-menu toggle", () => {
    const { onToggle, onBulk } = renderSelector();
    fireEvent.click(screen.getByRole("checkbox", { name: "用户管理 · 新建" }));
    expect(onToggle).toHaveBeenCalledWith("user:create", true);
    fireEvent.click(
      screen.getByRole("checkbox", { name: "模型配置 · common.selectAll" })
    );
    expect(onBulk).toHaveBeenCalledWith(["model:view", "model:use"], true);
  });

  it("locks a required dependency while its dependent stays selected", async () => {
    const { container } = renderSelector({
      permissions: new Set(["user:create", "user:view"]),
    });
    const view = screen.getByRole("checkbox", { name: "用户管理 · 查看" });
    expect(view).toBeChecked();
    expect(view).toBeDisabled();
    expect(container.querySelector("span[class*='lockMark']")).not.toBeNull();
    fireEvent.mouseEnter(view);
    expect(
      await screen.findByText("tenantResources.roles.lockedDependency")
    ).toHaveAttribute("role", "tooltip");
    // The dependent itself stays editable.
    expect(
      screen.getByRole("checkbox", { name: "用户管理 · 新建" })
    ).not.toBeDisabled();
  });

  it("explains the scope column and summarizes the widened actions", () => {
    const catalogWithScope: PermissionPage[] = CATALOG.map((page) =>
      page.key === "kb"
        ? {
            ...page,
            resources: page.resources.map((resource) => ({
              ...resource,
              points: [
                ...resource.points,
                point("kb", "edit", ["kb:view"]),
                point("kb", "full_scope", ["kb:view"]),
              ],
            })),
          }
        : page
    );
    const actionsWithScope: PermissionAction[] = [
      ...ACTIONS,
      { code: "edit", name_zh: "编辑", name_en: "Edit" },
      { code: "full_scope", name_zh: "全租户", name_en: "Tenant-wide" },
    ];
    render(
      <PermissionSelector
        catalog={catalogWithScope}
        actions={actionsWithScope}
        index={buildCatalogIndex(catalogWithScope)}
        permissions={new Set(["kb:view", "kb:edit", "kb:full_scope"])}
        editable
        activePageKey={null}
        onActivePageChange={noop}
        onToggle={vi.fn()}
        onBulk={vi.fn()}
      />
    );
    // The scope header carries an explanatory tooltip affordance.
    expect(document.querySelector("span[class*='scopeInfo']")).not.toBeNull();
    // The card summarizes which actions are widened tenant-wide.
    expect(
      screen.getByText("tenantResources.roles.scopeNote")
    ).toBeInTheDocument();
  });

  it("disables every control in read-only mode", () => {
    const { onToggle } = renderSelector({ editable: false });
    const checkbox = screen.getByRole("checkbox", { name: "用户管理 · 新建" });
    expect(checkbox).toBeDisabled();
    fireEvent.click(checkbox);
    expect(onToggle).not.toHaveBeenCalled();
  });
});

function PreviewHarness({ editable = true }: { editable?: boolean }) {
  const [draft, setDraft] = useState<RoleDraft>(() => ({
    ...createEmptyDraft(),
    permissions: new Set(["user:view"]),
    menus: new Set(["/resource-manage"]),
  }));
  const { menus, hiddenMenus } = useMenuPreview(CATALOG, draft, null, {
    enableAidpKnowledge: false,
    enableInvitation: true,
    isSpeedMode: false,
  });
  return (
    <MenuPreview
      menus={menus}
      hiddenMenus={hiddenMenus}
      editable={editable}
      activePageKey={null}
      onToggleMenu={(page, checked) =>
        setDraft((current) => toggleDraftMenu(current, page.route, checked))
      }
      onSetTabHidden={(id, hidden) =>
        setDraft((current) => setDraftTabHidden(current, id, hidden))
      }
      onRestoreTabs={(ids) =>
        setDraft((current) => restoreDraftTabs(current, ids))
      }
    />
  );
}

describe("MenuPreview", () => {
  it("lists the fixed menus, the enabled menu and the tabs its permissions open", () => {
    render(<PreviewHarness />);
    expect(
      screen.getByText("tenantResources.roles.previewFixed.workbench")
    ).toBeVisible();
    expect(screen.getByText("资源管理")).toBeVisible();
    expect(screen.getByText("记忆配置")).toBeVisible();
    expect(screen.getByText("tenantResources.tabs.users")).toBeVisible();
    expect(screen.queryByText("tenantResources.tabs.groups")).toBeNull();
    expect(screen.queryByText("tenantResources.roles.hiddenMenus")).toBeNull();
  });

  it("hides a single tab and restores it from the hidden zone", () => {
    render(<PreviewHarness />);
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.roles.hideMenu 资源管理 / tenantResources.tabs.users",
      })
    );
    // The tab leaves the visible list and moves into the restore zone.
    expect(
      screen.queryByRole("button", {
        name: "tenantResources.roles.hideMenu 资源管理 / tenantResources.tabs.users",
      })
    ).toBeNull();
    expect(screen.getByText("tenantResources.roles.hiddenMenus")).toBeVisible();
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.roles.restoreMenu 资源管理 / tenantResources.tabs.users",
      })
    );
    expect(screen.getByText("tenantResources.tabs.users")).toBeVisible();
    expect(screen.queryByText("tenantResources.roles.hiddenMenus")).toBeNull();
  });

  it("hides a whole menu and restores it", () => {
    render(<PreviewHarness />);
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.roles.hideMenu 资源管理",
      })
    );
    expect(screen.queryByText("tenantResources.tabs.users")).toBeNull();
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.roles.restoreMenu 资源管理",
      })
    );
    expect(screen.getByText("tenantResources.tabs.users")).toBeVisible();
  });

  it("offers no hide or restore control in read-only mode", () => {
    render(<PreviewHarness editable={false} />);
    expect(
      screen.getByText("tenantResources.roles.menuPreviewReadOnly")
    ).toBeVisible();
    expect(screen.queryByRole("button", { name: /hideMenu/ })).toBeNull();
  });
});

describe("role state views", () => {
  it("renders designed empty, filtered, error and loading states", () => {
    const { unmount } = render(<RoleEmptyState />);
    expect(screen.getByText("tenantResources.roles.emptyTitle")).toBeVisible();
    unmount();

    const filtered = render(<RoleEmptyState filtered />);
    expect(
      screen.getByText("tenantResources.roles.emptyFilteredTitle")
    ).toBeVisible();
    filtered.unmount();

    const onRetry = vi.fn();
    render(<RoleErrorState onRetry={onRetry} />);
    fireEvent.click(screen.getByRole("button", { name: "common.retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("announces the loading skeleton", () => {
    render(<RoleLoadingState />);
    expect(
      screen.getByRole("status", { name: "common.loading" })
    ).toBeVisible();
  });
});

describe("RoleList", () => {
  it("shows the loading skeleton, not the empty state, before the first page arrives", async () => {
    renderRoleList();
    expect(
      screen.getByRole("status", { name: "common.loading" })
    ).toBeInTheDocument();
    expect(screen.queryByText("tenantResources.roles.emptyTitle")).toBeNull();
    expect(await screen.findByText("审计员")).toBeVisible();
  });

  it("lists roles and restricts built-in roles to viewing", async () => {
    renderRoleList();
    expect(await screen.findByText("审计员")).toBeVisible();
    expect(
      screen.getByText("tenantResources.roles.builtin.admin")
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "3" })).toBeVisible();
    expect(screen.getAllByRole("button", { name: "common.edit" })).toHaveLength(
      1
    );
    expect(
      screen.getAllByRole("button", { name: "common.delete" })
    ).toHaveLength(1);
    expect(
      screen.getAllByRole("button", { name: "tenantResources.roles.copy" })
    ).toHaveLength(1);
    expect(
      screen.getAllByRole("button", { name: "tenantResources.roles.bindUsers" })
    ).toHaveLength(1);
  });

  it("hides create and row actions in read-only mode", async () => {
    renderRoleList(true);
    expect(await screen.findByText("审计员")).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "tenantResources.roles.create" })
    ).toBeNull();
    expect(screen.queryByRole("button", { name: "common.edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "common.delete" })).toBeNull();
    expect(screen.getByRole("button", { name: "3" })).toBeVisible();
  });

  it("opens the member list from the member count, filters it by group and unbinds", async () => {
    renderRoleList();
    await screen.findByText("审计员");
    fireEvent.click(screen.getByRole("button", { name: "3" }));
    expect(await screen.findByText("a@x.test")).toBeVisible();
    expect(roleService.getRoleUsers).toHaveBeenCalledWith(
      "R1001",
      "tenant-1",
      1,
      10,
      []
    );

    // The member table's group filter is the last header trigger on screen.
    const triggers = [
      ...document.querySelectorAll(".ant-table-filter-trigger"),
    ].filter((trigger) => !trigger.closest('[aria-hidden="true"]'));
    fireEvent.click(triggers[triggers.length - 1]);
    const groupOption = (await screen.findAllByText("研发部"))
      .map((label) => label.closest(".ant-dropdown-menu-item"))
      .find(Boolean)!;
    fireEvent.click(groupOption.querySelector(".ant-checkbox-input")!);
    fireEvent.click(screen.getByRole("button", { name: "OK" }));
    await waitFor(() =>
      expect(roleService.getRoleUsers).toHaveBeenCalledWith(
        "R1001",
        "tenant-1",
        1,
        10,
        [7]
      )
    );

    fireEvent.click(
      await findButton({ name: "tenantResources.roles.unbindUser" })
    );
    await waitFor(() =>
      expect(roleService.unbindRoleUser).toHaveBeenCalledWith(
        "R1001",
        "tenant-1",
        "u1"
      )
    );
  });

  it("searches by role name and filters by role type through the header", async () => {
    renderRoleList();
    await screen.findByText("审计员");
    fireEvent.change(
      screen.getByPlaceholderText("tenantResources.roles.search"),
      {
        target: { value: "审计" },
      }
    );
    fireEvent.keyDown(
      screen.getByPlaceholderText("tenantResources.roles.search"),
      {
        key: "Enter",
      }
    );
    await waitFor(() =>
      expect(
        vi
          .mocked(roleService.listRoles)
          .mock.calls.some(
            ([, options]) =>
              options?.search === "审计" && options?.pageSize === 10
          )
      ).toBe(true)
    );

    const typeTrigger = [
      ...document.querySelectorAll(".ant-table-filter-trigger"),
    ].find((trigger) => !trigger.closest('[aria-hidden="true"]'))!;
    fireEvent.click(typeTrigger);
    const customOption = (
      await screen.findByText("tenantResources.roles.customRole")
    ).closest(".ant-dropdown-menu-item")!;
    fireEvent.click(customOption.querySelector(".ant-radio-input")!);
    // Choosing the option only records it; the filter applies when the dropdown closes.
    fireEvent.mouseDown(document.body);
    await waitFor(() =>
      expect(
        vi
          .mocked(roleService.listRoles)
          .mock.calls.some(
            ([, options]) =>
              options?.roleType === "custom" && options?.pageSize === 10
          )
      ).toBe(true)
    );
  });

  it("creates a role in two steps with dependencies, a hidden tab and a bound user", async () => {
    renderRoleList();
    fireEvent.click(await findButton({ name: "tenantResources.roles.create" }));

    fireEvent.change(
      await screen.findByLabelText(/tenantResources\.roles\.name/),
      {
        target: { value: "运维审计" },
      }
    );
    fireEvent.click(screen.getByRole("checkbox", { name: "用户管理 · 新建" }));
    // The required dependency is selected automatically.
    expect(
      screen.getByRole("checkbox", { name: "用户管理 · 查看" })
    ).toBeChecked();
    const preview = screen.getByLabelText("tenantResources.roles.menuPreview");
    expect(within(preview).getByText("资源管理")).toBeVisible();

    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.roles.hideMenu 资源管理 / tenantResources.tabs.users",
      })
    );
    expect(screen.getByText("tenantResources.roles.hiddenMenus")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "common.next" }));
    const candidateRow = (await screen.findByText("b@x.test")).closest("tr")!;
    fireEvent.click(within(candidateRow).getByRole("checkbox"));

    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.roles.createSubmit" })
    );
    await waitFor(() =>
      expect(roleService.createRole).toHaveBeenCalledWith(
        expect.objectContaining({
          tenant_id: "tenant-1",
          role_name: "运维审计",
          permissions: expect.arrayContaining(["user:create", "user:view"]),
          menus: expect.arrayContaining(["/resource-manage", "/memory"]),
          hidden_tabs: ["resource.users"],
          user_ids: ["u2"],
        })
      )
    );
  }, 90000);

  it("rejects an empty role name", async () => {
    renderRoleList();
    fireEvent.click(await findButton({ name: "tenantResources.roles.create" }));
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.roles.createSubmit" })
    );
    expect(
      await screen.findByText("tenantResources.roles.nameRequired")
    ).toBeVisible();
    expect(roleService.createRole).not.toHaveBeenCalled();
  });

  it("keeps the dependency checked when the user tries to uncheck it", async () => {
    renderRoleList();
    fireEvent.click(await findButton({ name: "tenantResources.roles.create" }));
    fireEvent.change(
      await screen.findByLabelText(/tenantResources\.roles\.name/),
      { target: { value: "锁依赖" } }
    );
    fireEvent.click(screen.getByRole("checkbox", { name: "用户管理 · 新建" }));
    const view = screen.getByRole("checkbox", { name: "用户管理 · 查看" });
    expect(view).toBeChecked();
    expect(view).toBeDisabled();
    fireEvent.click(view);
    expect(view).toBeChecked();
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.roles.createSubmit" })
    );
    await waitFor(() =>
      expect(roleService.createRole).toHaveBeenCalledWith(
        expect.objectContaining({
          role_name: "锁依赖",
          permissions: expect.arrayContaining(["user:create", "user:view"]),
        })
      )
    );
  });

  it("edits a custom role and saves the draft", async () => {
    renderRoleList();
    await screen.findByText("审计员");
    fireEvent.click(screen.getByRole("button", { name: "common.edit" }));
    expect(await screen.findByDisplayValue("审计员")).toBeVisible();
    expect(
      screen.getByRole("checkbox", { name: "用户管理 · 查看" })
    ).toBeChecked();
    fireEvent.click(screen.getByRole("checkbox", { name: "用户组 · 查看" }));
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() =>
      expect(roleService.updateRole).toHaveBeenCalledWith(
        "R1001",
        expect.objectContaining({
          tenant_id: "tenant-1",
          role_name: "审计员",
          permissions: expect.arrayContaining(["user:view", "group:view"]),
          menus: expect.arrayContaining(["/resource-manage"]),
        })
      )
    );
  });

  it("opens a built-in role read-only", async () => {
    renderRoleList();
    fireEvent.click(
      await findButton({ name: "tenantResources.roles.builtin.admin" })
    );
    expect(
      await screen.findByText("tenantResources.roles.viewTitle")
    ).toBeVisible();
    expect(
      screen.getByText("tenantResources.roles.simplifiedHint")
    ).toBeVisible();
    expect(screen.queryByRole("button", { name: "common.save" })).toBeNull();
    expect(
      screen.queryByRole("checkbox", { name: "用户管理 · 查看" })
    ).toBeNull();
    // View shares the edit layout: the name field is present but disabled.
    expect(
      screen.getByLabelText(/tenantResources\.roles\.name/)
    ).toBeDisabled();
  });

  it("copies a role into a new draft", async () => {
    renderRoleList();
    fireEvent.click(await findButton({ name: "tenantResources.roles.copy" }));
    expect(
      await screen.findByDisplayValue(
        "审计员 - tenantResources.roles.copySuffix"
      )
    ).toBeVisible();
    expect(
      screen.getByRole("checkbox", { name: "用户管理 · 查看" })
    ).toBeChecked();
    expect(roleService.createRole).not.toHaveBeenCalled();
  });

  it("opens the member list when a role in use cannot be deleted", async () => {
    vi.mocked(roleService.deleteRole).mockRejectedValueOnce(
      new Error("Role is in use and cannot be deleted")
    );
    renderRoleList();
    await screen.findByText("审计员");
    fireEvent.click(screen.getByRole("button", { name: "common.delete" }));
    fireEvent.click(await findButton({ name: "common.confirm" }));
    expect(
      await screen.findByText("tenantResources.roles.inUse")
    ).toBeVisible();
    expect(await screen.findByText("a@x.test")).toBeVisible();
  });

  it("binds users to a role and then shows its members", async () => {
    renderRoleList();
    fireEvent.click(
      await findButton({ name: "tenantResources.roles.bindUsers" })
    );
    const candidateRow = (await screen.findByText("b@x.test")).closest("tr")!;
    fireEvent.click(within(candidateRow).getByRole("checkbox"));
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.roles.bindSubmit" })
    );
    await waitFor(() =>
      expect(roleService.bindRoleUsers).toHaveBeenCalledWith(
        "R1001",
        "tenant-1",
        ["u2"]
      )
    );
    expect(await screen.findByText("a@x.test")).toBeVisible();
  });

  it("keeps the selection and the bind drawer open when binding fails", async () => {
    vi.mocked(roleService.bindRoleUsers).mockRejectedValueOnce(
      new Error("boom")
    );
    renderRoleList();
    fireEvent.click(
      await findButton({ name: "tenantResources.roles.bindUsers" })
    );
    const candidateRow = (await screen.findByText("b@x.test")).closest("tr")!;
    fireEvent.click(within(candidateRow).getByRole("checkbox"));
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.roles.bindSubmit" })
    );
    expect(await screen.findByText("boom")).toBeInTheDocument();
    // The picker stays open with the selection so the user can retry.
    expect(
      screen.getByRole("button", { name: "tenantResources.roles.bindSubmit" })
    ).toBeEnabled();
    expect(screen.queryByText("a@x.test")).toBeNull();
  });

  it("shows the error state with a retry when the list fails", async () => {
    vi.mocked(roleService.listRoles).mockRejectedValue(new Error("boom"));
    renderRoleList();
    expect(
      await screen.findByText("tenantResources.roles.errorTitle")
    ).toBeVisible();
    vi.mocked(roleService.listRoles).mockImplementation(async () => ({
      data: ROLES,
      total: ROLES.length,
    }));
    fireEvent.click(screen.getByRole("button", { name: "common.retry" }));
    expect(await screen.findByText("审计员")).toBeVisible();
  });
});
