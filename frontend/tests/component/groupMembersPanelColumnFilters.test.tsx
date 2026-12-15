// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { message } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GroupMembersPanel from "@/app/resource-manage/components/resources/group-tree/GroupMembersPanel";
import type { Group } from "@/services/groupService";
import type { User } from "@/services/userService";

const { members, removeMembers, holders } = vi.hoisted(() => ({
  members: vi.fn(),
  removeMembers: vi.fn(),
  holders: { confirmation: undefined as unknown },
}));

/** What the panel hands to confirm(), reduced to what these tests read. */
interface Confirmation {
  title: string;
  onOk?: () => void | Promise<void>;
}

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
    cas_username: null,
    role,
    group_ids: [],
  }) as User;

// alice and carol are USERs, bob is an ADMIN; dave sits only in the child.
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
vi.mock("@/hooks/auth/useCasEnabled", () => ({ useCasEnabled: () => false }));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({
    confirm: vi.fn((options: Confirmation) => {
      holders.confirmation = options;
    }),
  }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { id: "viewer", authProvider: "local", roles: ["ADMIN"] },
  }),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  getGroupMembers: members,
  removeGroupMembers: removeMembers,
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

/** Open the nth column-header filter dropdown (email, role, groups order). */
function openFilter(container: HTMLElement, index: number) {
  const triggers = container.querySelectorAll(".ant-table-filter-trigger");
  fireEvent.click(triggers[index]);
}

/** The native antd filter dropdown confirms with its locale's OK button. */
function confirmNativeFilter() {
  fireEvent.click(screen.getByRole("button", { name: "OK" }));
}

function confirmation(): Confirmation {
  if (!holders.confirmation) throw new Error("No confirmation was opened");
  return holders.confirmation as Confirmation;
}

beforeEach(() => {
  vi.clearAllMocks();
  holders.confirmation = undefined;
  vi.spyOn(message, "success").mockImplementation(() => undefined as never);
  vi.spyOn(message, "info").mockImplementation(() => undefined as never);
  vi.spyOn(message, "error").mockImplementation(() => undefined as never);
  members.mockImplementation(async (groupId: number) =>
    groupId === VIEWED_GROUP.group_id ? DIRECT_MEMBERS : CHILD_MEMBERS
  );
  removeMembers.mockImplementation(
    async (groupId: number, userIds: string[]) => ({
      group_id: groupId,
      removed_count: userIds.length,
      requested_count: userIds.length,
    })
  );
  window.localStorage.clear();
});

