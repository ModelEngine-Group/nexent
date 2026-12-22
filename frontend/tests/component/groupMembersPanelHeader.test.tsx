// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GroupMembersPanel from "@/app/resource-manage/components/resources/group-tree/GroupMembersPanel";
import type { Group } from "@/services/groupService";
import type { User } from "@/services/userService";

const { members, holders } = vi.hoisted(() => ({
  members: vi.fn(),
  holders: { casEnabled: false },
}));

const VIEWED_GROUP: Group = {
  group_id: 7,
  group_name: "研发部",
  parent_group_id: null,
  group_path: "/7/",
};
const CHILD_GROUP: Group = {
  group_id: 8,
  group_name: "平台组",
  parent_group_id: 7,
  group_path: "/7/8/",
};

const user = (id: string, role: string): User =>
  ({
    id,
    username: `${id}@test`,
    display_name: `${id} name`,
    cas_username: null,
    role,
    group_ids: [],
  }) as User;

const DIRECT_MEMBERS = [
  user("alice", "USER"),
  user("bob", "ADMIN"),
  user("carol", "USER"),
];
const CHILD_MEMBERS = [user("dave", "USER")];

const translation = (key: string, options?: Record<string, unknown>) =>
  options ? `${key}${JSON.stringify(options)}` : key;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translation }),
}));
vi.mock("@/hooks/user/useUserList", () => ({
  useUserList: () => ({ data: { users: [], total: 0 }, isLoading: false }),
}));
vi.mock("@/hooks/auth/useCasEnabled", () => ({
  useCasEnabled: () => holders.casEnabled,
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: vi.fn() }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { id: "viewer", authProvider: "local", roles: ["ADMIN"] },
  }),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  getGroupMembers: members,
  removeGroupMembers: vi.fn(),
  addUserToGroups: vi.fn(async () => []),
  removeUserFromGroup: vi.fn(),
}));

function renderPanel(group: Group = VIEWED_GROUP) {
  return render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <GroupMembersPanel
        group={group}
        tenantId="tenant"
        canManage
        flatGroups={[VIEWED_GROUP, CHILD_GROUP]}
        onChanged={vi.fn()}
      />
    </QueryClientProvider>
  );
}

const resizeLabel = (column: string) =>
  translation("tenantResources.groups.resizeColumn", { column });

/** The member table's colgroup widths, in display order. */
function columnWidths(container: HTMLElement): string[] {
  return Array.from(container.querySelectorAll("colgroup col")).map(
    (col) => (col as HTMLElement).style.width
  );
}

/**
 * Dispatch a pointer event with the fields react-resizable-style drag logic
 * reads (jsdom's PointerEvent lacks them). Mirrors agentListTable.test.tsx.
 */
function pointer(handle: HTMLElement, type: string, x: number) {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperties(event, {
    clientX: { value: x },
    button: { value: 0 },
    pointerId: { value: 1 },
    isPrimary: { value: true },
  });
  fireEvent(handle, event);
}

beforeEach(() => {
  vi.clearAllMocks();
  holders.casEnabled = false;
  members.mockImplementation(async (groupId: number) =>
    groupId === VIEWED_GROUP.group_id ? DIRECT_MEMBERS : CHILD_MEMBERS
  );
  window.localStorage.clear();
});

describe("member table header presentation", () => {
  it("scopes the header styles to the member table and feeds the split-line token", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");

    const wrapper = container.querySelector(".ant-table-wrapper");
    expect(wrapper).not.toBeNull();
    // Scope class of GroupMembersPanel.module.css: the filter-adjacency and
    // split-line rules only apply under it, leaving other tables untouched.
    expect(wrapper!.className).toContain("membersTable");
    // The split line color is the antd theme token, passed as a CSS variable
    // instead of a hardcoded value.
    expect(
      (wrapper as HTMLElement).style.getPropertyValue("--gm-header-split-color")
    ).not.toBe("");
  });

  it("renders a resize handle on every resizable column but not on actions or selection", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");

    // display_name / username / role / groups (CAS is disabled in this suite's default mock).
    const handles = screen.getAllByRole("separator");
    expect(handles).toHaveLength(4);
    expect(
      screen.getByRole("separator", { name: resizeLabel("common.username") })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("separator", { name: resizeLabel("common.email") })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("separator", {
        name: resizeLabel("tenantResources.users.role"),
      })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("separator", {
        name: resizeLabel("tenantResources.groups.memberGroups"),
      })
    ).toBeInTheDocument();

    const actionsHeader = screen.getByRole("columnheader", {
      name: "common.actions",
    });
    expect(actionsHeader.querySelector('[role="separator"]')).toBeNull();
    // The remove action stays pinned to the right edge so it remains reachable
    // even when the data columns overflow horizontally.
    expect(actionsHeader.className).toContain("ant-table-cell-fix-end");

    // The batch-mode selection column is not resizable either.
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.groups.memberBatchMode",
      })
    );
    await screen.findAllByRole("checkbox", { name: "Select row" });
    expect(screen.getAllByRole("separator")).toHaveLength(4);
    const selectionHeader = container.querySelector(
      "th.ant-table-selection-column"
    );
    expect(selectionHeader).not.toBeNull();
    expect(selectionHeader!.querySelector('[role="separator"]')).toBeNull();
  });
});

