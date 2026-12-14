// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { ReactElement } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/services/api";
import UserList from "../../app/[locale]/resource-manage/components/resources/UserList";
import GroupList from "../../app/[locale]/resource-manage/components/resources/GroupList";
import ApiKeyList from "../../app/[locale]/resource-manage/components/resources/ApiKeyList";
const fixtures = vi.hoisted(() => ({
  provider: "cas",
  userList: vi.fn(),
  confirm: vi.fn(),
  updateUser: vi.fn(),
  updateGroup: vi.fn(),
  updateMembers: vi.fn(),
  addUser: vi.fn(),
  addUsers: vi.fn(),
  getGroupGrants: vi.fn(async () => [
    {
      resource_type: "kb",
      resource_id: "handbook",
      resource_name: "Handbook",
      action: "view",
    },
  ]),
  refetch: vi.fn(),
  authRefetch: vi.fn(async () => undefined),
  viewerId: "viewer",
  users: [
    {
      id: "a",
      username: "a@test",
      cas_username: "同名用户",
      role: "USER",
      group_names: [],
      group_ids: [],
    },
    {
      id: "b",
      username: "b@test",
      cas_username: "同名用户",
      role: "USER",
      group_names: [],
      group_ids: [],
    },
  ],
}));
// These scenarios run in a CAS deployment, which is what decides whether the
// tables of the group pages carry a "Name" column at all.
vi.mock("@/services/casService", () => ({
  casService: {
    getConfig: vi.fn(async () => ({ enabled: true, login_mode: "button" })),
  },
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: {
      id: fixtures.viewerId,
      authProvider: fixtures.provider,
      roles: ["ADMIN"],
    },
    refetch: fixtures.authRefetch,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: { name?: string }) =>
      values?.name ? `${key}:${values.name}` : key,
  }),
}));
vi.mock("@/hooks/user/useUserList", () => ({
  useUserList: (...args: unknown[]) => {
    fixtures.userList(...args);
    return {
      data: { users: fixtures.users, total: 2 },
      isLoading: false,
      refetch: fixtures.refetch,
    };
  },
}));
vi.mock("@/hooks/group/useGroupList", () => ({
  useGroupList: () => ({
    data: {
      groups: [
        {
          group_id: 7,
          group_name: "Team",
          group_description: "Description",
          user_count: 1,
        },
      ],
      total: 1,
    },
    isLoading: false,
    refetch: fixtures.refetch,
  }),
}));
vi.mock("@/hooks/group/useGroupTree", () => {
  const group = {
    group_id: 7,
    group_name: "Team",
    group_description: "Description",
    user_count: 1,
    parent_group_id: null,
    group_path: "/7/",
  };
  const flat = [group];
  const value = {
    flat,
    tree: [{ ...group, children: [] }],
    byId: new Map([[group.group_id, group]]),
    data: flat,
    isLoading: false,
    refetch: vi.fn(),
  };
  return { useGroupTree: () => value };
});
vi.mock("@/hooks/user/useApiKeyList", () => ({
  useApiKeyList: () => ({
    data: {
      items: [
        {
          token_id: 1,
          user_id: "a",
          access_key: "test-key",
          owner_email: "a@test",
          owner_cas_username: "owner",
          creator_email: "b@test",
          creator_cas_username: "creator",
          total_usage_count: 0,
        },
      ],
      total: 1,
    },
    isLoading: false,
    refetch: fixtures.refetch,
  }),
}));
vi.mock("@/services/apiKeyService", () => ({
  refreshTenantApiKey: vi.fn(),
  revokeTenantApiKeys: vi.fn(),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: fixtures.confirm }),
}));
vi.mock("@/services/userService", () => ({
  updateUser: fixtures.updateUser,
  getAssignableRoles: vi.fn(async () => ({
    grantable_roles: ["ADMIN", "DEV", "USER", "OPS"],
    revocable_roles: ["ADMIN", "DEV", "USER", "OPS"],
    locked_roles: [],
    reasons: {},
  })),
  deleteUser: vi.fn(),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  createGroup: vi.fn(),
  updateGroup: fixtures.updateGroup,
  deleteGroup: vi.fn(),
  addUserToGroup: fixtures.addUser,
  // GroupMembersPanel adds a user to several groups in one call and receives
  // one result row per group; UserList still uses the single-group function.
  addUserToGroups: fixtures.addUsers,
  removeUserFromGroup: vi.fn(),
  getGroupMembers: vi.fn(async () => [fixtures.users[0]]),
  updateGroupMembers: fixtures.updateMembers,
  moveGroup: vi.fn(),
}));
vi.mock("@/services/resourceGrantService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/resourceGrantService")>()),
  getGroupGrants: fixtures.getGroupGrants,
}));
beforeEach(() => {
  fixtures.provider = "cas";
  fixtures.viewerId = "viewer";
  vi.clearAllMocks();
  fixtures.addUsers.mockImplementation(
    async (userId: string, groupIds: number[]) =>
      groupIds.map((groupId) => ({
        group_id: groupId,
        user_id: userId,
        group_user_id: 1,
        already_member: false,
      }))
  );
});
// The resource components mark shared queries as outdated through the query client.
function renderInClient(ui: ReactElement) {
  return render(
    <QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>
  );
}