describe("member table column filters", () => {
  it("keeps only the rows whose email matches the keyword", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");

    openFilter(container, 0);
    fireEvent.change(
      screen.getByPlaceholderText("tenantResources.groups.searchEmailOrName"),
      { target: { value: "ALICE" } }
    );
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));

    await waitFor(() => expect(screen.queryByText("bob@test")).toBeNull());
    expect(screen.getByText("alice@test")).toBeInTheDocument();
    expect(screen.queryByText("carol@test")).toBeNull();
    expect(screen.queryByText("dave@test")).toBeNull();
    expect(
      screen.getByText(
        translation("tenantResources.groups.memberTableTotal", { count: 1 })
      )
    ).toBeInTheDocument();
  });

  it("keeps rows matching any of the selected roles", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");

    // Only ADMIN: bob alone survives.
    openFilter(container, 1);
    fireEvent.click(
      await screen.findByRole("menuitem", { name: "user.role.admin" })
    );
    confirmNativeFilter();
    await waitFor(() => expect(screen.queryByText("alice@test")).toBeNull());
    expect(screen.getByText("bob@test")).toBeInTheDocument();

    // Add USER to the selection: the USER rows come back alongside bob.
    openFilter(container, 1);
    fireEvent.click(
      await screen.findByRole("menuitem", { name: "user.role.user" })
    );
    confirmNativeFilter();
    await waitFor(() =>
      expect(screen.getByText("alice@test")).toBeInTheDocument()
    );
    expect(screen.getByText("bob@test")).toBeInTheDocument();
    expect(screen.getByText("carol@test")).toBeInTheDocument();
    expect(screen.getByText("dave@test")).toBeInTheDocument();
  });

  it("keeps rows belonging to any selected group", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");

    // Only the child group: dave is its sole member.
    openFilter(container, 2);
    fireEvent.click(await screen.findByRole("menuitem", { name: "平台组" }));
    confirmNativeFilter();

    await waitFor(() => expect(screen.queryByText("alice@test")).toBeNull());
    expect(screen.getByText("dave@test")).toBeInTheDocument();
    expect(screen.queryByText("bob@test")).toBeNull();
  });

  it("never batch-removes a ticked row a column filter hides", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.groups.memberBatchMode",
      })
    );
    const rowCheckboxes = await screen.findAllByRole("checkbox", {
      name: "Select row",
    });
    fireEvent.click(rowCheckboxes[0]);
    fireEvent.click(rowCheckboxes[1]);
    await screen.findByText(
      translation("tenantResources.groups.selectedMemberCount", { count: 2 })
    );

    // The email column filter hides bob; the bar must only count alice.
    openFilter(container, 0);
    fireEvent.change(
      screen.getByPlaceholderText("tenantResources.groups.searchEmailOrName"),
      { target: { value: "alice" } }
    );
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await screen.findByText(
      translation("tenantResources.groups.selectedMemberCount", { count: 1 })
    );

    const removeButtons = screen.getAllByRole("button", {
      name: "tenantResources.groups.removeMember",
    });
    const batchRemoveButton = removeButtons.find((button) =>
      button.textContent?.includes("tenantResources.groups.removeMember")
    );
    if (!batchRemoveButton)
      throw new Error("The action bar has no remove button");
    fireEvent.click(batchRemoveButton);

    expect(confirmation().title).toBe(
      translation("tenantResources.groups.batchRemoveConfirm", {
        name: "研发部",
        count: 1,
      })
    );
    await confirmation().onOk?.();

    expect(removeMembers).toHaveBeenCalledTimes(1);
    expect(removeMembers.mock.calls[0][1]).toEqual(["alice"]);
  });

  it("keeps a selection hidden by a filter when another visible row is ticked", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.groups.memberBatchMode",
      })
    );
    const rowCheckboxes = await screen.findAllByRole("checkbox", {
      name: "Select row",
    });
    // Tick alice.
    fireEvent.click(rowCheckboxes[0]);
    await screen.findByText(
      translation("tenantResources.groups.selectedMemberCount", { count: 1 })
    );

    // Filter to bob: alice is hidden, so the effective selection is empty even
    // though alice is still remembered.
    openFilter(container, 0);
    fireEvent.change(
      screen.getByPlaceholderText("tenantResources.groups.searchEmailOrName"),
      { target: { value: "bob" } }
    );
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await waitFor(() => expect(screen.queryByText("alice@test")).toBeNull());
    expect(
      screen.getByText("tenantResources.groups.selectMembersFirst")
    ).toBeInTheDocument();

    // Tick bob, the only visible row. The hidden alice must survive the merge.
    const visibleCheckboxes = screen.getAllByRole("checkbox", {
      name: "Select row",
    });
    fireEvent.click(visibleCheckboxes[0]);
    await screen.findByText(
      translation("tenantResources.groups.selectedMemberCount", { count: 1 })
    );

    // Clear the filter: alice comes back and is still selected → both counted.
    // Before the merge fix, ticking bob overwrote the selection and alice was lost.
    openFilter(container, 0);
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.groups.filterReset",
      })
    );
    await screen.findAllByText("alice@test");
    await screen.findByText(
      translation("tenantResources.groups.selectedMemberCount", { count: 2 })
    );
  });

  it("batch-removes only the visible selected rows after a hidden selection is merged", async () => {
    const { container } = renderPanel();
    await screen.findAllByText("alice@test");
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.groups.memberBatchMode",
      })
    );
    const rowCheckboxes = await screen.findAllByRole("checkbox", {
      name: "Select row",
    });
    fireEvent.click(rowCheckboxes[0]); // alice

    // Hide alice behind a bob-only filter, then tick bob.
    openFilter(container, 0);
    fireEvent.change(
      screen.getByPlaceholderText("tenantResources.groups.searchEmailOrName"),
      { target: { value: "bob" } }
    );
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await waitFor(() => expect(screen.queryByText("alice@test")).toBeNull());
    const visibleCheckboxes = screen.getAllByRole("checkbox", {
      name: "Select row",
    });
    fireEvent.click(visibleCheckboxes[0]); // bob
    await screen.findByText(
      translation("tenantResources.groups.selectedMemberCount", { count: 1 })
    );

    const removeButtons = screen.getAllByRole("button", {
      name: "tenantResources.groups.removeMember",
    });
    const batchRemoveButton = removeButtons.find((button) =>
      button.textContent?.includes("tenantResources.groups.removeMember")
    );
    if (!batchRemoveButton)
      throw new Error("The action bar has no remove button");
    fireEvent.click(batchRemoveButton);

    // Only bob is visible and selected; the hidden alice is not removed.
    expect(confirmation().title).toBe(
      translation("tenantResources.groups.batchRemoveConfirm", {
        name: "研发部",
        count: 1,
      })
    );
    await confirmation().onOk?.();
    expect(removeMembers).toHaveBeenCalledTimes(1);
    expect(removeMembers.mock.calls[0][1]).toEqual(["bob"]);
  });

  it("clears every column filter when the viewed group changes", async () => {
    const { container, rerender } = renderPanel();
    await screen.findAllByText("alice@test");
    openFilter(container, 0);
    fireEvent.change(
      screen.getByPlaceholderText("tenantResources.groups.searchEmailOrName"),
      { target: { value: "alice" } }
    );
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await waitFor(() => expect(screen.queryByText("bob@test")).toBeNull());

    // Switch to the child group: its member must show unfiltered.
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
    expect(screen.queryByText("alice@test")).toBeNull();
    expect(
      container.querySelectorAll(".ant-table-filter-trigger.active").length
    ).toBe(0);
  });
});
