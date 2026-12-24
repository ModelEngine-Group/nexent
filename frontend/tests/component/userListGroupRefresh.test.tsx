// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/services/api";
import UserList from "@/app/resource-manage/components/resources/UserList";
import GroupList from "@/app/resource-manage/components/resources/GroupList";
import type { Group } from "@/services/groupService";

const {
  deleteUser,
  updateUser,
  addUser,
  removeUser,
  confirm,
  treeRefetch,
  casEnabled,
} = vi.hoisted(() => ({
  deleteUser: vi.fn(),
  updateUser: vi.fn(),
  addUser: vi.fn(),
  removeUser: vi.fn(),
  confirm: vi.fn(),
  treeRefetch: vi.fn(),
  casEnabled: { value: false },
}));

const GROUPS: Group[] = [
  {
    group_id: 7,
    group_name: "研发部",
    parent_group_id: null,
    group_path: "/7/",
    user_count: 1,
  },
  {
    group_id: 8,
    group_name: "平台组",
    parent_group_id: null,
    group_path: "/8/",
    user_count: 0,
  },
];
// "a" belongs to "研发部" (7); "b" belongs to no group.
const USERS = ["a", "b"].map((id) => ({
  id,
  username: `${id}@test`,
  cas_username: null,
  role: "USER",
  group_names: [],
  group_ids: id === "a" ? [7] : [],
}));

const translation = (key: string) => key;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translation }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: {
      id: "admin",
      tenantId: "tenant",
      authProvider: "local",
      roles: ["ADMIN"],
    },
    refetch: vi.fn(async () => undefined),
  }),
}));
vi.mock("@/hooks/user/useUserList", () => ({
  useUserList: () => ({
    data: { users: USERS, total: USERS.length },
    isLoading: false,
    refetch: vi.fn(),
  }),
}));
vi.mock("@/hooks/group/useGroupList", () => ({
  useGroupList: () => ({
    data: { groups: GROUPS, total: GROUPS.length },
    isLoading: false,
  }),
}));
vi.mock("@/hooks/group/useGroupTree", () => ({
  useGroupTree: () => ({
    flat: GROUPS,
    tree: GROUPS.map((group) => ({ ...group, children: [] })),
    byId: new Map(GROUPS.map((group) => [group.group_id, group])),
    data: GROUPS,
    isLoading: false,
    refetch: treeRefetch,
  }),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm }),
}));
// The row delete opens UserDeletionDialog (#4642); the stub confirms straight
// away: deleteUser then onDeleted, exactly the real dialog's success path.
vi.mock(
  "@/app/resource-manage/components/resources/UserDeletionDialog",
  () => ({
    default: ({
      userIds,
      onDeleted,
    }: {
      userIds: string[];
      onDeleted: (ids: string[]) => void;
    }) => (
      <button
        type="button"
        onClick={async () => {
          await deleteUser(userIds[0]);
          onDeleted(userIds);
        }}
      >
        confirm-user-deletion
      </button>
    ),
  })
);
vi.mock("@/hooks/auth/useCasEnabled", () => ({
  useCasEnabled: () => casEnabled.value,
}));
vi.mock("@/services/userService", () => ({
  updateUser,
  deleteUser,
  getAssignableRoles: vi.fn(async () => ({
    grantable_roles: ["ADMIN", "DEV", "USER"],
    revocable_roles: ["USER"],
    locked_roles: [],
    reasons: {},
  })),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  addUserToGroup: addUser,
  removeUserFromGroup: removeUser,
  getGroupMembers: vi.fn(async () => []),
}));
// The group picker is replaced by two buttons so a test can change the
// selection of the edit dialog without driving a tree select.
vi.mock("@/components/group/GroupTreeSelect", () => ({
  default: ({
    onChange,
    multiple,
  }: {
    onChange?: (value: unknown) => void;
    multiple?: boolean;
  }) => (
    <button type="button" onClick={() => onChange?.(multiple ? [8] : 8)}>
      pick-platform-group
    </button>
  ),
}));

const GROUP_KEYS = [["group-tree"], ["group-members"]];

function spyOnInvalidations(client: QueryClient) {
  return vi.spyOn(client, "invalidateQueries");
}

type Invalidate = ReturnType<typeof spyOnInvalidations>;

/** The group queries that were marked as outdated, in the order they were marked. */
function groupInvalidations(invalidate: Invalidate) {
  return invalidate.mock.calls
    .map(([options]) => options?.queryKey)
    .filter((key) =>
      GROUP_KEYS.some(
        (groupKey) => JSON.stringify(groupKey) === JSON.stringify(key)
      )
    );
}

function renderWithClient(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const invalidate = spyOnInvalidations(client);
  const view = render(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>
  );
  return { ...view, client, invalidate };
}

async function openEditorOfFirstUser() {
  const rows = await screen.findAllByRole("row");
  fireEvent.click(within(rows[1]).getAllByRole("button")[0]);
  return screen.findByRole("dialog");
}

