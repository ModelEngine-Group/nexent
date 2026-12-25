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
  permissionsForSave,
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
vi.mock("@/hooks/auth/useUserDisplayName", () => ({
  useUserDisplayName: () => (_cas: string | null | undefined, fallback: string) =>
    fallback,
}));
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

const MARKET_CATALOG: PermissionPage[] = [
  {
    key: "agent",
    name_zh: "智能体配置",
    name_en: "Agent Settings",
    route: "/agents",
    fixed: false,
    resources: [
      resource("agent", "智能体", "Agents", [point("agent", "view")]),
    ],
  },
  {
    key: "repository",
    name_zh: "资源仓库",
    name_en: "Resource Repository",
    route: "/resource-space",
    fixed: false,
    resources: [
      resource("agent_market", "智能体", "Agents", [
        point("agent_market", "view"),
        point("agent_market", "create", ["agent_market:view", "agent:view"]),
      ]),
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
    permissions: ["user:view", "user:create", "group:view"],
    menus: ["/resource-manage", "/models"],
    hidden_tabs: [],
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
  display_name: "审计一号",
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

  it("refuses to remove a prerequisite a real operation still needs", () => {
    const first = toggleDraftPermission(
      createEmptyDraft(),
      "user:create",
      true,
      index
    ).draft;
    const second = toggleDraftPermission(first, "user:view", false, index);
    // user:create genuinely needs user:view, so view stays locked on.
    expect([...second.draft.permissions].sort()).toEqual([
      "user:create",
      "user:view",
    ]);
    expect(second.added).toEqual([]);
    expect([...second.draft.menus]).toEqual(["/resource-manage"]);
    // Removing the dependent first frees the prerequisite.
    const third = toggleDraftPermission(first, "user:create", false, index);
    const fourth = toggleDraftPermission(
      third.draft,
      "user:view",
      false,
      index
    );
    expect([...fourth.draft.permissions]).toEqual([]);
  });

  it("does not let the 全部范围 toggle lock the view point", () => {
    const catalogWithScope: PermissionPage[] = CATALOG.map((page) =>
      page.key === "resource"
        ? {
            ...page,
            resources: page.resources.map((resource) =>
              resource.key === "user"
                ? {
                    ...resource,
                    // Only view + the toggle: no real operation depends on
                    // view, mirroring the resource-management rows.
                    points: [
                      point("user", "view"),
                      point("user", "full_scope", ["user:view"]),
                    ],
                  }
                : resource
            ),
          }
        : page
    );
    const scopedIndex = buildCatalogIndex(catalogWithScope);
    const first = toggleDraftPermission(
      createEmptyDraft(),
      "user:full_scope",
      true,
      scopedIndex
    ).draft;
    expect(first.permissions.has("user:view")).toBe(true);
    // Only view + full_scope are held: full_scope is a select-all toggle, not
    // a real operation, so view must stay removable instead of locked.
    const second = toggleDraftPermission(first, "user:view", false, scopedIndex);
    expect(second.draft.permissions.has("user:view")).toBe(false);
  });

  it("full_scope acts as select-all for its resource, not a single point", () => {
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
    const { draft } = toggleDraftPermission(
      createEmptyDraft(),
      "kb:full_scope",
      true,
      scopedIndex
    );
    expect([...draft.permissions].sort()).toEqual([
      "kb:create",
      "kb:view",
      "model:use",
    ]);
    expect([...draft.menus]).toEqual(["/knowledges"]);
  });

  it("persists full_scope on save when every real point of the resource is held", () => {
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
    const { draft } = toggleDraftPermission(
      createEmptyDraft(),
      "kb:full_scope",
      true,
      scopedIndex
    );
    // The draft never stores the toggle itself...
    expect(draft.permissions.has("kb:full_scope")).toBe(false);
    // ...but the save payload must carry it so check() yields FULL_SCOPE.
    const saved = permissionsForSave(draft.permissions, scopedIndex);
    expect(saved).toContain("kb:full_scope");
    // Removing one real point drops the persisted scope grant again.
    const partial = new Set(draft.permissions);
    partial.delete("kb:create");
    expect(permissionsForSave(partial, scopedIndex)).not.toContain("kb:full_scope");
    // Resources without a full_scope point are untouched.
    expect(permissionsForSave(new Set(["model:view"]), scopedIndex)).toEqual(["model:view"]);
  });

  it("drops a stale full_scope when a saved full-scope role loses one real point", () => {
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
    // Reopening a saved full-scope role loads the stored scope point into the
    // draft; unchecking one real permission must not keep the scope on save.
    const loaded = new Set(["kb:view", "kb:create", "kb:full_scope", "model:use"]);
    expect(permissionsForSave(loaded, scopedIndex)).toContain("kb:full_scope");
    loaded.delete("kb:create");
    const saved = permissionsForSave(loaded, scopedIndex);
    expect(saved).not.toContain("kb:full_scope");
    expect(saved).toContain("kb:view");
    // Re-checking the removed point restores the derived scope grant.
    loaded.add("kb:create");
    expect(permissionsForSave(loaded, scopedIndex)).toContain("kb:full_scope");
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
    draft = toggleDraftMenu(draft, "/resource-manage", true, index).draft;
    draft = setDraftPermissions(draft, ["user:view", "group:view"], true, index)
      .draft;
    draft = setDraftTabHidden(draft, "resource.users", true, index).draft;
    draft = setDraftTabHidden(draft, "resource.groups", true, index).draft;
    expect([...draft.hiddenTabs].sort()).toEqual([
      "resource.groups",
      "resource.users",
    ]);
    // Hiding a tab clears the permissions of the resource it governs.
    expect([...draft.permissions]).toEqual([]);
    draft = setDraftTabHidden(draft, "resource.users", false, index).draft;
    expect([...draft.hiddenTabs]).toEqual(["resource.groups"]);
    // With every point cleared the page loses its menu; showing it again
    // unlocks the group without bringing permissions back.
    expect([...draft.menus]).toEqual([]);
  });

  it("hiding a menu clears its points, their dependents and its tabs", () => {
    const withKb = setDraftPermissions(
      createEmptyDraft(),
      ["kb:create"],
      true,
      index
    ).draft;
    expect([...withKb.permissions].sort()).toEqual([
      "kb:create",
      "kb:view",
      "model:use",
    ]);
    const withTab = setDraftTabHidden(withKb, "kb.datasets", true, index).draft;

    const hidden = toggleDraftMenu(withTab, "/knowledges", false, index);
    // model:use is a capability, not a navigation grant, so it survives.
    expect([...hidden.draft.permissions]).toEqual(["model:use"]);
    expect([...hidden.draft.menus]).toEqual([]);
    expect([...hidden.draft.hiddenMenus]).toEqual(["/knowledges"]);
    expect([...hidden.draft.hiddenTabs]).toEqual([]);
    expect([...hidden.removed!].sort()).toEqual(["kb:create", "kb:view"]);
  });

  it("hiding the last tab of a resource clears and locks its points", () => {
    const scoped = buildCatalogIndex(MARKET_CATALOG);
    const granted = setDraftPermissions(
      createEmptyDraft(),
      ["agent_market:view"],
      true,
      scoped
    ).draft;
    const hidden = setDraftTabHidden(
      granted,
      "repository.agent",
      true,
      scoped
    );
    expect([...hidden.draft.permissions]).toEqual([]);
    expect(hidden.removed).toEqual(["agent_market:view"]);
    expect([...hidden.draft.hiddenTabs]).toEqual(["repository.agent"]);
    // The locked resource refuses new points until a tab is shown again.
    const refused = toggleDraftPermission(
      hidden.draft,
      "agent_market:view",
      true,
      scoped
    );
    expect(refused.draft).toBe(hidden.draft);
    const restored = setDraftTabHidden(
      hidden.draft,
      "repository.agent",
      false,
      scoped
    ).draft;
    expect(
      toggleDraftPermission(restored, "agent_market:view", true, scoped).draft
        .permissions
    ).toContain("agent_market:view");
  });

  it("reports only the points the draft really lost", () => {
    // The knowledge page lists points the role never had.
    const result = toggleDraftMenu(createEmptyDraft(), "/knowledges", false, index);
    expect(result.removed).toEqual([]);
  });

  it("hides the memory menu like any other menu", () => {
    const granted = setDraftPermissions(
      createEmptyDraft(),
      ["mem.tenant:view"],
      true,
      index
    ).draft;
    const result = toggleDraftMenu(granted, "/memory", false, index);
    expect([...result.draft.hiddenMenus]).toEqual(["/memory"]);
    expect([...result.draft.permissions]).toEqual([]);
    expect(result.removed).toEqual(["mem.tenant:view"]);
  });

  it("refuses to check a point of a hidden menu", () => {
    const hidden = toggleDraftMenu(
      setDraftPermissions(createEmptyDraft(), ["user:view"], true, index).draft,
      "/resource-manage",
      false,
      index
    ).draft;
    const result = toggleDraftPermission(hidden, "user:view", true, index);
    expect(result.draft).toBe(hidden);
    expect(result.added).toEqual([]);
  });

  it("refuses a point whose new prerequisite sits behind a hidden menu", () => {
    const scoped = buildCatalogIndex(MARKET_CATALOG);
    const hidden = toggleDraftMenu(
      setDraftPermissions(
        createEmptyDraft(),
        ["agent:view"],
        true,
        scoped
      ).draft,
      "/agents",
      false,
      scoped
    ).draft;
    const result = toggleDraftPermission(
      hidden,
      "agent_market:create",
      true,
      scoped
    );
    // The whole change is refused, not half applied.
    expect(result.draft).toBe(hidden);
    expect(result.added).toEqual([]);
    expect(result.blocked).toEqual(["agent:view"]);
  });

  it("showing a menu again unlocks the group without bringing points back", () => {
    const hidden = toggleDraftMenu(
      setDraftPermissions(createEmptyDraft(), ["user:view"], true, index).draft,
      "/resource-manage",
      false,
      index
    ).draft;
    const shown = toggleDraftMenu(hidden, "/resource-manage", true, index).draft;
    expect([...shown.hiddenMenus]).toEqual([]);
    expect([...shown.menus]).toEqual(["/resource-manage"]);
    expect([...shown.permissions]).toEqual([]);
    expect(
      toggleDraftPermission(shown, "user:view", true, index).draft.permissions
    ).toContain("user:view");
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
      hiddenMenus={new Set()}
      hiddenTabs={new Set()}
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

  it("locks a prerequisite a real operation needs, but not for 全部范围", async () => {
    const { onToggle } = renderSelector({
      permissions: new Set(["user:create", "user:view"]),
    });
    const view = screen.getByRole("checkbox", { name: "用户管理 · 查看" });
    expect(view).toBeChecked();
    // user:create genuinely needs view, so view is locked on.
    expect(view).toBeDisabled();
    fireEvent.click(view);
    expect(onToggle).not.toHaveBeenCalled();
    fireEvent.mouseEnter(view);
    expect(
      await screen.findByText("tenantResources.roles.lockedDependency")
    ).toHaveAttribute("role", "tooltip");
    expect(
      screen.getByRole("checkbox", { name: "用户管理 · 新建" })
    ).not.toBeDisabled();
  });

  it("keeps view clickable when only the 全部范围 toggle holds it", () => {
    const catalogWithScope: PermissionPage[] = CATALOG.map((page) =>
      page.key === "resource"
        ? {
            ...page,
            resources: page.resources.map((resource) =>
              resource.key === "user"
                ? {
                    ...resource,
                    // Only view + the toggle: no real operation depends on
                    // view, mirroring the resource-management rows.
                    points: [
                      point("user", "view"),
                      point("user", "full_scope", ["user:view"]),
                    ],
                  }
                : resource
            ),
          }
        : page
    );
    const { onToggle } = renderSelector({
      catalog: catalogWithScope,
      index: buildCatalogIndex(catalogWithScope),
      // The toggle is not a stored grant: only the real view point is held.
      permissions: new Set(["user:view"]),
    });
    const view = screen.getByRole("checkbox", { name: "用户管理 · 查看" });
    // Nothing real depends on view here, so it stays clickable and the row
    // never ends up half-locked behind the select-all toggle.
    expect(view).not.toBeDisabled();
    fireEvent.click(view);
    expect(onToggle).toHaveBeenCalledWith("user:view", false);
  });

  it("selecting 全部范围 checks every permission of that resource", () => {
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
    const scopedIndex = buildCatalogIndex(catalogWithScope);
    let draft = createEmptyDraft();
    draft = toggleDraftPermission(
      draft,
      "kb:full_scope",
      true,
      scopedIndex
    ).draft;
    expect([...draft.permissions].sort()).toEqual([
      "kb:create",
      "kb:edit",
      "kb:view",
      "model:use",
    ]);
    // Unchecking it clears the whole resource.
    draft = toggleDraftPermission(
      draft,
      "kb:full_scope",
      false,
      scopedIndex
    ).draft;
    expect([...draft.permissions]).toEqual(["model:use"]);
  });

  it("disables every control in read-only mode", () => {
    const { onToggle } = renderSelector({ editable: false });
    const checkbox = screen.getByRole("checkbox", { name: "用户管理 · 新建" });
    expect(checkbox).toBeDisabled();
    fireEvent.click(checkbox);
    expect(onToggle).not.toHaveBeenCalled();
  });

  it("locks the whole group of a hidden menu", async () => {
    const { container, onToggle, onBulk } = renderSelector({
      permissions: new Set(["model:view"]),
      hiddenMenus: new Set(["/resource-manage"]),
    });
    expect(screen.getByText("tenantResources.roles.menuHidden")).toBeVisible();
    const view = screen.getByRole("checkbox", { name: "用户管理 · 查看" });
    expect(view).toBeDisabled();
    fireEvent.click(view);
    expect(onToggle).not.toHaveBeenCalled();
    const selectAll = screen.getByRole("checkbox", {
      name: "资源管理 · common.selectAll",
    });
    expect(selectAll).toBeDisabled();
    fireEvent.click(selectAll);
    expect(onBulk).not.toHaveBeenCalled();
    expect(container.querySelector("[class*='pageCardLocked']")).not.toBeNull();
    // Other pages stay editable.
    expect(
      screen.getByRole("checkbox", { name: "模型配置 · 查看" })
    ).not.toBeDisabled();
    fireEvent.mouseEnter(view);
    expect(
      await screen.findByText("tenantResources.roles.hiddenMenuLocked")
    ).toHaveAttribute("role", "tooltip");
  });

  it("locks only the row whose tabs are all hidden", async () => {
    const { onToggle } = renderSelector({
      permissions: new Set(["user:view", "group:view"]),
      hiddenTabs: new Set(["resource.users"]),
    });
    const locked = screen.getByRole("checkbox", { name: "用户管理 · 查看" });
    expect(locked).toBeDisabled();
    fireEvent.click(locked);
    expect(onToggle).not.toHaveBeenCalled();
    expect(screen.getByText("tenantResources.roles.tabHidden")).toBeVisible();
    // The other resource of the same page stays editable.
    expect(
      screen.getByRole("checkbox", { name: "用户组 · 查看" })
    ).not.toBeDisabled();
    fireEvent.mouseEnter(locked);
    expect(
      await screen.findByText("tenantResources.roles.hiddenTabLocked")
    ).toHaveAttribute("role", "tooltip");
  });
});

function PreviewHarness({ editable = true }: { editable?: boolean }) {
  const [draft, setDraft] = useState<RoleDraft>(() => ({
    ...createEmptyDraft(),
    permissions: new Set(["user:view"]),
    menus: new Set(["/resource-manage"]),
  }));
  const menus = useMenuPreview(CATALOG, draft, null, {
    enableAidpKnowledge: false,
    enableInvitation: true,
    isSpeedMode: false,
  });
  return (
    <MenuPreview
      menus={menus}
      editable={editable}
      activePageKey={null}
      onToggleMenu={(page, checked) =>
        setDraft((current) => toggleDraftMenu(current, page.route, checked, index).draft)
      }
      onSetTabHidden={(id, hidden) =>
        setDraft((current) => setDraftTabHidden(current, id, hidden, index).draft)
      }
    />
  );
}

describe("MenuPreview", () => {
  it("lists the fixed menus and every catalog menu without resource tabs", () => {
    render(<PreviewHarness />);
    expect(
      screen.getByText("tenantResources.roles.previewFixed.workbench")
    ).toBeVisible();
    expect(screen.getByText("资源管理")).toBeVisible();
    expect(screen.getByText("记忆配置")).toBeVisible();
    // Resource Management is hidden as a whole menu; its individual tabs are
    // not previewed because they do not line up with the permission rows.
    expect(screen.queryByText("tenantResources.tabs.users")).toBeNull();
    expect(screen.queryByText("tenantResources.tabs.groups")).toBeNull();
    // Menus without permissions are listed by default, dimmed, no tag.
    expect(screen.getByText("模型配置")).toBeVisible();
    expect(screen.queryByText("tenantResources.roles.menuPending")).toBeNull();
  });

  it("hides a whole menu and shows it again with the same eye toggle", () => {
    render(<PreviewHarness />);
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.roles.hideMenu 资源管理",
      })
    );
    // The menu keeps one dim row with the hidden tag; its tabs collapse.
    expect(screen.getByText("资源管理")).toBeVisible();
    expect(screen.getByText("tenantResources.roles.menuHidden")).toBeVisible();
    expect(screen.queryByText("tenantResources.tabs.users")).toBeNull();
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.roles.showMenu 资源管理",
      })
    );
    // Showing the menu again unlocks it with nothing selected.
    expect(screen.getByText("资源管理")).toBeVisible();
    expect(screen.queryByText("tenantResources.roles.menuHidden")).toBeNull();
    expect(screen.queryByText("tenantResources.tabs.users")).toBeNull();
  });

  it("offers no hide or restore control in read-only mode", () => {
    render(<PreviewHarness editable={false} />);
    expect(screen.queryByRole("button", { name: /hideMenu/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /showMenu/ })).toBeNull();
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
    // The member list shows the username next to the email, like the user
    // and group member tables.
    expect(screen.getByText("审计一号")).toBeVisible();
    expect(screen.getByText("common.username")).toBeVisible();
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

  it("creates a role in two steps with dependencies and a bound user", async () => {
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
          hidden_tabs: [],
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

  it("keeps the prerequisite locked while a real operation needs it", async () => {
    renderRoleList();
    fireEvent.click(await findButton({ name: "tenantResources.roles.create" }));
    fireEvent.change(
      await screen.findByLabelText(/tenantResources\.roles\.name/),
      { target: { value: "锁依赖" } }
    );
    fireEvent.click(screen.getByRole("checkbox", { name: "用户管理 · 新建" }));
    const view = screen.getByRole("checkbox", { name: "用户管理 · 查看" });
    expect(view).toBeChecked();
    // user:create needs view, so view is locked on and cannot be unchecked.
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
    // Built-in roles share the edit layout: the matrix renders read-only
    // with the effective grants, instead of a simplified hint.
    const checkbox = screen.getByRole("checkbox", { name: "用户管理 · 查看" });
    expect(checkbox).toBeChecked();
    expect(checkbox).toBeDisabled();
    expect(screen.queryByRole("button", { name: "common.save" })).toBeNull();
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
    expect(
      await screen.findByText("tenantResources.roles.bindSuccess")
    ).toBeVisible();
    expect(await screen.findByText("a@x.test")).toBeVisible();
  });

  it("reports skipped bindings instead of claiming success", async () => {
    vi.mocked(roleService.bindRoleUsers).mockResolvedValueOnce({
      bound: [],
      skipped: ["u2"],
      failed: [],
    });
    renderRoleList();
    fireEvent.click(
      await findButton({ name: "tenantResources.roles.bindUsers" })
    );
    const candidateRow = (await screen.findByText("b@x.test")).closest("tr")!;
    fireEvent.click(within(candidateRow).getByRole("checkbox"));
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.roles.bindSubmit" })
    );
    expect(
      await screen.findByText("tenantResources.roles.bindSkipped")
    ).toBeVisible();
    expect(screen.queryByText("tenantResources.roles.bindSuccess")).toBeNull();
  });

  it("mentions both bound and skipped users when only some bindings apply", async () => {
    vi.mocked(roleService.bindRoleUsers).mockResolvedValueOnce({
      bound: ["u2"],
      skipped: ["u3"],
      failed: [],
    });
    renderRoleList();
    fireEvent.click(
      await findButton({ name: "tenantResources.roles.bindUsers" })
    );
    const candidateRow = (await screen.findByText("b@x.test")).closest("tr")!;
    fireEvent.click(within(candidateRow).getByRole("checkbox"));
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.roles.bindSubmit" })
    );
    expect(
      await screen.findByText("tenantResources.roles.bindSkippedWithBound")
    ).toBeVisible();
    expect(screen.queryByText("tenantResources.roles.bindSuccess")).toBeNull();
  });

  it("clears the applied keyword when the search box clear icon is clicked", async () => {
    renderRoleList();
    await screen.findByText("审计员");
    const searchInput = screen.getByPlaceholderText(
      "tenantResources.roles.search"
    );
    fireEvent.change(searchInput, { target: { value: "审计" } });
    fireEvent.keyDown(searchInput, { key: "Enter" });
    await waitFor(() =>
      expect(
        vi
          .mocked(roleService.listRoles)
          .mock.calls.some(([, options]) => options?.search === "审计")
      ).toBe(true)
    );

    const clearIcon = searchInput
      .closest(".ant-input-affix-wrapper")!
      .querySelector(".ant-input-clear-icon");
    expect(clearIcon).not.toBeNull();
    fireEvent.click(clearIcon!);

    await waitFor(() => {
      const calls = vi.mocked(roleService.listRoles).mock.calls;
      const last = calls[calls.length - 1];
      expect(last?.[1]?.search).toBeUndefined();
      expect(last?.[1]?.page).toBe(1);
    });
    expect(searchInput).toHaveValue("");
  });

  it("clears the applied keyword when keyboard deletion empties the search box", async () => {
    renderRoleList();
    await screen.findByText("审计员");
    const searchInput = screen.getByPlaceholderText(
      "tenantResources.roles.search"
    );
    fireEvent.change(searchInput, { target: { value: "审计" } });
    fireEvent.keyDown(searchInput, { key: "Enter" });
    await waitFor(() =>
      expect(
        vi
          .mocked(roleService.listRoles)
          .mock.calls.some(([, options]) => options?.search === "审计")
      ).toBe(true)
    );

    fireEvent.change(searchInput, { target: { value: "审" } });
    fireEvent.keyDown(searchInput, { key: "Backspace" });
    expect(
      vi.mocked(roleService.listRoles).mock.calls.at(-1)?.[1]?.search
    ).toBe("审计");

    fireEvent.change(searchInput, { target: { value: "" } });
    await waitFor(() => {
      const calls = vi.mocked(roleService.listRoles).mock.calls;
      const last = calls[calls.length - 1];
      expect(last?.[1]?.search).toBeUndefined();
      expect(last?.[1]?.page).toBe(1);
    });
    expect(searchInput).toHaveValue("");
  });

  it("requires a role name before opening the bind step", async () => {
    renderRoleList();
    fireEvent.click(await findButton({ name: "tenantResources.roles.create" }));
    const nameInput = await screen.findByLabelText(
      /tenantResources\.roles\.name/
    );

    fireEvent.click(screen.getByRole("button", { name: "common.next" }));
    expect(
      await screen.findByText("tenantResources.roles.nameRequired")
    ).toBeVisible();
    expect(screen.queryByText("tenantResources.roles.bindHint")).toBeNull();

    fireEvent.change(nameInput, { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "common.next" }));
    expect(screen.queryByText("tenantResources.roles.bindHint")).toBeNull();

    fireEvent.change(nameInput, { target: { value: "审计新角色" } });
    fireEvent.click(screen.getByRole("button", { name: "common.next" }));
    expect(
      await screen.findByText("tenantResources.roles.bindHint")
    ).toBeVisible();
  });

  it("does not let the step navigation skip the role name validation", async () => {
    renderRoleList();
    fireEvent.click(await findButton({ name: "tenantResources.roles.create" }));
    fireEvent.click(
      screen.getByRole("button", {
        name: /tenantResources\.roles\.bindStep/,
      })
    );
    expect(
      await screen.findByText("tenantResources.roles.nameRequired")
    ).toBeVisible();
    expect(screen.queryByText("tenantResources.roles.bindHint")).toBeNull();
  });

  it("truncates a copied name and blocks an overlong name before submitting", async () => {
    const longName = "X".repeat(50);
    vi.mocked(roleService.getRoleDetail).mockResolvedValueOnce({
      ...DETAILS.R1001,
      role_name: longName,
    });
    renderRoleList();
    fireEvent.click(await findButton({ name: "tenantResources.roles.copy" }));
    const nameInput = (await screen.findByDisplayValue(
      /^X{10}/
    )) as HTMLInputElement;
    const suffix = " - tenantResources.roles.copySuffix";
    expect(nameInput.value).toBe(
      `${longName.slice(0, 50 - suffix.length)}${suffix}`
    );
    expect(nameInput.value).toHaveLength(50);

    fireEvent.change(nameInput, { target: { value: `${nameInput.value}Y` } });
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.roles.createSubmit" })
    );
    expect(
      await screen.findByText("tenantResources.roles.nameTooLong")
    ).toBeVisible();
    expect(roleService.createRole).not.toHaveBeenCalled();
  });

  it("shows a localized message when the server rejects role validation", async () => {
    vi.mocked(roleService.createRole).mockRejectedValueOnce(
      new Error("Validation failed")
    );
    renderRoleList();
    fireEvent.click(await findButton({ name: "tenantResources.roles.create" }));
    fireEvent.change(
      await screen.findByLabelText(/tenantResources\.roles\.name/),
      { target: { value: "校验提示" } }
    );
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.roles.createSubmit" })
    );
    expect(
      await screen.findByText("tenantResources.roles.validationFailed")
    ).toBeVisible();
    expect(screen.queryByText("Validation failed")).toBeNull();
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

  it("scrolls a 50-row page inside the table body while keeping pagination fixed", async () => {
    const manyRoles = Array.from({ length: 50 }, (_, index) => ({
      ...ROLES[1],
      role_id: `R${200 + index}`,
      role_name: `审计角色${index + 1}`,
    }));
    vi.mocked(roleService.listRoles).mockImplementation(
      async (_tenant, options) => {
        const page = options?.page ?? 1;
        const pageSize = options?.pageSize ?? 10;
        return {
          data: manyRoles.slice((page - 1) * pageSize, page * pageSize),
          total: manyRoles.length,
        };
      }
    );
    renderRoleList();
    await screen.findByText("审计角色1");

    fireEvent.mouseDown(
      within(
        document.querySelector(".ant-pagination-options") as HTMLElement
      ).getByRole("combobox")
    );
    fireEvent.click(await screen.findByText("50 / page"));
    await waitFor(
      () =>
        expect(
          vi
            .mocked(roleService.listRoles)
            .mock.calls.some(
              ([, options]) => options?.pageSize === 50 && options?.page === 1
            )
        ).toBe(true),
      { timeout: 5000 }
    );
    await waitFor(
      () =>
        expect(document.querySelectorAll("tr.ant-table-row")).toHaveLength(50),
      { timeout: 5000 }
    );

    // Without scroll.y antd renders no bounded table body, so all 50 rows
    // grow past the tab pane and the clipped pagination bar is lost.
    const scrollBody = document.querySelector<HTMLElement>(".ant-table-body");
    expect(scrollBody).not.toBeNull();
    expect(scrollBody).toHaveStyle({
      overflowY: "scroll",
      maxHeight: "100%",
    });
    expect(
      document.querySelector<HTMLElement>(".ant-table-header")
    ).not.toBeNull();
    expect(
      scrollBody!.contains(document.querySelector(".ant-pagination"))
    ).toBe(false);
  });

  it("starts each page at the top of the scrollable table body", async () => {
    const manyRoles = Array.from({ length: 25 }, (_, index) => ({
      ...ROLES[1],
      role_id: `R${300 + index}`,
      role_name: `审计角色${index + 1}`,
    }));
    vi.mocked(roleService.listRoles).mockImplementation(
      async (_tenant, options) => {
        const page = options?.page ?? 1;
        const pageSize = options?.pageSize ?? 10;
        return {
          data: manyRoles.slice((page - 1) * pageSize, page * pageSize),
          total: manyRoles.length,
        };
      }
    );
    renderRoleList();
    await screen.findByText("审计角色1");

    fireEvent.mouseDown(
      within(
        document.querySelector(".ant-pagination-options") as HTMLElement
      ).getByRole("combobox")
    );
    fireEvent.click(await screen.findByText("20 / page"));
    await waitFor(
      () =>
        expect(document.querySelectorAll("tr.ant-table-row")).toHaveLength(20),
      { timeout: 5000 }
    );

    const scrollBody = document.querySelector<HTMLElement>(".ant-table-body");
    expect(scrollBody).not.toBeNull();
    scrollBody!.scrollTop = 400;
    fireEvent.click(
      document.querySelector<HTMLElement>(".ant-pagination-item-2 a")!
    );
    await waitFor(
      () =>
        expect(
          vi
            .mocked(roleService.listRoles)
            .mock.calls.some(([, options]) => options?.page === 2)
        ).toBe(true),
      { timeout: 5000 }
    );
    expect(
      await screen.findByText("审计角色21", {}, { timeout: 5000 })
    ).toBeVisible();
    await waitFor(
      () =>
        expect(
          document.querySelector<HTMLElement>(".ant-table-body")!.scrollTop
        ).toBe(0),
      { timeout: 5000 }
    );
  });
});
