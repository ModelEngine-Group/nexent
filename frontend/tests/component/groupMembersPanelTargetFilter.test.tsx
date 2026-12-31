// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GroupMembersPanel from "@/app/resource-manage/components/resources/group-tree/GroupMembersPanel";
import type { Group } from "@/services/groupService";
import type { User } from "@/services/userService";

const { members } = vi.hoisted(() => ({ members: vi.fn() }));

const VIEWED_GROUP: Group = {
  group_id: 7,
  group_name: "研发部",
  parent_group_id: null,
  group_path: "/7/",
};
const OTHER_GROUP: Group = {
  group_id: 8,
  group_name: "测试部",
  parent_group_id: null,
  group_path: "/8/",
};
// "a" is a direct member of the viewed group, "c" of the other group, "b" of
// neither.
const users = [
  {
    id: "a",
    username: "a@test",
    cas_username: null,
    role: "USER",
    group_ids: [7],
  },
  {
    id: "b",
    username: "b@test",
    cas_username: null,
    role: "USER",
    group_ids: [],
  },
  {
    id: "c",
    username: "c@test",
    cas_username: null,
    role: "USER",
    group_ids: [8],
  },
] as User[];

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/hooks/user/useUserList", () => ({
  useUserList: () => ({
    data: { users, total: users.length },
    isLoading: false,
  }),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: vi.fn() }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { id: "viewer", authProvider: "cas", roles: ["ADMIN"] },
  }),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  getGroupMembers: members,
  addUserToGroups: vi.fn(async () => []),
  removeUserFromGroup: vi.fn(),
  updateGroupMembers: vi.fn(),
}));
// The picker is a collaborator here: a button stands in for it so a test can
// switch the target group without driving the tree dropdown.
vi.mock("@/components/group/GroupTreeSelect", async () => {
  const { createElement } = await import("react");
  return {
    default: ({
      value,
      onChange,
    }: {
      value: unknown;
      onChange?: (value: unknown) => void;
    }) =>
      createElement(
        "button",
        {
          type: "button",
          onClick: () => onChange?.([OTHER_GROUP.group_id]),
        },
        `target:${JSON.stringify(value)}`
      ),
  };
});

function pickerEmails(dialog: HTMLElement) {
  return ["a@test", "b@test", "c@test"].filter(
    (address) => within(dialog).queryByText(address) !== null
  );
}

async function openAddMemberDialog() {
  const view = render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <GroupMembersPanel
        group={VIEWED_GROUP}
        tenantId="tenant"
        canManage
        flatGroups={[VIEWED_GROUP, OTHER_GROUP]}
        onChanged={vi.fn()}
      />
    </QueryClientProvider>
  );
  fireEvent.click(
    screen.getByRole("button", { name: "tenantResources.groups.addMember" })
  );
  const dialog = await screen.findByRole("dialog");
  // Settle once the viewed group's members are listed: "a" is then shown in
  // the member table behind the dialog and hidden by the picker, whose default
  // target is that same group.
  await waitFor(() => {
    expect(within(dialog).queryByText("a@test")).toBeNull();
    expect(screen.getAllByText("a@test")).toHaveLength(1);
  });
  return { ...view, dialog };
}

function switchTargetToOtherGroup(dialog: HTMLElement) {
  fireEvent.click(
    within(dialog).getByRole("button", {
      name: `target:[${VIEWED_GROUP.group_id}]`,
    })
  );
  return waitFor(() =>
    expect(
      within(dialog).getByRole("button", {
        name: `target:[${OTHER_GROUP.group_id}]`,
      })
    ).toBeInTheDocument()
  );
}

beforeEach(() => {
  members.mockReset();
  members.mockImplementation(async (groupId: number) =>
    groupId === VIEWED_GROUP.group_id ? [users[0]] : [users[2]]
  );
});

describe("add-member picker with a single target group", () => {
  it("hides the members of the target group, not those of the viewed group", async () => {
    const { dialog } = await openAddMemberDialog();
    // The dialog opens on the viewed group, whose member is already covered.
    expect(pickerEmails(dialog)).toEqual(["b@test", "c@test"]);

    await switchTargetToOtherGroup(dialog);

    // "a" is not in the target and can be added there; "c" already is.
    await waitFor(() =>
      expect(pickerEmails(dialog)).toEqual(["a@test", "b@test"])
    );
  });

  it("hides nobody while the members of the target group are still loading", async () => {
    members.mockImplementation((groupId: number) =>
      groupId === VIEWED_GROUP.group_id
        ? Promise.resolve([users[0]])
        : new Promise(() => {})
    );
    const { dialog } = await openAddMemberDialog();

    await switchTargetToOtherGroup(dialog);

    // Filtering on the viewed group's members here would offer "c", which the
    // target already holds, and hide "a", which it needs.
    expect(pickerEmails(dialog)).toEqual(["a@test", "b@test", "c@test"]);
  });

  it("hides nobody when the members of the target group fail to load", async () => {
    members.mockImplementation((groupId: number) =>
      groupId === VIEWED_GROUP.group_id
        ? Promise.resolve([users[0]])
        : Promise.reject(new Error("network"))
    );
    const { dialog } = await openAddMemberDialog();

    await switchTargetToOtherGroup(dialog);

    expect(pickerEmails(dialog)).toEqual(["a@test", "b@test", "c@test"]);
  });
});