function groupView() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <GroupList tenantId="tenant" />
    </QueryClientProvider>
  );
}
describe("resource identity operations", () => {
  it("keeps user search and rows visible in read-only mode", () => {
    renderInClient(<UserList tenantId="tenant" readOnly />);

    expect(
      screen.getByPlaceholderText("tenantResources.users.searchUsernameOrEmail")
    ).toBeVisible();
    expect(screen.getAllByText("同名用户")).toHaveLength(2);
    expect(
      screen.queryByRole("button", { name: "tenantResources.users.editUser" })
    ).toBeNull();
    expect(
      screen.queryByRole("button", { name: "tenantResources.users.deleteUser" })
    ).toBeNull();
  });

  it("keeps the editor open and does not refresh identity when saving roles fails", async () => {
    fixtures.viewerId = "a";
    const detail = "Cannot remove the last active tenant administrator";
    fixtures.updateUser.mockRejectedValueOnce(new ApiError(409, detail));
    renderInClient(<UserList tenantId="tenant" />);
    fireEvent.click(
      within(screen.getAllByRole("row")[1]).getAllByRole("button")[0]
    );
    await screen.findByDisplayValue("同名用户");
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await screen.findByText("tenantResources.users.lastAdminRoleLocked");
    expect(screen.queryByText(detail)).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("dialog")).toBeVisible());
    expect(fixtures.authRefetch).not.toHaveBeenCalled();
  });

  it.each(["a", "viewer"])(
    "refreshes the current identity only when saving that viewer's own roles (%s)",
    async (viewerId) => {
      fixtures.viewerId = viewerId;
      renderInClient(<UserList tenantId="tenant" />);
      fireEvent.click(
        within(screen.getAllByRole("row")[1]).getAllByRole("button")[0]
      );
      await screen.findByDisplayValue("同名用户");
      fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
      await waitFor(() =>
        expect(fixtures.updateUser).toHaveBeenCalledWith("a", {
          roles: ["USER"],
        })
      );
      await waitFor(() =>
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
      );
      expect(fixtures.authRefetch).toHaveBeenCalledTimes(
        viewerId === "a" ? 1 : 0
      );
    }
  );

  it("shows names in user rows, edit and confirmation but saves original user ID and role", async () => {
    renderInClient(<UserList tenantId="tenant" />);
    expect(
      screen.getByRole("columnheader", { name: "common.username" })
    ).toBeInTheDocument();
    expect(screen.getAllByText("同名用户")).toHaveLength(2);
    const row = screen.getAllByRole("row")[1];
    fireEvent.click(within(row).getAllByRole("button")[0]);
    expect(await screen.findByDisplayValue("同名用户")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await waitFor(() =>
      expect(fixtures.updateUser).toHaveBeenCalledWith("a", { roles: ["USER"] })
    );
    fireEvent.click(within(row).getAllByRole("button")[1]);
    expect(fixtures.confirm.mock.calls[0][0].title).toContain("同名用户");
    const search = screen.getByPlaceholderText(
      "tenantResources.users.searchUsernameOrEmail"
    );
    fireEvent.change(search, { target: { value: "同名用户" } });
    expect(fixtures.userList).toHaveBeenLastCalledWith("tenant", 1, 10, {
      search: "同名用户",
      roles: [],
      groupIds: [],
    });
    fireEvent.change(search, { target: { value: "a@test" } });
    expect(fixtures.userList).toHaveBeenLastCalledWith("tenant", 1, 10, {
      search: "a@test",
      roles: [],
      groupIds: [],
    });
  });
  it("retains local email display", () => {
    fixtures.provider = "local";
    renderInClient(<UserList tenantId="tenant" />);
    expect(
      screen.getByRole("columnheader", { name: "common.email" })
    ).toBeInTheDocument();
    expect(screen.getByText("a@test")).toBeInTheDocument();
    expect(screen.queryByText("同名用户")).not.toBeInTheDocument();
    expect(
      screen.getByPlaceholderText("tenantResources.users.searchPlaceholder")
    ).toBeInTheDocument();
  });
  it.each(["cas", "local"])(
    "matches API-key owner and creator headers to the %s viewer",
    (provider) => {
      fixtures.provider = provider;
      render(<ApiKeyList tenantId="tenant" />);
      const suffix = provider === "cas" ? "Username" : "Email";
      for (const role of ["owner", "creator"]) {
        expect(
          screen.getByRole("columnheader", {
            name: `tenantResources.apiKeys.${role}${suffix}`,
          })
        ).toBeInTheDocument();
      }
      expect(
        screen.getByText(provider === "cas" ? "owner" : "a@test")
      ).toBeInTheDocument();
      expect(
        screen.getByText(provider === "cas" ? "creator" : "b@test")
      ).toBeInTheDocument();
    }
  );
  it("renders CAS member options while preserving IDs and email filtering", async () => {
    groupView();
    // The tree selects the first top-level group; the members tab lists its
    // direct members with CAS display names.
    expect((await screen.findAllByText("Team")).length).toBeGreaterThan(0);
    expect(await screen.findByText("同名用户")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.groups.addMember" })
    );
    const dialog = await screen.findByRole("dialog");
    // The dialog opens with the viewed group as its only target, so that
    // group's own member is already covered and hidden; only the other
    // same-named user is offered.
    expect(within(dialog).queryByText("a@test")).toBeNull();
    expect(within(dialog).getByText("b@test")).toBeInTheDocument();
    // The picker filters by email.
    const search = within(dialog).getByRole("searchbox");
    fireEvent.change(search, { target: { value: "nobody@test" } });
    expect(within(dialog).queryByText("b@test")).toBeNull();
    fireEvent.change(search, { target: { value: "b@test" } });
    expect(within(dialog).getByText("b@test")).toBeInTheDocument();
    // The picker is a table, so a row is chosen with its checkbox rather than
    // by clicking the CAS display name.
    fireEvent.click(
      within(dialog).getByRole("checkbox", { name: "Select row" })
    );
    fireEvent.click(
      within(dialog).getByRole("button", { name: "common.confirm" })
    );
    await waitFor(() =>
      expect(fixtures.addUsers).toHaveBeenCalledWith("b", [7])
    );
    // One request for the user and every target group, not one per group.
    expect(fixtures.addUsers).toHaveBeenCalledTimes(1);
    expect(fixtures.addUser).not.toHaveBeenCalled();
  });
  it("lists direct grants in the selected group's grant tab", async () => {
    groupView();
    const tab = await screen.findByRole("tab", {
      name: "tenantResources.groups.grantTab",
    });
    expect(fixtures.getGroupGrants).not.toHaveBeenCalled();
    fireEvent.click(tab);
    expect(await screen.findByText("Handbook")).toBeInTheDocument();
    expect(fixtures.getGroupGrants).toHaveBeenCalledWith("tenant", 7);
  });
  it("edits name and description from the tree node without touching members", async () => {
    groupView();
    expect((await screen.findAllByText("Team")).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "common.edit" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "common.confirm" })
    );
    await waitFor(() =>
      expect(fixtures.updateGroup).toHaveBeenCalledWith(7, {
        group_name: "Team",
        group_description: "Description",
      })
    );
    expect(fixtures.updateMembers).not.toHaveBeenCalled();
  });
});