beforeEach(() => {
  vi.clearAllMocks();
  deleteUser.mockResolvedValue(undefined);
  updateUser.mockResolvedValue({} as never);
  addUser.mockResolvedValue(undefined);
  removeUser.mockResolvedValue(undefined);
});

describe("changes made on the Users tab reach the Groups tab", () => {
  it("marks the group tree and the member lists as outdated after a user is deleted", async () => {
    const { invalidate } = renderWithClient(<UserList tenantId="tenant" />);
    await screen.findAllByText("a@test");

    // The row action opens the deletion dialog; confirming performs the delete.
    const rows = screen.getAllByRole("row");
    fireEvent.click(within(rows[1]).getAllByRole("button")[2]);
    fireEvent.click(await screen.findByRole("button", { name: "confirm-user-deletion" }));

    await waitFor(() => expect(deleteUser).toHaveBeenCalledWith("a"));
    expect(groupInvalidations(invalidate)).toEqual([
      ["group-tree"],
      ["group-members"],
    ]);
  });

  it("marks them as outdated after a user's groups were changed", async () => {
    const { invalidate } = renderWithClient(<UserList tenantId="tenant" />);
    const editor = await openEditorOfFirstUser();
    // "a" moves from "研发部" (7) to "平台组" (8).
    fireEvent.click(
      within(editor).getByRole("button", { name: "pick-platform-group" })
    );
    fireEvent.click(
      within(editor).getByRole("button", { name: "common.confirm" })
    );

    await waitFor(() => expect(addUser).toHaveBeenCalledWith(8, "a"));
    expect(removeUser).toHaveBeenCalledWith(7, "a");
    expect(groupInvalidations(invalidate)).toEqual([
      ["group-tree"],
      ["group-members"],
    ]);
  });

  it("still marks them as outdated when one of the membership requests fails", async () => {
    // The additions that already ran may have changed a membership, so the
    // Groups tab must not keep its old counts.
    addUser.mockRejectedValue(new ApiError(429, "Group member limit reached"));
    const { invalidate } = renderWithClient(<UserList tenantId="tenant" />);
    const editor = await openEditorOfFirstUser();
    fireEvent.click(
      within(editor).getByRole("button", { name: "pick-platform-group" })
    );
    fireEvent.click(
      within(editor).getByRole("button", { name: "common.confirm" })
    );

    await waitFor(() =>
      expect(groupInvalidations(invalidate)).toEqual([
        ["group-tree"],
        ["group-members"],
      ])
    );
  });

  it("keeps the groups the user had when a target group refuses the addition", async () => {
    // The removal must not be sent at all: the user keeps "研发部" (7).
    addUser.mockRejectedValue(new ApiError(429, "Group member limit reached"));
    renderWithClient(<UserList tenantId="tenant" />);
    const editor = await openEditorOfFirstUser();
    fireEvent.click(
      within(editor).getByRole("button", { name: "pick-platform-group" })
    );
    fireEvent.click(
      within(editor).getByRole("button", { name: "common.confirm" })
    );

    await waitFor(() => expect(addUser).toHaveBeenCalledWith(8, "a"));
    expect(removeUser).not.toHaveBeenCalled();
  });

  it("does not report the group queries as outdated when nothing was saved", async () => {
    deleteUser.mockRejectedValue(new Error("removal refused"));
    const { invalidate } = renderWithClient(<UserList tenantId="tenant" />);
    await screen.findAllByText("a@test");

    const rows = screen.getAllByRole("row");
    fireEvent.click(within(rows[1]).getAllByRole("button")[2]);
    fireEvent.click(await screen.findByRole("button", { name: "confirm-user-deletion" }));

    await waitFor(() => expect(deleteUser).toHaveBeenCalledWith("a"));
    expect(groupInvalidations(invalidate)).toEqual([]);
  });
});

describe("refreshing the Groups tab", () => {
  it("re-reads the tree and the member lists whenever the tab is activated", async () => {
    const { client, invalidate, rerender } = renderWithClient(
      <GroupList tenantId="tenant" />
    );
    // Opening the tab on its own does not count as an activation request.
    expect(treeRefetch).not.toHaveBeenCalled();

    rerender(
      <QueryClientProvider client={client}>
        <GroupList tenantId="tenant" refreshKey={1} />
      </QueryClientProvider>
    );

    await waitFor(() => expect(treeRefetch).toHaveBeenCalledTimes(1));
    expect(groupInvalidations(invalidate)).toContainEqual(["group-members"]);
  });

  it("offers a refresh button that re-reads the same data", async () => {
    const { invalidate } = renderWithClient(<GroupList tenantId="tenant" />);
    await screen.findAllByRole("button");
    treeRefetch.mockClear();
    invalidate.mockClear();

    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.groups.refresh" })
    );

    expect(treeRefetch).toHaveBeenCalledTimes(1);
    expect(groupInvalidations(invalidate)).toContainEqual(["group-members"]);
  });
});