describe("member table column resizing", () => {
  it("dragging a handle updates that column and compensates its neighbor", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");
    // Defaults before measurement: display_name 180 / username 240 / role 140 /
    // groups 200 / actions 72.
    expect(columnWidths(container)).toEqual([
      "180px",
      "240px",
      "140px",
      "200px",
      "72px",
    ]);

    const handle = screen.getByRole("separator", {
      name: resizeLabel("tenantResources.users.role"),
    });
    pointer(handle, "pointerdown", 100);
    pointer(handle, "pointermove", 160);
    pointer(handle, "pointerup", 160);

    await waitFor(() =>
      expect(columnWidths(container)).toEqual([
        "180px",
        "240px",
        "200px",
        "140px",
        "72px",
      ])
    );
  });

  it("clamps a dragged width at the column minimum", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");

    const handle = screen.getByRole("separator", {
      name: resizeLabel("tenantResources.users.role"),
    });
    pointer(handle, "pointerdown", 100);
    pointer(handle, "pointermove", -1000);
    pointer(handle, "pointerup", -1000);

    await waitFor(() =>
      expect(columnWidths(container)).toEqual([
        "180px",
        "240px",
        "80px",
        "260px",
        "72px",
      ])
    );
  });

  it("supports keyboard adjustment on the handle", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");

    fireEvent.keyDown(
      screen.getByRole("separator", {
        name: resizeLabel("tenantResources.groups.memberGroups"),
      }),
      { key: "ArrowRight" }
    );

    await waitFor(() =>
      expect(columnWidths(container)).toEqual([
        "180px",
        "240px",
        "124px",
        "216px",
        "72px",
      ])
    );
  });

  it("clicking a resize handle does not open the column filter", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");

    const handle = screen.getByRole("separator", {
      name: resizeLabel("tenantResources.users.role"),
    });
    fireEvent.click(handle);
    expect(document.querySelector(".ant-table-filter-dropdown")).toBeNull();
    expect(
      container.querySelectorAll(".ant-table-filter-trigger.active")
    ).toHaveLength(0);

    // The filter itself still works through its own trigger.
    const triggers = container.querySelectorAll(".ant-table-filter-trigger");
    fireEvent.click(triggers[1]);
    expect(
      await screen.findByRole("menuitem", { name: "user.role.admin" })
    ).toBeInTheDocument();
  });

  it("keeps widths keyed by column when the CAS column appears and when the group changes", async () => {
    const { container, rerender } = renderPanel();
    await screen.findAllByText("alice@test");

    const handle = screen.getByRole("separator", {
      name: resizeLabel("tenantResources.users.role"),
    });
    pointer(handle, "pointerdown", 100);
    pointer(handle, "pointermove", 160);
    pointer(handle, "pointerup", 160);
    await waitFor(() =>
      expect(columnWidths(container)).toEqual([
        "180px",
        "240px",
        "200px",
        "140px",
        "72px",
      ])
    );

    // CAS name column appears: stored widths must not shift onto it.
    holders.casEnabled = true;
    rerender(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <GroupMembersPanel
          group={VIEWED_GROUP}
          tenantId="tenant"
          canManage
          flatGroups={[VIEWED_GROUP, CHILD_GROUP]}
          onChanged={vi.fn()}
        />
      </QueryClientProvider>
    );
    await waitFor(() =>
      expect(columnWidths(container)).toEqual([
        "180px",
        "240px",
        "120px",
        "200px",
        "140px",
        "72px",
      ])
    );
    expect(screen.getAllByRole("separator")).toHaveLength(5);

    // Switching groups resets filters but keeps the reader's column widths.
    rerender(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <GroupMembersPanel
          group={CHILD_GROUP}
          tenantId="tenant"
          canManage
          flatGroups={[VIEWED_GROUP, CHILD_GROUP]}
          onChanged={vi.fn()}
        />
      </QueryClientProvider>
    );
    await screen.findAllByText("dave@test");
    expect(columnWidths(container)).toEqual([
      "180px",
      "240px",
      "120px",
      "200px",
      "140px",
      "72px",
    ]);
  });
});
